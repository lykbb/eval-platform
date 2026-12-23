"""给其他系统和脚本用的接口。请求头要带 Authorization: Bearer 令牌（在「设置 → 接口令牌」里创建）。"""

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import api_token
from ..config import settings
from ..db import ApiToken, Dataset, Report, get_db
from .datasets import current_rows, get_dataset, get_version
from .reports import announce, get_report, save_new

router = APIRouter(prefix="/api/v1")


def dataset_info(dataset: Dataset) -> dict:
    return {
        "id": dataset.id,
        "name": dataset.name,
        "product": dataset.product,
        "kind": dataset.kind,
        "description": dataset.description,
        "item_count": dataset.item_count,
        "latest_version": dataset.version,
        "updated_at": f"{dataset.updated_at.isoformat()}Z",
        "url": f"{settings.base_url}/datasets/{dataset.id}",
    }


def report_info(report: Report) -> dict:
    return {
        "id": report.id,
        "title": report.title,
        "product": report.product,
        "product_version": report.product_version,
        "dataset_id": report.dataset_id,
        "dataset": report.dataset_label,
        "conclusion": report.conclusion,
        "eval_date": report.eval_date,
        "summary": report.summary,
        "files": [{"name": file.name, "size": file.size} for file in report.files],
        "created_by": report.created_by.name,
        "created_at": f"{report.created_at.isoformat()}Z",
        "url": f"{settings.base_url}/reports/{report.id}",
    }


@router.get("/datasets", summary="评测集列表")
def list_datasets(product: str = "", _: ApiToken = Depends(api_token), db: Session = Depends(get_db)):
    stmt = select(Dataset).order_by(Dataset.id)
    if product:
        stmt = stmt.where(Dataset.product == product)
    return [dataset_info(dataset) for dataset in db.scalars(stmt)]


@router.get("/datasets/{dataset_id}/items", summary="取评测集的样本，默认取最新版本，version=0 取还没存版本的当前数据")
def list_items(
    dataset_id: int, version: int | None = None, _: ApiToken = Depends(api_token), db: Session = Depends(get_db)
):
    dataset = get_dataset(db, dataset_id)
    number = dataset.version if version is None else version
    if number:
        chosen = get_version(db, dataset, number)
        columns, items = chosen.columns, chosen.items
    else:
        columns, items = dataset.columns, current_rows(db, dataset)
    return dataset_info(dataset) | {"version": number, "columns": columns, "items": items}


@router.get("/reports", summary="报告列表，最新的在前，最多 200 份")
def list_reports(product: str = "", _: ApiToken = Depends(api_token), db: Session = Depends(get_db)):
    stmt = select(Report).order_by(Report.id.desc()).limit(200)
    if product:
        stmt = stmt.where(Report.product == product)
    return [report_info(report) for report in db.scalars(stmt)]


@router.get("/reports/{report_id}", summary="一份报告的信息")
def one_report(report_id: int, _: ApiToken = Depends(api_token), db: Session = Depends(get_db)):
    return report_info(get_report(db, report_id))


@router.post("/reports", status_code=201, summary="上传报告，可以一次传多个文件")
def upload_report(
    tasks: BackgroundTasks,
    files: list[UploadFile] = File(..., description="报告文件，可以重复这个字段传多个"),
    title: str = Form(..., description="标题"),
    product: str = Form(..., description="被测产品"),
    product_version: str = Form("", description="被测版本"),
    dataset: str = Form("", description="用的评测集，写成「编号」或「编号:版本号」，例如 3:2"),
    conclusion: str = Form("none", description="pass 通过、conditional 有条件通过、fail 不通过、none 未下结论"),
    eval_date: str = Form("", description="评测日期，例如 2026-01-31"),
    summary: str = Form("", description="说明"),
    notify: bool = Form(True, description="是否发飞书群通知"),
    token: ApiToken = Depends(api_token),
    db: Session = Depends(get_db),
):
    report = save_new(
        db,
        token.created_by,
        files,
        f"接口（{token.name}）",
        title=title,
        product=product,
        product_version=product_version,
        dataset=dataset,
        conclusion=conclusion,
        eval_date=eval_date,
        summary=summary,
    )
    if notify:
        announce(tasks, report, token.created_by)
    return report_info(report)

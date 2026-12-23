"""评测报告：上传文件存档、在线预览、下载。平台不解析报告内容。"""

import re
import shutil
import uuid
from datetime import date
from pathlib import PurePosixPath

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from .. import feishu, preview
from ..auth import can_manage, current_user, ensure_manage
from ..config import settings
from ..db import Dataset, Report, ReportFile, User, get_db, now
from ..errors import UserError
from ..web import disposition, paginate, redirect, render, templates, today
from .datasets import get_dataset, get_version, products

router = APIRouter(prefix="/reports")
CONCLUSIONS = {"pass": "通过", "conditional": "有条件通过", "fail": "不通过", "none": "未下结论"}
COLORS = {"pass": "green", "conditional": "orange", "fail": "red", "none": "blue"}  # 飞书卡片标题的颜色
templates.env.globals["CONCLUSIONS"] = CONCLUSIONS


# ---------- 公用 ----------
def get_report(db: Session, report_id: int) -> Report:
    report = db.get(Report, report_id)
    if report is None:
        raise UserError("报告不存在，可能已经被删掉了", 404)
    return report


def get_file(report: Report, file_id: int) -> ReportFile:
    file = next((file for file in report.files if file.id == file_id), None)
    if file is None or not (settings.files_dir / file.path).is_file():
        raise UserError("文件不存在，可能已经被删掉了", 404)
    return file


def store_files(report: Report, uploads: list[UploadFile]) -> None:
    uploads = [upload for upload in uploads if upload.filename]
    for upload in uploads:
        if not upload.size:
            raise UserError(f"「{upload.filename}」是空文件")
        if upload.size > settings.max_upload_mb * 1024 * 1024:
            raise UserError(f"「{upload.filename}」超过 {settings.max_upload_mb} MB，请压缩后再传", 413)
    for upload in uploads:
        name = PurePosixPath(upload.filename.replace("\\", "/")).name[-255:]
        suffix = preview.suffix(name)
        # 磁盘上用随机文件名，原文件名只记在数据库里
        path = f"{now():%Y/%m}/{uuid.uuid4().hex}{suffix if re.fullmatch(r'[.][a-z0-9]{1,8}', suffix) else ''}"
        target = settings.files_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("wb") as out:
            shutil.copyfileobj(upload.file, out, 1024 * 1024)
        report.files.append(ReportFile(name=name, path=path, size=upload.size))


def delete_from_disk(files: list[ReportFile]) -> None:
    for file in files:
        (settings.files_dir / file.path).unlink(missing_ok=True)


def fill(
    db: Session,
    report: Report,
    *,
    title: str,
    product: str,
    product_version: str,
    dataset: str,
    conclusion: str,
    eval_date: str,
    summary: str,
) -> None:
    """把表单内容写进报告。页面和接口共用，校验规则一致。dataset 写成「评测集编号:版本号」。"""
    if not title.strip() or not product.strip():
        raise UserError("标题和被测产品都要填")
    if conclusion not in CONCLUSIONS:
        raise UserError(f"结论只能是 {'、'.join(CONCLUSIONS)} 之一")
    try:
        report.eval_date = date.fromisoformat(eval_date) if eval_date else None
    except ValueError as exc:
        raise UserError("评测日期要写成 2026-01-31 这样") from exc
    report.title, report.product = title.strip()[:200], product.strip()[:200]
    report.product_version = product_version.strip()[:100]
    report.conclusion, report.summary = conclusion, summary.strip()
    if dataset == "keep":  # 编辑时没动过评测集（可能原来那个已经删了）
        return
    report.dataset_id, report.dataset_label = None, ""
    if dataset:
        dataset_id, _, number = dataset.partition(":")
        try:
            chosen, number = get_dataset(db, int(dataset_id)), int(number or 0)
        except ValueError as exc:
            raise UserError("评测集编号和版本号要写数字") from exc
        if number:
            get_version(db, chosen, number)
        report.dataset_id = chosen.id
        report.dataset_label = f"{chosen.name} v{number}" if number else chosen.name


def announce(tasks: BackgroundTasks, report: Report, user: User) -> None:
    lines = [
        ("被测产品", f"{report.product} {report.product_version}".strip()),
        ("评测集", report.dataset_label),
        ("结论", CONCLUSIONS[report.conclusion]),
        ("说明", report.summary[:200]),
        ("上传人", user.name),
    ]
    tasks.add_task(
        feishu.notify, f"新评测报告：{report.title}", lines, f"/reports/{report.id}", COLORS[report.conclusion]
    )


def dataset_options(db: Session) -> list[Dataset]:
    return list(db.scalars(select(Dataset).order_by(Dataset.product, Dataset.name)))


# ---------- 列表和上传 ----------
@router.get("")
def index(
    request: Request,
    q: str = "",
    product: str = "",
    conclusion: str = "",
    page: int = 1,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Report).order_by(Report.id.desc())
    if q:
        words = [Report.title, Report.summary, Report.product_version, Report.dataset_label]
        stmt = stmt.where(or_(*(column.icontains(q, autoescape=True) for column in words)))
    if product:
        stmt = stmt.where(Report.product == product)
    if conclusion:
        stmt = stmt.where(Report.conclusion == conclusion)
    reports, pager = paginate(db, stmt, page, 30)
    return render(
        request,
        "reports.html",
        reports=reports,
        pager=pager,
        q=q,
        product=product,
        conclusion=conclusion,
        products=products(db),
    )


@router.get("/new")
def new(request: Request, dataset: str = "", _: User = Depends(current_user), db: Session = Depends(get_db)):
    return render(
        request,
        "report_form.html",
        report=None,
        dataset=dataset,
        today=today(),
        datasets=dataset_options(db),
        products=products(db),
    )


@router.post("")
def create(
    request: Request,
    tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
    title: str = Form(""),
    product: str = Form(""),
    product_version: str = Form(""),
    dataset: str = Form(""),
    conclusion: str = Form("none"),
    eval_date: str = Form(""),
    summary: str = Form(""),
    notify: bool = Form(False),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    report = save_new(
        db,
        user,
        files,
        "页面",
        title=title,
        product=product,
        product_version=product_version,
        dataset=dataset,
        conclusion=conclusion,
        eval_date=eval_date,
        summary=summary,
    )
    if notify:
        announce(tasks, report, user)
    return redirect(f"/reports/{report.id}", request, "报告已上传")


def save_new(db: Session, user: User, files: list[UploadFile], via: str, **values) -> Report:
    report = Report(created_by=user, via=via)
    fill(db, report, **values)
    try:
        store_files(report, files)
        if not report.files:
            raise UserError("请选择要上传的报告文件")
        db.add(report)
        db.commit()
    except Exception:
        delete_from_disk(report.files)
        raise
    return report


# ---------- 详情 ----------
@router.get("/{report_id}")
def detail(
    request: Request, report_id: int, file: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    report = get_report(db, report_id)
    chosen = next((item for item in report.files if item.id == file), None)
    if chosen is None:
        chosen = next((item for item in report.files if preview.available(item.name)), None)
    return render(
        request,
        "report.html",
        report=report,
        chosen=chosen,
        previewable=preview.available,
        can_manage=can_manage(user, report),
    )


@router.get("/{report_id}/edit")
def edit_page(request: Request, report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    report = get_report(db, report_id)
    ensure_manage(user, report)
    return render(
        request,
        "report_form.html",
        report=report,
        dataset="keep",
        today=today(),
        datasets=dataset_options(db),
        products=products(db),
    )


@router.post("/{report_id}/edit")
def edit(
    request: Request,
    report_id: int,
    title: str = Form(""),
    product: str = Form(""),
    product_version: str = Form(""),
    dataset: str = Form(""),
    conclusion: str = Form("none"),
    eval_date: str = Form(""),
    summary: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    report = get_report(db, report_id)
    ensure_manage(user, report)
    fill(
        db,
        report,
        title=title,
        product=product,
        product_version=product_version,
        dataset=dataset,
        conclusion=conclusion,
        eval_date=eval_date,
        summary=summary,
    )
    db.commit()
    return redirect(f"/reports/{report_id}", request, "已保存")


@router.post("/{report_id}/delete")
def remove(request: Request, report_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    report = get_report(db, report_id)
    ensure_manage(user, report)
    files = list(report.files)
    db.delete(report)
    db.commit()
    delete_from_disk(files)
    return redirect("/reports", request, f"已删除报告「{report.title}」")


# ---------- 文件 ----------
@router.post("/{report_id}/files")
def add_files(
    request: Request,
    report_id: int,
    files: list[UploadFile] = File(...),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    report = get_report(db, report_id)
    ensure_manage(user, report)
    before = len(report.files)
    try:
        store_files(report, files)
        db.commit()
    except Exception:
        delete_from_disk(report.files[before:])
        raise
    return redirect(f"/reports/{report_id}", request, f"已添加 {len(report.files) - before} 个文件")


@router.post("/{report_id}/files/{file_id}/delete")
def remove_file(
    request: Request, report_id: int, file_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    report = get_report(db, report_id)
    ensure_manage(user, report)
    file = get_file(report, file_id)
    if len(report.files) == 1:
        raise UserError("至少要保留一个文件。要整份删掉的话，请用「删除报告」")
    report.files.remove(file)
    db.commit()
    delete_from_disk([file])
    return redirect(f"/reports/{report_id}", request, f"已删除文件「{file.name}」")


@router.get("/{report_id}/files/{file_id}")
def download(report_id: int, file_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    file = get_file(get_report(db, report_id), file_id)
    return FileResponse(
        settings.files_dir / file.path,
        media_type="application/octet-stream",
        headers={"Content-Disposition": disposition(file.name)},
    )


@router.get("/{report_id}/files/{file_id}/preview")
def show(
    request: Request, report_id: int, file_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)
):
    """给详情页里的预览框用。上传的网页放进沙箱里打开，碰不到平台的登录状态。"""
    file = get_file(get_report(db, report_id), file_id)
    path, kind = settings.files_dir / file.path, preview.suffix(file.name)
    headers = {"Content-Disposition": disposition(file.name, inline=True)}
    if kind in preview.RAW:
        headers["Content-Security-Policy"] = "frame-ancestors 'self'"  # 限制再多会影响浏览器自带的 PDF 阅读器
        return FileResponse(path, media_type=preview.RAW[kind], headers=headers)
    if kind in preview.WEB:
        headers["Content-Security-Policy"] = "sandbox allow-scripts allow-popups"
        content = path.read_bytes()
        media_type = f"{preview.WEB[kind]}; charset={preview.charset(content)}"
        return HTMLResponse(content, media_type=media_type, headers=headers)
    if not preview.available(file.name):
        raise UserError("这种文件不能在线预览，请下载后查看", 415)
    page = templates.get_template("preview.html").render(name=file.name, content=preview.to_html(file.name, path))
    policy = "sandbox allow-popups; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
    return HTMLResponse(page, headers={"Content-Security-Policy": policy})

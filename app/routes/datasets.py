"""评测集：新建、导入导出、在线改样本、存版本。"""

import json

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.orm import Session

from .. import feishu, fields, tables
from ..auth import can_manage, current_user, ensure_manage
from ..db import Dataset, DatasetItem, DatasetVersion, Report, User, get_db, now
from ..errors import UserError
from ..web import disposition, paginate, redirect, render

router = APIRouter(prefix="/datasets")
PAGE_SIZE = 50


# ---------- 公用 ----------
def get_dataset(db: Session, dataset_id: int, lock: bool = False) -> Dataset:
    """要改样本或存版本时传 lock=True：几个人同时改同一个评测集会排队，版本号和列名才不会乱。"""
    if lock:
        # 原样写一遍版本号，占住写锁，到 commit 时放开。SQLite 和 PostgreSQL 都适用
        db.execute(update(Dataset).where(Dataset.id == dataset_id).values(version=Dataset.version))
    dataset = db.get(Dataset, dataset_id)
    if dataset is None:
        raise UserError("评测集不存在，可能已经被删掉了", 404)
    return dataset


def get_version(db: Session, dataset: Dataset, number: int) -> DatasetVersion:
    version = db.scalar(select(DatasetVersion).filter_by(dataset_id=dataset.id, number=number))
    if version is None:
        raise UserError(f"没有 v{number} 这个版本", 404)
    return version


def get_item(db: Session, dataset_id: int, item_id: int) -> DatasetItem:
    item = db.get(DatasetItem, item_id)
    if item is None or item.dataset_id != dataset_id:
        raise UserError("这条样本不存在，可能已经被删掉了", 404)
    return item


def products(db: Session) -> list[str]:
    """填过的产品名，用来筛选和自动提示。"""
    names = set(db.scalars(select(Dataset.product).distinct())) | set(db.scalars(select(Report.product).distinct()))
    return sorted(names)


def current_rows(db: Session, dataset: Dataset) -> list[dict]:
    items = select(DatasetItem.data).where(DatasetItem.dataset_id == dataset.id).order_by(DatasetItem.id)
    return list(db.scalars(items))


def search_text(data: dict) -> str:
    return "\n".join(tables.as_text(value) for value in data.values())


def add_rows(db: Session, dataset: Dataset, columns: list[str], rows: list[dict], replace: bool = False) -> None:
    if replace:
        db.execute(delete(DatasetItem).where(DatasetItem.dataset_id == dataset.id))
        dataset.columns = columns
    else:
        dataset.columns = list(dict.fromkeys([*dataset.columns, *columns]))
    db.execute(
        insert(DatasetItem), [{"dataset_id": dataset.id, "data": row, "search": search_text(row)} for row in rows]
    )


def mark_changed(db: Session, dataset: Dataset, user: User) -> None:
    db.flush()
    dataset.item_count = db.scalar(select(func.count()).where(DatasetItem.dataset_id == dataset.id))
    dataset.dirty = True
    dataset.updated_by = user
    dataset.updated_at = now()


def save_version(db: Session, dataset: Dataset, user: User, note: str) -> DatasetVersion:
    """把当前数据原样存一份，之后不再变。报告引用的就是这一份。"""
    rows = current_rows(db, dataset)
    if not rows:
        raise UserError("评测集里还没有样本，不能存版本")
    dataset.version += 1
    dataset.dirty = False
    version = DatasetVersion(
        dataset_id=dataset.id,
        number=dataset.version,
        note=note.strip()[:500],
        columns=dataset.columns,
        items=rows,
        item_count=len(rows),
        created_by=user,
    )
    db.add(version)
    db.flush()
    return version


def notify_version(tasks: BackgroundTasks, dataset: Dataset, version: DatasetVersion, user: User) -> None:
    lines = [
        ("被测产品", dataset.product),
        ("样本数", f"{version.item_count} 条"),
        ("版本说明", version.note),
        ("操作人", user.name),
    ]
    tasks.add_task(feishu.notify, f"评测集更新：{dataset.name} v{version.number}", lines, f"/datasets/{dataset.id}")


# ---------- 列表和新建 ----------
@router.get("")
def index(
    request: Request,
    q: str = "",
    product: str = "",
    page: int = 1,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    stmt = select(Dataset).order_by(Dataset.updated_at.desc(), Dataset.id.desc())
    if q:
        stmt = stmt.where(
            or_(Dataset.name.icontains(q, autoescape=True), Dataset.description.icontains(q, autoescape=True))
        )
    if product:
        stmt = stmt.where(Dataset.product == product)
    datasets, pager = paginate(db, stmt, page, PAGE_SIZE)
    return render(
        request,
        "datasets.html",
        datasets=datasets,
        pager=pager,
        q=q,
        product=product,
        products=products(db),
        kinds=fields.KINDS,
    )


@router.post("")
def create(
    request: Request,
    tasks: BackgroundTasks,
    name: str = Form(..., max_length=200),
    product: str = Form(..., max_length=200),
    kind: str = Form(...),
    description: str = Form(""),
    file: UploadFile | None = File(None),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if kind not in fields.KINDS:
        raise UserError("请选择评测集类型")
    if not name.strip() or not product.strip():
        raise UserError("名称和被测产品都要填")
    dataset = Dataset(
        name=name.strip(),
        product=product.strip(),
        kind=kind,
        description=description.strip(),
        columns=fields.KINDS[kind]["columns"],
        created_by=user,
        updated_by=user,
    )
    db.add(dataset)
    db.flush()
    message = "已新建，可以导入文件，或者一条条添加"
    if file and file.filename:
        columns, rows = tables.read(file.filename, file.file.read())
        add_rows(db, dataset, columns, rows, replace=True)
        mark_changed(db, dataset, user)
        save_version(db, dataset, user, f"从 {file.filename} 导入")
        message = f"已新建并导入 {len(rows)} 条样本，存为 v1"
    db.commit()
    return redirect(f"/datasets/{dataset.id}", request, message)


@router.get("/template")
def template(kind: str = "AI 问答", _: User = Depends(current_user)):
    """下载填写模板：第一个工作表填样本，第二个是字段说明。"""
    if kind not in fields.KINDS:
        raise UserError("没有这个模板", 404)
    columns = fields.KINDS[kind]["columns"]
    guide = [{"列名": key, "中文名": fields.field_name(key), "怎么填": fields.field_hint(key)} for key in columns]
    content = tables.write_xlsx(
        [
            ("评测集", columns, [fields.KINDS[kind]["example"]]),
            ("字段说明", ["列名", "中文名", "怎么填"], guide),
        ]
    )
    filename = f"评测集模板_{kind.replace(' ', '')}.xlsx"
    return Response(content, headers={"Content-Disposition": disposition(filename)})


# ---------- 详情 ----------
@router.get("/{dataset_id}")
def detail(
    request: Request,
    dataset_id: int,
    tab: str = "items",
    version: int = 0,
    q: str = "",
    page: int = 1,
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    dataset = get_dataset(db, dataset_id)
    reports = db.scalars(select(Report).filter_by(dataset_id=dataset.id).order_by(Report.id.desc())).all()
    context = {
        "dataset": dataset,
        "tab": tab,
        "reports": reports,
        "q": q,
        "viewing": None,
        "can_manage": can_manage(user, dataset),
    }
    if tab == "items":
        if version:  # 看某个历史版本，只读
            viewing = get_version(db, dataset, version)
            rows = [row for row in viewing.items if q.lower() in search_text(row).lower()]
            pages = max(1, -(-len(rows) // PAGE_SIZE))
            page = min(max(page, 1), pages)
            pager = {"page": page, "pages": pages, "total": len(rows)}
            items = [{"id": None, "data": row} for row in rows[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]]
            columns = viewing.columns
            context["viewing"] = viewing
        else:
            stmt = select(DatasetItem).filter_by(dataset_id=dataset.id).order_by(DatasetItem.id)
            if q:
                stmt = stmt.where(DatasetItem.search.icontains(q, autoescape=True))
            found, pager = paginate(db, stmt, page, PAGE_SIZE)
            items = [{"id": item.id, "data": item.data} for item in found]
            columns = dataset.columns
        # 整页都是空的列先不显示，免得表格太宽
        shown = [name for name in columns if any(tables.as_text(item["data"].get(name)) for item in items)]
        context |= {
            "items": items,
            "pager": pager,
            "columns": shown or columns,
            "hidden": len(columns) - len(shown or columns),
        }
    return render(request, "dataset.html", **context, kinds=fields.KINDS, products=products(db))


@router.post("/{dataset_id}/edit")
def edit(
    request: Request,
    dataset_id: int,
    name: str = Form(..., max_length=200),
    product: str = Form(..., max_length=200),
    kind: str = Form(...),
    description: str = Form(""),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    dataset = get_dataset(db, dataset_id)
    if kind not in fields.KINDS or not name.strip() or not product.strip():
        raise UserError("名称、被测产品和类型都要填")
    dataset.name, dataset.product, dataset.kind = name.strip(), product.strip(), kind
    dataset.description = description.strip()
    dataset.updated_by, dataset.updated_at = user, now()
    db.commit()
    return redirect(f"/datasets/{dataset_id}", request, "已保存")


@router.post("/{dataset_id}/delete")
def remove(request: Request, dataset_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    dataset = get_dataset(db, dataset_id)
    ensure_manage(user, dataset)
    db.delete(dataset)
    db.commit()
    return redirect("/datasets", request, f"已删除评测集「{dataset.name}」")


# ---------- 导入导出 ----------
@router.post("/{dataset_id}/import")
def import_file(
    request: Request,
    tasks: BackgroundTasks,
    dataset_id: int,
    file: UploadFile = File(...),
    mode: str = Form("append"),
    note: str = Form(""),
    keep: bool = Form(False),
    notify: bool = Form(False),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    columns, rows = tables.read(file.filename or "", file.file.read())
    dataset = get_dataset(db, dataset_id, lock=True)
    add_rows(db, dataset, columns, rows, replace=mode == "replace")
    mark_changed(db, dataset, user)
    message = f"已导入 {len(rows)} 条样本"
    if keep:
        version = save_version(db, dataset, user, note or f"从 {file.filename} 导入")
        message += f"，存为 v{version.number}"
        if notify:
            notify_version(tasks, dataset, version, user)
    db.commit()
    return redirect(f"/datasets/{dataset_id}", request, message)


@router.get("/{dataset_id}/export")
def export(
    dataset_id: int,
    format: str = "xlsx",
    version: int = 0,
    _: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    dataset = get_dataset(db, dataset_id)
    if version:
        chosen = get_version(db, dataset, version)
        columns, rows, label = chosen.columns, chosen.items, f"v{version}"
    else:
        columns, rows, label = dataset.columns, current_rows(db, dataset), "当前数据"
    content, media_type = tables.write(format, columns, rows)
    filename = f"{dataset.name}_{label}.{format}"
    return Response(content, media_type=media_type, headers={"Content-Disposition": disposition(filename)})


# ---------- 样本 ----------
async def submitted_item(request: Request) -> dict[str, str]:
    """样本表单：列名不固定，所以按 columns 里记的顺序取 value0、value1……"""
    form = await request.form()
    columns = json.loads(str(form.get("columns", "[]")))
    return {name: str(form.get(f"value{index}", "")) for index, name in enumerate(columns)}


def list_url(dataset_id: int, request: Request) -> str:
    """保存后回到原来那一页（保留搜索和页码）。"""
    back = request.query_params.get("back", "")
    return f"/datasets/{dataset_id}{back if back.startswith('?') else ''}"


@router.get("/{dataset_id}/items/new")
def new_item(request: Request, dataset_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)):
    dataset = get_dataset(db, dataset_id)
    return render(request, "item_form.html", dataset=dataset, item=None, columns=dataset.columns, data={})


@router.get("/{dataset_id}/items/{item_id}")
def item_form(
    request: Request, dataset_id: int, item_id: int, _: User = Depends(current_user), db: Session = Depends(get_db)
):
    dataset, item = get_dataset(db, dataset_id), get_item(db, dataset_id, item_id)
    return render(request, "item_form.html", dataset=dataset, item=item, columns=dataset.columns, data=item.data)


@router.post("/{dataset_id}/items/new")
def add_item(
    request: Request,
    dataset_id: int,
    values: dict = Depends(submitted_item),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    data = {name: tables.from_text(value, "") for name, value in values.items()}
    if not any(value.strip() for value in data.values()):
        raise UserError("至少要填一项内容")
    dataset = get_dataset(db, dataset_id, lock=True)
    add_rows(db, dataset, [], [data])
    mark_changed(db, dataset, user)
    db.commit()
    return redirect(list_url(dataset_id, request), request, "已添加 1 条样本")


@router.post("/{dataset_id}/items/{item_id}")
def save_item(
    request: Request,
    dataset_id: int,
    item_id: int,
    values: dict = Depends(submitted_item),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    dataset, item = get_dataset(db, dataset_id, lock=True), get_item(db, dataset_id, item_id)
    data = item.data | {name: tables.from_text(value, item.data.get(name)) for name, value in values.items()}
    item.data, item.search = data, search_text(data)
    mark_changed(db, dataset, user)
    db.commit()
    return redirect(list_url(dataset_id, request), request, "已保存")


@router.post("/{dataset_id}/items/{item_id}/delete")
def delete_item(
    request: Request, dataset_id: int, item_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    dataset = get_dataset(db, dataset_id, lock=True)
    db.delete(get_item(db, dataset_id, item_id))
    mark_changed(db, dataset, user)
    db.commit()
    return redirect(list_url(dataset_id, request), request, "已删除 1 条样本")


# ---------- 版本 ----------
@router.post("/{dataset_id}/versions")
def add_version(
    request: Request,
    tasks: BackgroundTasks,
    dataset_id: int,
    note: str = Form(""),
    notify: bool = Form(False),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    dataset = get_dataset(db, dataset_id, lock=True)
    version = save_version(db, dataset, user, note)
    if notify:
        notify_version(tasks, dataset, version, user)
    db.commit()
    return redirect(f"/datasets/{dataset_id}?tab=versions", request, f"已存为 v{version.number}")


@router.post("/{dataset_id}/versions/{number}/restore")
def restore(
    request: Request, dataset_id: int, number: int, user: User = Depends(current_user), db: Session = Depends(get_db)
):
    """用历史版本覆盖当前数据。历史版本本身不变。"""
    dataset = get_dataset(db, dataset_id, lock=True)
    version = get_version(db, dataset, number)
    add_rows(db, dataset, version.columns, version.items, replace=True)
    mark_changed(db, dataset, user)
    db.commit()
    return redirect(f"/datasets/{dataset_id}", request, f"当前数据已恢复成 v{number} 的内容")

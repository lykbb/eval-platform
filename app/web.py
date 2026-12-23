"""页面公用的东西：模板、提示消息、分页、来源检查。"""

from datetime import UTC, datetime
from math import ceil
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import __version__, fields
from .config import settings
from .tables import as_text

BASE = Path(__file__).parent


def local_time(value: datetime | None, fmt: str = "%Y-%m-%d %H:%M") -> str:
    if value is None:
        return ""
    return value.replace(tzinfo=UTC).astimezone(ZoneInfo(settings.timezone)).strftime(fmt)


def today():
    return datetime.now(ZoneInfo(settings.timezone)).date()


def file_size(size: float) -> str:
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def query(request: Request, **changes) -> str:
    """在当前网址参数的基础上改几个，拼成新的链接。"""
    params = {**request.query_params, **changes}
    return "?" + urlencode({key: value for key, value in params.items() if value not in (None, "")})


templates = Jinja2Templates(BASE / "templates")
templates.env.filters.update(dt=local_time, size=file_size, text=as_text)
templates.env.globals.update(
    settings=settings, version=__version__, query=query, field_name=fields.field_name, field_hint=fields.field_hint
)


def render(request: Request, name: str, status_code: int = 200, **context):
    context |= {"user": getattr(request.state, "user", None), "flashes": request.session.pop("flash", [])}
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def redirect(url: str, request: Request | None = None, message: str = "", kind: str = "ok") -> RedirectResponse:
    """跳转，并在下一页顶部显示一条提示。"""
    if request is not None and message:
        request.session["flash"] = [*request.session.get("flash", []), {"message": message, "kind": kind}]
    return RedirectResponse(url, 303)


def paginate(db: Session, stmt, page: int, size: int):
    total = db.scalar(select(func.count()).select_from(stmt.order_by(None).subquery()))
    pages = max(1, ceil(total / size))
    page = min(max(page, 1), pages)
    rows = db.scalars(stmt.limit(size).offset((page - 1) * size)).all()
    return rows, {"page": page, "pages": pages, "total": total}


def disposition(filename: str, inline: bool = False) -> str:
    return f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(filename, safe='')}"


def safe_next(url: str) -> str:
    """登录后只允许跳回本站页面，防止被人拼链接带去别的网站。"""
    return url if url.startswith("/") and not url.startswith(("//", "/\\")) else "/"


def same_origin(request: Request) -> bool:
    """提交类请求必须来自本站页面，防止别的网站冒用登录状态。"""
    site = request.headers.get("sec-fetch-site")
    if site:
        return site in ("same-origin", "none")
    origin = request.headers.get("origin")
    if not origin:
        return True
    return urlsplit(origin).netloc in (request.headers.get("host"), urlsplit(settings.public_url).netloc)

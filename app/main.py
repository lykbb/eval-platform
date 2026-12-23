"""程序入口：组装页面和接口，处理出错提示。"""

import logging
import secrets
from contextlib import asynccontextmanager, suppress
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException
from starlette.middleware.sessions import SessionMiddleware

from . import __version__
from .auth import LoginRequired, current_user, ensure_admin
from .config import settings
from .db import engine, init_db
from .errors import UserError
from .routes import api, datasets, login, reports
from .routes import settings as settings_pages
from .web import BASE, render, same_origin

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # 默认会把群机器人地址打进日志，关掉
log = logging.getLogger("app")


def secret_key() -> str:
    """登录状态的签名密钥。第一次启动时生成，存在数据目录里。"""
    path = settings.data_dir / "secret_key"
    if not path.exists():
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600)
        path.write_text(secrets.token_hex(32))
    return path.read_text().strip()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    with Session(engine) as db:
        ensure_admin(db)
    log.info("%s %s 已启动，访问地址 %s", settings.app_name, __version__, settings.public_url)
    yield


app = FastAPI(
    title=settings.app_name,
    version=__version__,
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url="/api/openapi.json",  # 可以导入 Apifox、Postman
)
for router in (login.router, datasets.router, reports.router, settings_pages.router):
    app.include_router(router, include_in_schema=False)
app.include_router(api.router)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/", include_in_schema=False)
def home():
    return RedirectResponse("/datasets")


@app.get("/healthz", include_in_schema=False)
def healthz():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok", "version": __version__}


def from_script(request: Request) -> bool:
    """app.js 发来的请求会带这个头，出错时返回 JSON，由它显示在表单里。"""
    return "x-fetch" in request.headers


# ---------- 每个请求都要过的检查 ----------
@app.middleware("http")
async def guard(request: Request, call_next):
    is_api = request.url.path.startswith("/api/")
    if request.method not in ("GET", "HEAD", "OPTIONS") and not is_api and not same_origin(request):
        return JSONResponse({"detail": "请求来源不对，请从平台页面操作"}, 403)
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > (settings.max_upload_mb + 10) * 1024 * 1024:
        return JSONResponse({"detail": f"一次最多上传 {settings.max_upload_mb} MB"}, 413)
    response = await call_next(request)
    if from_script(request) and response.status_code == 303:
        # 页面脚本提交表单时，把跳转地址交给它去打开（fetch 自己跟着跳会把提示消息吃掉）
        response = JSONResponse({"location": response.headers["location"]})
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'self'",
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    # 样式和脚本每次都问一下服务器有没有更新，这样改完刷新就能看到
    response.headers.setdefault("Cache-Control", "no-cache" if request.url.path.startswith("/static/") else "no-store")
    return response


app.add_middleware(
    SessionMiddleware,
    secret_key=secret_key(),
    session_cookie="eval_session",
    max_age=settings.session_hours * 3600,
    https_only=settings.public_url.startswith("https://"),
)


# ---------- 出错提示：直接打开的页面显示错误页，接口和页面脚本返回 JSON ----------
def fail(request: Request, message: str, status: int):
    if request.url.path.startswith("/api/") or from_script(request):
        return JSONResponse({"detail": message}, status)
    # 出错时原来的数据库会话已经关了，左侧栏要显示的当前用户重新查一次
    request.state.user = None
    with Session(engine) as db, suppress(LoginRequired):
        current_user(request, db)
    return render(request, "error.html", status, message=message)


@app.exception_handler(LoginRequired)
def on_login_required(request: Request, _: LoginRequired):
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(f"/login?next={quote(target if request.method == 'GET' else '/')}", 303)


@app.exception_handler(UserError)
def on_user_error(request: Request, exc: UserError):
    return fail(request, str(exc), exc.status)


@app.exception_handler(RequestValidationError)
def on_validation_error(request: Request, exc: RequestValidationError):
    names = "、".join(dict.fromkeys(str(error["loc"][-1]) for error in exc.errors()))
    return fail(request, f"有内容没填或格式不对：{names}", 422)


@app.exception_handler(HTTPException)
def on_http_error(request: Request, exc: HTTPException):
    return fail(request, "页面不存在" if exc.status_code == 404 else str(exc.detail), exc.status_code)


@app.exception_handler(IntegrityError)
def on_conflict(request: Request, exc: IntegrityError):
    log.warning("数据冲突：%s", exc.orig)
    return fail(request, "可能有人同时在改这份内容，请刷新后重试", 409)

"""登录和退出。"""

import secrets

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy.orm import Session

from .. import auth, feishu
from ..config import settings
from ..db import get_db
from ..errors import UserError
from ..web import redirect, render, safe_next

router = APIRouter()


@router.get("/login")
def login_page(request: Request, next: str = "/"):
    if request.session.get("uid"):
        return redirect(safe_next(next))
    return render(request, "login.html", next=safe_next(next))


@router.post("/login")
def login(
    request: Request,
    username: str = Form(""),
    password: str = Form(""),
    next: str = Form("/"),
    db: Session = Depends(get_db),
):
    try:
        auth.sign_in(request, db, auth.password_login(db, username, password))
    except UserError as exc:
        return render(request, "login.html", exc.status, next=safe_next(next), username=username, error=str(exc))
    return redirect(safe_next(next))


@router.get("/login/feishu")
def feishu_login(request: Request, next: str = "/"):
    if not settings.feishu_login:
        raise UserError("还没有配置飞书登录", 404)
    state = secrets.token_urlsafe(16)
    request.session.update(feishu_state=state, feishu_next=safe_next(next))
    return redirect(feishu.login_url(state))


@router.get("/login/feishu/callback")
def feishu_callback(request: Request, code: str = "", state: str = "", db: Session = Depends(get_db)):
    expected = request.session.pop("feishu_state", None)
    next_url = request.session.pop("feishu_next", "/")
    try:
        if not code:
            raise UserError("你取消了飞书授权")
        if not expected or not secrets.compare_digest(state, expected):
            raise UserError("登录已过期，请重新点一次飞书登录")
        auth.sign_in(request, db, auth.save_profile(db, "feishu", feishu.fetch_user(code)))
    except UserError as exc:
        return render(request, "login.html", exc.status, next=next_url, error=str(exc))
    return redirect(next_url)


@router.post("/logout")
def logout(request: Request):
    request.session.clear()
    return redirect("/login")

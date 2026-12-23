"""设置（只有管理员能进）：集成检查、接口令牌、用户。"""

from fastapi import APIRouter, Depends, Form, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import ad, check, feishu
from ..auth import admin_user, new_token
from ..config import settings
from ..db import ApiToken, User, get_db
from ..errors import UserError
from ..web import redirect, render

router = APIRouter(prefix="/settings")


# ---------- 集成检查 ----------
@router.get("")
def integrations(request: Request, _: User = Depends(admin_user)):
    return render(
        request,
        "settings_check.html",
        tab="check",
        results=check.run(),
        hint=check.address_hint(request.headers.get("host", "")),
        notice=feishu.last_notice,
    )


@router.post("/test-ad")
def test_ad(request: Request, username: str = Form(""), password: str = Form(""), _: User = Depends(admin_user)):
    try:
        profile = ad.login(username.strip(), password)
    except UserError as exc:
        return redirect("/settings", request, str(exc), "error")
    if profile is None:
        return redirect("/settings", request, "能连上 AD，但账号或密码不对", "error")
    detail = "，".join(filter(None, [profile["name"], profile["department"], profile["email"]]))
    return redirect("/settings", request, f"域账号登录正常：{detail}")


@router.post("/test-feishu")
def test_feishu(request: Request, user: User = Depends(admin_user)):
    try:
        feishu.send_card(
            f"{settings.app_name}：测试消息",
            [("说明", "收到这条消息，说明群通知已经打通"), ("操作人", user.name)],
            settings.base_url,
        )
    except UserError as exc:
        return redirect("/settings", request, str(exc), "error")
    return redirect("/settings", request, "测试消息已发出，请到飞书群里确认")


# ---------- 接口令牌 ----------
@router.get("/tokens")
def tokens(request: Request, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    return token_page(request, db)


def token_page(request: Request, db: Session, created: str = ""):
    rows = db.scalars(select(ApiToken).order_by(ApiToken.id.desc())).all()
    return render(request, "settings_tokens.html", tab="tokens", tokens=rows, created=created)


@router.post("/tokens")
def create_token(
    request: Request,
    name: str = Form("", max_length=100),
    user: User = Depends(admin_user),
    db: Session = Depends(get_db),
):
    if not name.strip():
        raise UserError("给令牌起个名字，方便以后知道是谁在用")
    # 不跳转，直接显示页面：令牌原文只在这一次能看到
    return token_page(request, db, new_token(db, user, name.strip()))


@router.post("/tokens/{token_id}/delete")
def delete_token(request: Request, token_id: int, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    token = db.get(ApiToken, token_id)
    if token:
        db.delete(token)
        db.commit()
    return redirect("/settings/tokens", request, "令牌已删除，用它的程序会立刻失效")


# ---------- 用户 ----------
@router.get("/users")
def users(request: Request, _: User = Depends(admin_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).order_by(User.is_active.desc(), User.id)).all()
    return render(request, "settings_users.html", tab="users", users=rows)


@router.post("/users/{user_id}")
def update_user(
    request: Request,
    user_id: int,
    action: str = Form(...),
    admin: User = Depends(admin_user),
    db: Session = Depends(get_db),
):
    target = db.get(User, user_id)
    if target is None:
        raise UserError("用户不存在", 404)
    if target.id == admin.id:
        raise UserError("不能改自己的权限，请让另一位管理员操作")
    changes = {
        "grant": ("is_admin", True, "已设为管理员"),
        "revoke": ("is_admin", False, "已取消管理员"),
        "enable": ("is_active", True, "已启用"),
        "disable": ("is_active", False, "已停用，对方会立刻退出登录"),
    }
    if action not in changes:
        raise UserError("不支持的操作")
    attribute, value, message = changes[action]
    setattr(target, attribute, value)
    db.commit()
    return redirect("/settings/users", request, f"{target.name}：{message}")

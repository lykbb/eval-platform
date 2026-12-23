"""登录、权限和接口令牌。

权限规则很简单：登录后都能看、能新建、能改评测集数据；删除，以及改别人的报告，只有创建人和管理员可以。
"""

import hashlib
import hmac
import logging
import secrets
import time
from collections import defaultdict

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ad
from .config import settings
from .db import ApiToken, User, get_db, now
from .errors import UserError

log = logging.getLogger(__name__)


class LoginRequired(Exception):
    pass


# ---------- 密码（只有本地管理员用得到） ----------
def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    salt, _, expected = stored.partition("$")
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600_000)
    return hmac.compare_digest(digest.hex(), expected)


def ensure_admin(db: Session) -> None:
    """启动时保证本地管理员存在。忘了密码就在 .env 里改 ADMIN_PASSWORD 再重启。"""
    username = settings.admin_username.strip().lower()
    admin = db.scalar(select(User).where(User.source == "local", User.username == username))
    if admin and (not settings.admin_password or verify_password(settings.admin_password, admin.password_hash)):
        return
    password = settings.admin_password or secrets.token_urlsafe(12)
    if admin is None:
        admin = User(source="local", username=username, name="管理员", is_admin=True)
        db.add(admin)
    admin.password_hash = hash_password(password)
    db.commit()
    if not settings.admin_password:
        log.warning("已创建管理员账号 %s，初始密码 %s（只显示这一次）", username, password)


# ---------- 登录 ----------
class Limiter:
    """同一账号 10 分钟内输错 5 次就先不让试了，也避免把域账号试到锁定。"""

    window = 600
    limit = 5

    def __init__(self):
        self.failures: dict[str, list[float]] = defaultdict(list)

    def check(self, username: str) -> None:
        recent = [at for at in self.failures.pop(username, []) if time.time() - at < self.window]
        if recent:
            self.failures[username] = recent
        if len(recent) >= self.limit:
            raise UserError("输错次数太多，请 10 分钟后再试", 429)

    def fail(self, username: str) -> None:
        self.failures[username].append(time.time())

    def reset(self, username: str) -> None:
        self.failures.pop(username, None)


limiter = Limiter()


def password_login(db: Session, username: str, password: str) -> User:
    """先认本地账号，再认公司 AD。"""
    username = username.strip().lower()
    limiter.check(username)
    user = db.scalar(select(User).where(User.source == "local", User.username == username))
    if user:
        if not verify_password(password, user.password_hash):
            user = None
    elif settings.ad_server:
        profile = ad.login(username, password)
        user = save_profile(db, "ad", profile) if profile else None
    if user is None:
        limiter.fail(username)
        raise UserError("账号或密码不对", 401)
    limiter.reset(username)
    return user


def save_profile(db: Session, source: str, profile: dict) -> User:
    """第一次登录时建账号，之后每次登录同步姓名、邮箱、部门。"""
    user = db.scalar(select(User).where(User.source == source, User.username == profile["username"]))
    if user is None:
        user = User(source=source, username=profile["username"])
        db.add(user)
    user.name, user.email, user.department = profile["name"], profile["email"], profile["department"]
    admins = {name.strip().lower() for name in settings.admin_users.split(",")}
    if source == "ad" and user.username in admins:
        user.is_admin = True
    db.commit()
    return user


def sign_in(request: Request, db: Session, user: User) -> None:
    if not user.is_active:
        raise UserError("账号已停用，请联系平台管理员", 403)
    user.last_login_at = now()
    db.commit()
    request.session.clear()
    request.session.update(uid=user.id, at=int(time.time()))
    log.info("%s（%s）登录", user.name, user.source)


# ---------- 页面权限 ----------
def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    uid, at = request.session.get("uid"), request.session.get("at", 0)
    user = db.get(User, uid) if uid and time.time() - at < settings.session_hours * 3600 else None
    if user is None or not user.is_active:
        request.session.clear()
        raise LoginRequired
    request.state.user = user
    return user


def admin_user(user: User = Depends(current_user)) -> User:
    if not user.is_admin:
        raise UserError("这个页面只有管理员能看", 403)
    return user


def can_manage(user: User, record) -> bool:
    return user.is_admin or record.created_by_id == user.id


def ensure_manage(user: User, record) -> None:
    if not can_manage(user, record):
        raise UserError("只有创建人和管理员可以这样做", 403)


# ---------- 接口令牌 ----------
def new_token(db: Session, user: User, name: str) -> str:
    """返回令牌原文。库里只存哈希，所以原文只在创建时能看到。"""
    raw = "ep_" + secrets.token_urlsafe(32)
    db.add(ApiToken(name=name, token_hash=_hash(raw), prefix=raw[:9], created_by_id=user.id))
    db.commit()
    return raw


def _hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def api_token(
    credentials: HTTPAuthorizationCredentials | None = Depends(HTTPBearer(auto_error=False)),
    db: Session = Depends(get_db),
) -> ApiToken:
    token = None
    if credentials:
        token = db.scalar(select(ApiToken).where(ApiToken.token_hash == _hash(credentials.credentials)))
    if token is None or not token.created_by.is_active:
        raise UserError("接口令牌不对。请在请求头里带上 Authorization: Bearer 令牌", 401)
    token.last_used_at = now()
    db.commit()
    return token

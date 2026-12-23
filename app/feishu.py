"""飞书对接：群机器人通知、用飞书账号登录。

官方文档：
- 群机器人 https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot
- 网页登录 https://open.feishu.cn/document/sso/web-application-end-user-consent/guide
"""

import base64
import hashlib
import hmac
import logging
import time
from urllib.parse import urlencode, urlsplit

import httpx

from .config import settings
from .errors import UserError

log = logging.getLogger(__name__)

# 最近一次发通知的结果，显示在「集成检查」页，方便发现通知没发出去
last_notice: dict = {}


# ---------- 群通知 ----------
def notify(title: str, lines: list[tuple[str, str]], path: str, color: str = "blue") -> None:
    """后台发群通知。失败只记录，不影响用户正在做的操作。"""
    if not settings.feishu_webhook_url:
        return
    try:
        send_card(title, lines, settings.base_url + path, color)
        last_notice.update(ok=True, message="发送成功", at=time.time())
    except UserError as exc:
        log.warning("飞书群通知发送失败：%s", exc)
        last_notice.update(ok=False, message=str(exc), at=time.time())


def send_card(title: str, lines: list[tuple[str, str]], link: str, color: str = "blue") -> None:
    # 内容一律用 plain_text，防止标题里带的特殊标记触发 @所有人 之类的效果
    elements: list[dict] = [
        {"tag": "div", "text": {"tag": "plain_text", "content": f"{name}：{value}"}} for name, value in lines if value
    ]
    button = {"tag": "button", "type": "primary", "url": link, "text": {"tag": "plain_text", "content": "打开查看"}}
    elements.append({"tag": "action", "actions": [button]})
    card = {"header": {"title": {"tag": "plain_text", "content": title}, "template": color}, "elements": elements}
    payload: dict = {"msg_type": "interactive", "card": card}
    if settings.feishu_webhook_secret:
        timestamp = str(int(time.time()))
        payload |= {"timestamp": timestamp, "sign": sign(settings.feishu_webhook_secret, timestamp)}
    _call("POST", settings.feishu_webhook_url, json=payload)


def sign(secret: str, timestamp: str) -> str:
    digest = hmac.new(f"{timestamp}\n{secret}".encode(), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


# ---------- 登录 ----------
def callback_url() -> str:
    """要登记到飞书应用「安全设置 → 重定向 URL」里的地址。"""
    return settings.base_url + "/login/feishu/callback"


def login_url(state: str) -> str:
    query = {
        "client_id": settings.feishu_app_id,
        "response_type": "code",
        "redirect_uri": callback_url(),
        "state": state,
    }
    return f"{settings.feishu_accounts_url}/open-apis/authen/v1/authorize?{urlencode(query)}"


def fetch_user(code: str) -> dict:
    """用登录回调里的 code 换用户资料。"""
    token = _call(
        "POST",
        f"{settings.feishu_open_url}/open-apis/authen/v2/oauth/token",
        json={
            "grant_type": "authorization_code",
            "client_id": settings.feishu_app_id,
            "client_secret": settings.feishu_app_secret,
            "code": code,
            "redirect_uri": callback_url(),
        },
    )["access_token"]
    data = _call(
        "GET",
        f"{settings.feishu_open_url}/open-apis/authen/v1/user_info",
        headers={"Authorization": f"Bearer {token}"},
    )["data"]
    return {
        "username": data["open_id"],
        "name": data.get("name") or data["open_id"],
        "email": data.get("enterprise_email") or data.get("email") or "",
        "department": "",
    }


def check_app() -> None:
    """用 App ID 和 App Secret 换一次应用凭证，能换到就说明填对了。"""
    _call(
        "POST",
        f"{settings.feishu_open_url}/open-apis/auth/v3/tenant_access_token/internal",
        json={"app_id": settings.feishu_app_id, "app_secret": settings.feishu_app_secret},
    )


def _call(method: str, url: str, **kwargs) -> dict:
    host = urlsplit(url).netloc
    try:
        response = httpx.request(method, url, timeout=10, **kwargs)
        data = response.json()
    except httpx.InvalidURL as exc:
        raise UserError("飞书地址填得不对，请检查 .env") from exc
    except httpx.HTTPError as exc:
        log.warning("请求飞书 %s 失败：%r", host, exc)
        raise UserError(f"连不上飞书，请检查服务器能不能访问 {host}", 502) from exc
    except ValueError as exc:
        raise UserError(f"{host} 返回的内容不对（HTTP {response.status_code}），可能被公司网关拦截了", 502) from exc
    if data.get("code", 0) != 0:
        message = data.get("msg") or data.get("error_description") or data.get("error") or ""
        raise UserError(f"飞书返回错误 {data['code']}：{message}", 502)
    return data

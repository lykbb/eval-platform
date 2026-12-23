"""集成检查：配置填得对不对、公司的服务通不通。

页面在「设置 → 集成检查」，服务器上也可以直接运行：
    docker compose exec app python -m app.check
"""

import os
import shutil
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import ad, feishu
from .config import settings
from .errors import UserError


@dataclass
class Result:
    name: str
    state: str  # ok 正常 / fail 有问题 / off 没配置
    detail: str


def run() -> list[Result]:
    return [check_storage(), check_ad(), check_webhook(), check_feishu_login()]


def check_storage() -> Result:
    folder = settings.data_dir.resolve()
    if not os.access(folder, os.W_OK):
        return Result("数据目录", "fail", f"{folder} 不能写入，请检查目录权限")
    free = shutil.disk_usage(folder).free / 1024**3
    return Result("数据目录", "ok" if free > 1 else "fail", f"{folder}，剩余空间 {free:.1f} GB")


def check_ad() -> Result:
    if not settings.ad_server:
        return Result("公司 AD", "off", "没有配置 AD_SERVER，现在只能用本地管理员登录")
    try:
        domain = ad.ping()
    except UserError as exc:
        return Result("公司 AD", "fail", str(exc))
    if domain and not ad.base_dn().lower().endswith(domain.lower()):
        return Result("公司 AD", "fail", f"能连上，但域是 {domain}，和配置的 {ad.base_dn()} 对不上，请检查 AD_DOMAIN")
    encrypted = all(
        part.strip().lower().startswith("ldaps://") for part in settings.ad_server.split(",") if part.strip()
    )
    detail = f"能连上，域是 {domain or ad.base_dn()}"
    if not encrypted:
        detail += "。现在用的是不加密连接，域密码会明文经过内网，正式使用前请换成 ldaps://"
    elif not settings.ad_verify_tls:
        detail += "。现在没有校验证书，正式使用前请填 AD_CA_FILE 并去掉 AD_VERIFY_TLS=false"
    return Result("公司 AD", "ok", detail)


def check_webhook() -> Result:
    if not settings.feishu_webhook_url:
        return Result("飞书群通知", "off", "没有配置 FEISHU_WEBHOOK_URL，上传报告时不会发通知")
    if "/open-apis/bot/v2/hook/" not in settings.feishu_webhook_url:
        return Result("飞书群通知", "fail", "FEISHU_WEBHOOK_URL 不像群机器人的地址，应该包含 /open-apis/bot/v2/hook/")
    return Result("飞书群通知", "ok", "已配置，点「发测试消息」确认群里能收到")


def check_feishu_login() -> Result:
    if not settings.feishu_login:
        return Result("飞书登录", "off", "没有配置 FEISHU_APP_ID 和 FEISHU_APP_SECRET，登录页不显示飞书登录")
    try:
        feishu.check_app()
    except UserError as exc:
        return Result("飞书登录", "fail", str(exc))
    return Result("飞书登录", "ok", f"应用凭证正确。飞书后台的重定向 URL 要填 {feishu.callback_url()}")


def address_hint(host: str) -> str:
    """正在用的地址和 PUBLIC_URL 不一致时给个提醒，否则飞书登录和通知里的链接会打不开。"""
    if urlsplit(settings.public_url).netloc == host:
        return ""
    return (
        f"你现在用 {host} 打开平台，但 PUBLIC_URL 填的是 {settings.public_url}。"
        "飞书消息里的链接和飞书登录会用后者，请改成大家实际访问的地址。"
    )


if __name__ == "__main__":
    labels = {"ok": "[正常]  ", "fail": "[有问题]", "off": "[未配置]"}
    for result in run():
        print(labels[result.state], f"{result.name}：{result.detail}")

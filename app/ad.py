"""公司 AD 域账号登录。

做法：拿用户输入的账号密码去域控验证一次，通过后再查姓名、邮箱、部门。
不需要服务账号，平台也不保存域密码。
"""

import logging
import re
import ssl

import ldap3
from ldap3.core.exceptions import LDAPException
from ldap3.utils.conv import escape_filter_chars

from .config import settings
from .errors import UserError

log = logging.getLogger(__name__)

# AD 拒绝登录时附带的原因代码。账号不存在（525）和密码错误（52e）不区分，统一提示账号或密码不对
REASONS = {
    "530": "当前时间段不允许这个域账号登录",
    "531": "这个域账号不允许从平台服务器登录，请联系 IT",
    "532": "域密码已过期，请先在公司电脑上改密码",
    "533": "域账号已停用，请联系 IT",
    "701": "域账号已过期，请联系 IT",
    "773": "域账号需要先改初始密码，请在公司电脑上改好再登录",
    "775": "域账号已锁定，请稍后再试或联系 IT",
}


def base_dn() -> str:
    """查账号的起点。没填就按域名推：corp.example.com 对应 DC=corp,DC=example,DC=com。"""
    return settings.ad_base_dn or ",".join(f"DC={part}" for part in settings.ad_domain.split(".") if part)


def login(username: str, password: str) -> dict | None:
    """验证通过返回账号资料，账号或密码不对返回 None，其他情况抛 UserError。

    账号支持三种写法：zhangsan、CORP\\zhangsan、zhangsan@corp.example.com。
    """
    if not username or not password:
        return None  # 密码为空时 AD 会当成匿名访问而「成功」，必须先挡掉
    if "@" in username or "\\" in username:
        bind_name = username
    else:
        bind_name = (settings.ad_user_format or "{username}@" + settings.ad_domain).replace("{username}", username)

    conn = _connect(bind_name, password)
    try:
        if not conn.bound:
            _explain_reject(conn.result)  # 停用、锁定、密码过期这些会直接抛出具体提示
            return None
        account = _account_name(conn, username)
        entry = _find(conn, account)
    except LDAPException as exc:
        log.warning("AD 查询失败：%s", exc)
        raise UserError("域账号验证通过，但查询账号资料时出错，请稍后再试", 502) from exc
    finally:
        conn.unbind()
    if entry is None:
        if settings.ad_group_dn:
            raise UserError("你的账号还没有开通平台权限，请联系管理员加到允许登录的 AD 组", 403)
        raise UserError("域账号验证通过，但没查到账号资料，请管理员检查 AD_BASE_DN", 502)
    return entry


def ping() -> str:
    """不用账号，只检查能不能连上域控。返回域的名称，例如 DC=corp,DC=example,DC=com。"""
    conn = _connect()
    names = conn.server.info.other.get("defaultNamingContext", []) if conn.server.info else []
    conn.unbind()
    return names[0] if names else ""


def _connect(user: str | None = None, password: str | None = None) -> ldap3.Connection:
    """依次尝试每台域控，返回已经发过验证请求的连接；都连不上就抛 UserError。"""
    reason = "没有配置 AD_SERVER"
    for url in filter(None, (part.strip() for part in settings.ad_server.split(","))):
        try:
            tls = ldap3.Tls(
                validate=ssl.CERT_REQUIRED if settings.ad_verify_tls else ssl.CERT_NONE,
                ca_certs_file=settings.ad_ca_file or None,
            )
            server = ldap3.Server(url, tls=tls, connect_timeout=5, get_info=ldap3.NONE if user else ldap3.DSA)
            conn = ldap3.Connection(server, user=user, password=password, receive_timeout=10)
            conn.bind()
            return conn
        except LDAPException as exc:
            reason = _explain_failure(str(exc))
            log.warning("连接域控 %s 失败：%s", url, exc)
    raise UserError(f"连不上公司 AD：{reason}", 502)


def _account_name(conn: ldap3.Connection, typed: str) -> str:
    """问域控「我是谁」，拿到标准账号名，避免用户输入的写法和 AD 里登记的不一致。"""
    try:
        identity = conn.extend.standard.who_am_i() or ""  # 形如 u:CORP\zhangsan
    except LDAPException:
        identity = ""
    if "\\" in identity:
        return identity.split("\\")[-1]
    return typed.split("\\")[-1].split("@")[0]


def _find(conn: ldap3.Connection, account: str) -> dict | None:
    query = f"(&(objectClass=user)(sAMAccountName={escape_filter_chars(account)})"
    if settings.ad_group_dn:
        # 中间这串数字让 AD 把嵌套的子组也算进去
        query += f"(memberOf:1.2.840.113556.1.4.1941:={escape_filter_chars(settings.ad_group_dn)})"
    query += ")"
    conn.search(base_dn(), query, attributes=["sAMAccountName", "displayName", "mail", "department"])
    entry = next((item for item in conn.response or [] if item["type"] == "searchResEntry"), None)
    if entry is None:
        return None

    def value(name: str) -> str:
        found = entry["attributes"].get(name) or ""
        return str(found[0] if isinstance(found, list) else found)

    username = value("sAMAccountName") or account
    return {
        "username": username.lower(),
        "name": value("displayName") or username,
        "email": value("mail"),
        "department": value("department"),
    }


def _explain_reject(result: dict) -> None:
    if result["description"] == "strongerAuthRequired":
        raise UserError("公司 AD 要求加密连接，请管理员把 AD_SERVER 改成 ldaps:// 开头的地址", 502)
    code = re.search(r"data (\w+)", result.get("message") or "")
    if code and code[1] in REASONS:
        raise UserError(REASONS[code[1]], 403)
    if result["description"] != "invalidCredentials":
        log.warning("AD 拒绝登录：%s", result)
        raise UserError(f"公司 AD 拒绝了登录请求（{result['description']}），请联系管理员", 502)


def _explain_failure(error: str) -> str:
    lowered = error.lower()
    if "certificate verify failed" in lowered:
        return "域控的证书不受信任，请把公司根证书放进 data 目录并填好 AD_CA_FILE"
    if "doesn't match any name" in lowered:
        return "证书上的名字和 AD_SERVER 里填的不一致，请填域控的完整主机名，不要填 IP"
    if "ca public key file" in lowered or "permission denied" in lowered:
        return "读不到 AD_CA_FILE 指向的证书文件，请检查路径和权限"
    if "timed out" in lowered or "timeout" in lowered:
        return "连接超时，可能是防火墙没放行"
    if "refused" in lowered:
        return "端口没开，请检查 AD_SERVER 的地址和端口"
    if "invalid server address" in lowered or "name or service not known" in lowered or "getaddrinfo" in lowered:
        return "域控地址解析不了，请检查 AD_SERVER 和服务器的 DNS"
    return error

import httpx
import pytest

from app import ad, feishu
from app.config import settings
from app.errors import UserError

from .conftest import login


def test_pages_need_login(guest):
    response = guest.get("/reports?q=a")
    assert response.status_code == 303
    assert response.headers["location"] == "/login?next=/reports%3Fq%3Da"


def test_local_admin(guest):
    assert "账号或密码不对" in login(guest, "admin", "wrong").text
    response = guest.post("/login", data={"username": " Admin ", "password": "admin-pass", "next": "/reports"})
    assert response.headers["location"] == "/reports"
    assert guest.get("/settings").status_code == 200
    guest.post("/logout")
    assert guest.get("/datasets").status_code == 303


@pytest.mark.parametrize("target", ["//evil.com", "https://evil.com", "/\\evil.com"])
def test_next_only_allows_local_pages(guest, target):
    response = guest.post("/login", data={"username": "admin", "password": "admin-pass", "next": target})
    assert response.headers["location"] == "/"


def test_too_many_failures(guest):
    for _ in range(5):
        login(guest, "admin", "wrong")
    response = login(guest, "admin", "admin-pass")
    assert response.status_code == 429
    assert "10 分钟" in response.text


def test_ad_user_is_created_with_profile(guest, ad_users, monkeypatch):
    monkeypatch.setattr(settings, "admin_users", "lisi")
    login(guest, "ZhangSan", "pw")
    assert "张三" in guest.get("/datasets").text
    assert guest.get("/settings").status_code == 403
    guest.post("/logout")
    login(guest, "lisi", "pw")
    page = guest.get("/settings/users").text
    assert "产品部" in page and "研发部" in page


def test_local_account_never_goes_to_ad(guest, ad_users):
    ad_users["admin"] = ("pw", "域里的 admin", "")
    assert login(guest, "admin", "pw").status_code == 401


def test_disabled_user_is_kicked_out(admin, member):
    assert member.get("/datasets").status_code == 200
    admin.post("/settings/users/2", data={"action": "disable"})
    assert member.get("/datasets").status_code == 303
    assert "已停用" in login(member, "zhangsan", "pw").text


# ---------- AD 细节 ----------
class FakeConnection:
    def __init__(self, bound=True, result=None, entries=()):
        self.bound, self.result, self.response = bound, result, list(entries)
        self.queries = []
        self.extend = self
        self.standard = self

    def who_am_i(self):
        return "u:CORP\\ZhangSan"

    def search(self, base, query, attributes):
        self.queries.append((base, query))

    def unbind(self):
        pass


def use_connection(monkeypatch, conn):
    names = []
    monkeypatch.setattr(settings, "ad_domain", "corp.example.com")
    monkeypatch.setattr(ad, "_connect", lambda user=None, password=None: names.append(user) or conn)
    return names


def test_ad_login_reads_profile(monkeypatch):
    entry = {
        "type": "searchResEntry",
        "attributes": {"sAMAccountName": "ZhangSan", "displayName": "张三", "mail": ["z@corp.com"], "department": []},
    }
    conn = FakeConnection(entries=[{"type": "searchResRef"}, entry])
    names = use_connection(monkeypatch, conn)
    assert ad.login("san.zhang", "pw") == {
        "username": "zhangsan",
        "name": "张三",
        "email": "z@corp.com",
        "department": "",
    }
    assert names == ["san.zhang@corp.example.com"]
    assert conn.queries == [("DC=corp,DC=example,DC=com", "(&(objectClass=user)(sAMAccountName=ZhangSan))")]


def test_ad_account_formats(monkeypatch):
    names = use_connection(
        monkeypatch, FakeConnection(False, {"description": "invalidCredentials", "message": "data 52e"})
    )
    assert ad.login("CORP\\zhangsan", "x") is None
    assert ad.login("z@other.com", "x") is None
    monkeypatch.setattr(settings, "ad_user_format", "CORP\\{username}")
    assert ad.login("zhangsan", "x") is None
    assert names == ["CORP\\zhangsan", "z@other.com", "CORP\\zhangsan"]


def test_ad_empty_password_is_rejected_without_asking(monkeypatch):
    names = use_connection(monkeypatch, FakeConnection())
    assert ad.login("zhangsan", "") is None
    assert names == []


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        ({"description": "invalidCredentials", "message": "AcceptSecurityContext error, data 775, v4563"}, "已锁定"),
        ({"description": "invalidCredentials", "message": "AcceptSecurityContext error, data 532, v4563"}, "已过期"),
        ({"description": "strongerAuthRequired", "message": ""}, "ldaps://"),
    ],
)
def test_ad_explains_why(monkeypatch, result, expected):
    use_connection(monkeypatch, FakeConnection(False, result))
    with pytest.raises(UserError, match=expected):
        ad.login("zhangsan", "pw")


def test_ad_group_limit(monkeypatch):
    conn = FakeConnection()
    use_connection(monkeypatch, conn)
    monkeypatch.setattr(settings, "ad_group_dn", "CN=Eval,DC=corp")
    with pytest.raises(UserError, match="没有开通"):
        ad.login("zhangsan", "pw")
    assert "memberOf:1.2.840.113556.1.4.1941:=CN=Eval,DC=corp" in conn.queries[0][1]


# ---------- 飞书登录 ----------
def test_feishu_login(guest, monkeypatch):
    assert guest.get("/login/feishu").status_code == 404
    monkeypatch.setattr(settings, "feishu_app_id", "cli_x")
    monkeypatch.setattr(settings, "feishu_app_secret", "secret")
    calls = []

    def fake_request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        if url.endswith("/oauth/token"):
            return httpx.Response(200, json={"code": 0, "access_token": "u-1"})
        return httpx.Response(200, json={"code": 0, "data": {"open_id": "ou_1", "name": "王五", "email": "w@corp.com"}})

    monkeypatch.setattr(feishu.httpx, "request", fake_request)
    start = httpx.URL(guest.get("/login/feishu?next=/reports").headers["location"])
    assert start.host == "accounts.feishu.cn"
    assert start.params["redirect_uri"] == "http://localhost:8000/login/feishu/callback"

    assert "已过期" in guest.get("/login/feishu/callback?code=c&state=fake").text
    state = httpx.URL(guest.get("/login/feishu?next=/reports").headers["location"]).params["state"]
    response = guest.get(f"/login/feishu/callback?code=c&state={state}")
    assert response.headers["location"] == "/reports"
    assert calls[0][2]["json"]["code"] == "c"
    assert calls[1][2]["headers"] == {"Authorization": "Bearer u-1"}
    assert "王五" in guest.get("/reports").text

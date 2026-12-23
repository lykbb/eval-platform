import os
import tempfile

# 要在导入 app 之前设好，测试用单独的临时目录，不碰真实数据
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="eval-test-")

import pytest
from fastapi.testclient import TestClient

from app import auth, feishu
from app.config import Settings, settings
from app.db import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    """每个用例都从空库、默认配置开始，不受本机 .env 影响。"""
    for name, field in Settings.model_fields.items():
        if name not in ("data_dir", "database_url"):
            monkeypatch.setattr(settings, name, field.default)
    monkeypatch.setattr(settings, "admin_password", "admin-pass")
    auth.limiter.failures.clear()
    feishu.last_notice.clear()
    Base.metadata.drop_all(engine)


@pytest.fixture
def guest():
    with TestClient(app, follow_redirects=False) as client:
        yield client


@pytest.fixture
def admin(guest):
    login(guest, "admin", "admin-pass")
    return guest


def login(client, username, password):
    return client.post("/login", data={"username": username, "password": password})


@pytest.fixture
def ad_users(monkeypatch):
    """假的 AD：字典里有谁，谁就能登录。"""
    users = {"zhangsan": ("pw", "张三", "产品部"), "lisi": ("pw", "李四", "研发部")}

    def fake_login(username, password):
        found = users.get(username)
        if not found or found[0] != password:
            return None
        return {"username": username, "name": found[1], "email": f"{username}@corp.example.com", "department": found[2]}

    monkeypatch.setattr(settings, "ad_server", "ldaps://dc.corp.example.com")
    monkeypatch.setattr(auth.ad, "login", fake_login)
    return users


@pytest.fixture
def member(ad_users, admin):
    """普通同事，和 admin 是两个独立的浏览器。"""
    client = TestClient(app, follow_redirects=False)
    login(client, "zhangsan", "pw")
    return client

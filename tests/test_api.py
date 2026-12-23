import re

from sqlalchemy import inspect, text

from app.db import engine, init_db

from .test_datasets import upload as upload_dataset


def token(admin):
    page = admin.post("/settings/tokens", data={"name": "每日评测脚本"}).text
    return {"Authorization": "Bearer " + re.search(r"ep_[\w-]{20,}", page)[0]}


def test_upload_report_with_token(admin, guest):
    headers = token(admin)
    upload_dataset(admin)
    form = {"title": "夜间评测", "product": "智能客服", "dataset": "1:1", "conclusion": "conditional"}
    response = guest.post("/api/v1/reports", data=form, files=[("files", ("a.pdf", b"1"))], headers=headers)
    assert response.status_code == 201
    assert response.json()["dataset"] == "客服回归集 v1"
    assert response.json()["url"] == "http://localhost:8000/reports/1"
    assert "接口（每日评测脚本）" in admin.get("/reports/1").text
    assert guest.get("/api/v1/reports?product=智能客服", headers=headers).json()[0]["title"] == "夜间评测"
    assert guest.get("/api/v1/reports/1", headers=headers).json()["files"] == [{"name": "a.pdf", "size": 1}]

    bad = guest.post(
        "/api/v1/reports", data=form | {"conclusion": "好"}, files=[("files", ("a.pdf", b"1"))], headers=headers
    )
    assert bad.status_code == 400 and "结论" in bad.json()["detail"]


def test_read_items(admin, guest):
    headers = token(admin)
    upload_dataset(admin)
    admin.post("/datasets/1/items/2/delete")
    assert guest.get("/api/v1/datasets", headers=headers).json()[0]["latest_version"] == 1
    latest = guest.get("/api/v1/datasets/1/items", headers=headers).json()
    assert (latest["version"], len(latest["items"])) == (1, 2)
    current = guest.get("/api/v1/datasets/1/items?version=0", headers=headers).json()
    assert (current["version"], len(current["items"])) == (0, 1)
    assert guest.get("/api/v1/datasets/5/items", headers=headers).json() == {"detail": "评测集不存在，可能已经被删掉了"}


def test_token_is_required_and_can_be_revoked(admin, guest):
    headers = token(admin)
    assert guest.get("/api/v1/datasets").status_code == 401
    assert guest.get("/api/v1/datasets", headers={"Authorization": "Bearer ep_x"}).status_code == 401
    assert guest.get("/api/v1/datasets", headers=headers).status_code == 200
    admin.post("/settings/tokens/1/delete")
    assert guest.get("/api/v1/datasets", headers=headers).status_code == 401


def test_only_admin_opens_settings(member):
    assert member.get("/settings/tokens").status_code == 403
    assert member.post("/settings/tokens", data={"name": "x"}).status_code == 403


def test_posts_from_other_sites_are_refused(admin):
    for headers in ({"Sec-Fetch-Site": "cross-site"}, {"Origin": "http://evil.com"}, {"Origin": "null"}):
        assert admin.post("/logout", headers=headers).status_code == 403
    assert admin.post("/logout", headers={"Origin": "http://testserver"}).status_code == 303


def test_new_columns_are_added_on_start(admin):
    """以后给表加字段，老数据库启动时自动补上。"""
    with engine.begin() as conn:
        conn.execute(text("ALTER TABLE reports DROP COLUMN summary"))
    init_db()
    assert "summary" in {column["name"] for column in inspect(engine).get_columns("reports")}

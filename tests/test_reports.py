import io

import pytest
from openpyxl import Workbook

from app import feishu, preview
from app.config import settings

from .test_datasets import upload as upload_dataset


def upload(client, files=(("报告.md", b"# hi"),), **data):
    values = {"title": "2.3 上线评测", "product": "智能客服", "conclusion": "pass"} | data
    return client.post("/reports", data=values, files=[("files", file) for file in files])


def stored():
    return [path for path in settings.files_dir.rglob("*") if path.is_file()]


def test_upload_list_and_download(admin):
    upload_dataset(admin)
    before = len(stored())
    response = upload(admin, [("报告.md", b"# hi"), ("数据 1.xlsx", b"x")], dataset="1:1", eval_date="2026-12-01")
    assert response.headers["location"] == "/reports/1"
    page = admin.get("/reports/1").text
    assert "客服回归集 v1" in page and "数据 1.xlsx" in page
    download = admin.get("/reports/1/files/2")
    assert download.content == b"x"
    assert "filename*=UTF-8''%E6%95%B0%E6%8D%AE%201.xlsx" in download.headers["content-disposition"]
    assert "2.3 上线评测" in admin.get("/reports?q=上线&product=智能客服&conclusion=pass").text
    assert "没有符合条件" in admin.get("/reports?conclusion=fail").text
    assert "2.3 上线评测" in admin.get("/datasets/1?tab=reports").text

    # 评测集删掉后，报告还能看到当时用的是哪个
    admin.post("/datasets/1/delete")
    assert "客服回归集 v1" in admin.get("/reports/1").text
    admin.post("/reports/1/delete")
    assert admin.get("/reports/1").status_code == 404
    assert len(stored()) == before


def test_edit_and_files(admin, member):
    upload(member)
    form = {"title": "新标题", "product": "智能客服", "dataset": "keep", "conclusion": "fail"}
    member.post("/reports/1/edit", data=form)
    assert "不通过" in member.get("/reports/1").text
    assert member.post("/reports/1/files/1/delete").status_code == 400  # 至少留一个文件
    member.post("/reports/1/files", files={"files": ("b.txt", b"b")})
    assert member.post("/reports/1/files/1/delete").status_code == 303
    assert member.get("/reports/1/files/1").status_code == 404

    upload(admin)
    assert member.post("/reports/2/edit", data=form).status_code == 403
    assert member.post("/reports/2/delete").status_code == 403


@pytest.mark.parametrize(
    ("changes", "files", "expected"),
    [
        ({"title": " "}, [("a.md", b"x")], "标题和被测产品"),
        ({"dataset": "9:1"}, [("a.md", b"x")], "评测集不存在"),
        ({"eval_date": "昨天"}, [("a.md", b"x")], "评测日期"),
        ({}, [("a.md", b"x"), ("b.md", b"")], "空文件"),
    ],
)
def test_bad_upload_leaves_nothing_behind(admin, changes, files, expected):
    before = len(stored())
    response = upload(admin, files, **changes)
    assert response.status_code >= 400 and expected in response.text
    assert "还没有报告" in admin.get("/reports").text
    assert len(stored()) == before


def test_preview(admin):
    book = Workbook()
    book.active.append(["用例", "得分"])
    book.active.append(["<b>1</b>", 0.5])
    buffer = io.BytesIO()
    book.save(buffer)
    files = [
        ("a.md", "**粗** <script>x</script>".encode()),
        ("b.html", "<script>1</script>中".encode("gbk")),
        ("c.xlsx", buffer.getvalue()),
        ("d.zip", b"x"),
        ("e.pdf", b"%PDF"),
    ]
    upload(admin, files)
    pages = [admin.get(f"/reports/1/files/{number}/preview") for number in range(1, 6)]
    assert "<strong>粗</strong>" in pages[0].text and "<script>" not in pages[0].text
    assert pages[1].headers["content-security-policy"].startswith("sandbox")
    assert pages[1].headers["content-type"] == "text/html; charset=gb18030"
    assert "&lt;b&gt;1&lt;/b&gt;" in pages[2].text and "0.5" in pages[2].text
    assert pages[3].status_code == 415
    assert pages[4].headers["content-type"] == "application/pdf"
    assert not preview.available("d.zip")


def test_feishu_notice(admin, monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "feishu_webhook_url", "https://open.feishu.cn/open-apis/bot/v2/hook/x")
    monkeypatch.setattr(settings, "feishu_webhook_secret", "s")
    monkeypatch.setattr(settings, "public_url", "http://eval.corp.com/")
    monkeypatch.setattr(feishu, "_call", lambda method, url, json: sent.append(json) or {"code": 0})
    upload(admin, notify="true", summary="<at id=all></at>")
    upload(admin)  # 没勾选就不发
    assert len(sent) == 1
    card = sent[0]["card"]
    assert card["header"] == {
        "title": {"tag": "plain_text", "content": "新评测报告：2.3 上线评测"},
        "template": "green",
    }
    assert card["elements"][-1]["actions"][0]["url"] == "http://eval.corp.com/reports/1"
    assert {element["text"]["tag"] for element in card["elements"][:-1]} == {"plain_text"}
    assert sent[0]["sign"] == feishu.sign("s", sent[0]["timestamp"])


def test_feishu_failure_does_not_break_upload(admin, monkeypatch):
    monkeypatch.setattr(settings, "feishu_webhook_url", "http://127.0.0.1:9/open-apis/bot/v2/hook/x")
    assert upload(admin, notify="true").status_code == 303
    assert "连不上飞书" in admin.get("/settings").text

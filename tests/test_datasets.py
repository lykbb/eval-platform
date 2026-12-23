import io
import json
import re
from concurrent.futures import ThreadPoolExecutor

import pytest
from openpyxl import Workbook, load_workbook

from app import tables
from app.db import User
from app.errors import UserError
from app.routes import datasets

CSV = "id,input,expected_output\n1,年假能跨年吗,可以\n2,=1+1,2\n"


def upload(client, content=CSV, name="样本.csv", **data):
    values = {"name": "客服回归集", "product": "智能客服", "kind": "AI 问答"} | data
    return client.post("/datasets", data=values, files={"file": (name, content)})


def test_create_from_file_and_search(admin):
    assert upload(admin).headers["location"] == "/datasets/1"
    page = admin.get("/datasets/1").text
    assert "已新建并导入 2 条样本，存为 v1" in page
    assert "年假能跨年吗" in page
    assert "没有搜到" in admin.get("/datasets/1?q=打折").text
    assert "=1+1" not in admin.get("/datasets/1?q=年假").text
    assert "客服回归集" in admin.get("/datasets?q=客服&product=智能客服").text
    assert "没有符合条件" in admin.get("/datasets?q=100%25").text


def test_create_empty_then_add_items(admin):
    admin.post("/datasets", data={"name": "空的", "product": "助手", "kind": "Agent 任务"})
    form = admin.get("/datasets/1/items/new").text
    columns = re.search(r"name=\"columns\" value='(.*?)'", form)[1]
    assert json.loads(columns)[:3] == ["id", "input", "initial_state"]
    admin.post("/datasets/1/items/new", data={"columns": columns, "value1": "订会议室\r\n6 个人"})
    items = admin.get("/datasets/1/export?format=json").json()
    assert items[0]["input"] == "订会议室\n6 个人"
    response = admin.post("/datasets/1/items/new", data={"columns": columns}, headers={"X-Fetch": "1"})
    assert response.json() == {"detail": "至少要填一项内容"}


def test_edit_and_versions(admin):
    upload(admin)
    edit = {"columns": '["input"]', "value0": "年假能跨年用吗"}
    response = admin.post("/datasets/1/items/1?back=%3Fq%3D年假", data=edit)
    assert response.headers["location"].startswith("/datasets/1?q=")
    assert "有改动还没存版本" in admin.get("/datasets/1").text

    admin.post("/datasets/1/versions", data={"note": "改了问法"})
    assert "改了问法" in admin.get("/datasets/1?tab=versions").text
    assert admin.get("/datasets/1/export?format=json&version=1").json()[0]["input"] == "年假能跨年吗"
    latest = admin.get("/datasets/1/export?format=json&version=2").json()[0]
    assert latest == {"id": "1", "input": "年假能跨年用吗", "expected_output": "可以"}

    admin.post("/datasets/1/items/2/delete")
    assert len(admin.get("/datasets/1/export?format=json").json()) == 1
    admin.post("/datasets/1/versions/1/restore")
    assert len(admin.get("/datasets/1/export?format=json").json()) == 2
    old = admin.get("/datasets/1?version=1&q=年假").text
    assert "只能看不能改" in old and "=1+1" not in old
    assert admin.get("/datasets/1?version=9").status_code == 404


def test_import_append_and_replace(admin):
    upload(admin)
    more = json.dumps([{"input": "新问题", "工具": ["搜索", "下单"]}])
    admin.post("/datasets/1/import", data={"mode": "append"}, files={"file": ("a.json", more)})
    items = admin.get("/datasets/1/export?format=json").json()
    assert len(items) == 3 and items[2]["工具"] == ["搜索", "下单"]
    admin.post("/datasets/1/import", data={"mode": "replace", "keep": "true"}, files={"file": ("a.json", more)})
    assert admin.get("/datasets/1/export?format=json&version=2").json() == json.loads(more)

    bad = admin.post("/datasets/1/import", files={"file": ("a.txt", "x")}, headers={"X-Fetch": "1"})
    assert bad.status_code == 400 and "只支持" in bad.json()["detail"]
    assert len(admin.get("/datasets/1/export?format=json").json()) == 1


def test_changes_at_the_same_time(admin):
    """几个人同时导入、加样本、存版本：都要成功，版本号不重复，样本不丢。"""
    upload(admin)

    def change(n):
        if n % 3 == 0:
            return admin.post("/datasets/1/versions", data={"note": f"第 {n} 次"})
        if n % 3 == 1:
            return admin.post("/datasets/1/items/new", data={"columns": '["input"]', "value0": f"新增 {n}"})
        return admin.post("/datasets/1/import", files={"file": ("a.csv", f"input,列{n}\n导入 {n},x\n")})

    with ThreadPoolExecutor(8) as pool:
        assert {response.status_code for response in pool.map(change, range(24))} == {303}
    items = admin.get("/datasets/1/export?format=json").json()
    assert len(items) == 2 + 16
    header = admin.get("/datasets/1/export?format=csv").text.splitlines()[0]
    assert all(f"列{n}" in header for n in range(2, 24, 3))
    assert "v9" in admin.get("/datasets/1?tab=versions").text


def test_conflict_page(admin, monkeypatch):
    def clash(db, *_):
        db.add(User(source="local", username="admin", name="重复"))
        db.flush()

    upload(admin)
    monkeypatch.setattr(datasets, "mark_changed", clash)
    response = admin.post("/datasets/1/items/1/delete")
    assert response.status_code == 409
    assert "请刷新后重试" in response.text and "管理员" in response.text  # 左侧栏还在


def test_only_owner_or_admin_can_delete(admin, member):
    upload(admin)
    upload(member, name="b.csv")
    assert member.post("/datasets/1/delete").status_code == 403
    assert member.post("/datasets/2/delete").headers["location"] == "/datasets"
    assert admin.post("/datasets/1/delete").headers["location"] == "/datasets"
    assert "还没有评测集" in admin.get("/datasets").text


def test_template_can_be_uploaded_back(admin):
    content = admin.get("/datasets/template?kind=AI 问答").content
    assert load_workbook(io.BytesIO(content)).sheetnames == ["评测集", "字段说明"]
    columns, rows = tables.read("t.xlsx", content)
    assert len(columns) == 16 and rows[0]["input"].startswith("公司的年假")


# ---------- 文件格式 ----------
def test_xlsx_keeps_formula_like_text():
    rows = [{"input": "=1+1", "得分": 3, "步骤": ["a", "b"]}]
    content, _ = tables.write("xlsx", ["input", "得分", "步骤"], rows)
    cell = load_workbook(io.BytesIO(content)).active["A2"]
    assert (cell.value, cell.data_type) == ("=1+1", "s")
    assert tables.read("a.xlsx", content)[1] == [{"input": "=1+1", "得分": 3, "步骤": '["a", "b"]'}]


def test_xlsx_skips_cover_sheet_and_blank_columns():
    book = Workbook()
    book.active.append(["说明", "这是封面"])
    sheet = book.create_sheet("数据")
    for row in [["input", None, "备注", "备注"], ["问题一", None, "x", "y"], [None] * 4, ["问题二"]]:
        sheet.append(row)
    buffer = io.BytesIO()
    book.save(buffer)
    columns, rows = tables.read("a.xlsx", buffer.getvalue())
    assert columns == ["input", "备注", "备注_2"]
    assert rows == [{"input": "问题一", "备注": "x", "备注_2": "y"}, {"input": "问题二", "备注": "", "备注_2": ""}]


def test_title_row_above_header_is_skipped():
    columns, rows = tables.read("a.csv", "客服评测集 12 月,,\n编号,输入,\n1,你好,\n".encode())
    assert (columns, rows) == (["编号", "输入"], [{"编号": "1", "输入": "你好"}])


def test_csv_gbk_and_jsonl():
    assert tables.read("a.csv", "输入\n你好\n".encode("gbk")) == (["输入"], [{"输入": "你好"}])
    assert tables.read("a.jsonl", b'{"input": 1}\n\n{"b": null}\n')[0] == ["input", "b"]


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("a.xls", b"x", "另存为 .xlsx"),
        ("a.xlsx", b"not a zip", "打不开"),
        ("a.csv", b"input\n", "没有数据"),
        ("a.json", b"[1, 2]", "对象数组"),
        ("a.json", b"[{", "不是合法的 JSON"),
    ],
)
def test_bad_files(name, content, expected):
    with pytest.raises(UserError, match=re.escape(expected)):
        tables.read(name, content)


def test_editing_keeps_types():
    assert tables.from_text("3", 3) == 3
    assert tables.from_text("4", 3) == 4
    assert tables.from_text('["a"]', ["b"]) == ["a"]
    assert tables.from_text("a\r\nb", "x") == "a\nb"
    with pytest.raises(UserError, match="JSON"):
        tables.from_text("[a", ["b"])

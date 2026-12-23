"""读写表格文件，评测集的导入、导出都走这里。支持 .xlsx、.csv、.json、.jsonl。"""

import csv
import io
import json
from datetime import date, time
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .errors import UserError

MAX_ROWS = 50_000
MAX_MB = 50
EXCEL_CELL_LIMIT = 32_767


# ---------- 读 ----------
def read(filename: str, content: bytes) -> tuple[list[str], list[dict]]:
    """返回（列名列表，每行一个字典）。第一行必须是列名。"""
    suffix = Path(filename).suffix.lower()
    if len(content) > MAX_MB * 1024 * 1024:
        raise UserError(f"评测集文件不能超过 {MAX_MB} MB，请拆开导入")
    if suffix == ".xlsx":
        columns, rows = _from_grid(_xlsx_grid(content))
    elif suffix == ".csv":
        columns, rows = _from_grid(list(csv.reader(io.StringIO(decode(content), newline=""))))
    elif suffix in (".json", ".jsonl"):
        columns, rows = _from_json(decode(content), lines=suffix == ".jsonl")
    elif suffix == ".xls":
        raise UserError("不支持旧版 .xls，请在 Excel 里另存为 .xlsx 再上传")
    else:
        raise UserError("评测集只支持 .xlsx、.csv、.json、.jsonl 文件")
    if not rows:
        raise UserError("文件里没有数据：第一行写列名，从第二行开始写样本")
    if len(rows) > MAX_ROWS:
        raise UserError(f"一次最多导入 {MAX_ROWS} 行，这个文件有 {len(rows)} 行，请拆开导入")
    return columns, rows


def decode(content: bytes) -> str:
    """文本文件可能是 UTF-8，也可能是 Windows 上常见的 GBK。"""
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UserError("认不出文件编码，请另存为 UTF-8 再上传")


def _xlsx_grid(content: bytes) -> list[list]:
    try:
        workbook = load_workbook(io.BytesIO(content), read_only=True, data_only=True)
    except Exception as exc:  # openpyxl 遇到坏文件会抛各种异常
        raise UserError("这个 Excel 文件打不开，请确认没有损坏、没有设打开密码") from exc
    grids = []
    for sheet in workbook.worksheets:
        sheet.reset_dimensions()  # 有些软件导出的文件记的行列数不对，按实际内容读
        grid = [list(row) for row in sheet.iter_rows(values_only=True)]
        if any(not _blank(row) for row in grid):
            grids.append(grid)
    workbook.close()
    if not grids:
        return []
    # 有多个工作表时优先选带「输入」列的，避免读到说明页
    names = {"input", "输入", "问题"}
    return next((g for g in grids if names & {str(cell).strip().lower() for cell in g[0]}), grids[0])


def _blank(row) -> bool:
    return all(cell is None or str(cell).strip() == "" for cell in row)


def _from_grid(grid: list[list]) -> tuple[list[str], list[dict]]:
    grid = [row for row in grid if not _blank(row)]
    if not grid:
        return [], []
    # 表格最上面常有一行大标题，只有一个格子有字，跳过它再找列名
    filled = [sum(not _blank([cell]) for cell in row) for row in grid]
    header = next(index for index, count in enumerate(filled) if count >= min(2, max(filled)))
    grid = grid[header:]
    columns: list[str] = []
    for index, cell in enumerate(grid[0], start=1):
        name = str(cell).strip() if cell is not None and str(cell).strip() else f"列{index}"
        while name in columns:
            name += "_2"
        columns.append(name)
    width = max(len(row) for row in grid)
    columns += [f"列{index}" for index in range(len(columns) + 1, width + 1)]
    rows = [{name: _clean(value) for name, value in zip(columns, row, strict=False)} for row in grid[1:]]
    # 去掉没有列名、也没有内容的空列
    unnamed = {name for i, name in enumerate(columns, start=1) if name == f"列{i}"}
    empty = {name for name in unnamed if all(row.get(name) in (None, "") for row in rows)}
    columns = [name for name in columns if name not in empty]
    return columns, [{name: row.get(name, "") for name in columns} for row in rows]


def _clean(value):
    if value is None:
        return ""
    if isinstance(value, (date, time)):  # datetime 也是 date
        return str(value)
    return value


def _from_json(content: str, lines: bool) -> tuple[list[str], list[dict]]:
    try:
        if lines:
            records = [json.loads(line) for line in content.splitlines() if line.strip()]
        else:
            records = json.loads(content)
    except json.JSONDecodeError as exc:
        raise UserError(f"不是合法的 JSON：{exc.msg}（第 {exc.lineno} 行）") from exc
    if isinstance(records, dict):
        records = next(
            (records[key] for key in ("items", "data", "rows") if isinstance(records.get(key), list)), records
        )
    if not isinstance(records, list) or not all(isinstance(record, dict) for record in records):
        raise UserError('JSON 文件要写成对象数组，例如 [{"input": "...", "expected_output": "..."}]')
    columns = list(dict.fromkeys(str(key) for record in records for key in record))
    return columns, records


# ---------- 写 ----------
def write(fmt: str, columns: list[str], rows: list[dict]) -> tuple[bytes, str]:
    """返回（文件内容，文件类型）。"""
    if fmt == "xlsx":
        return write_xlsx(
            [("评测集", columns, rows)]
        ), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    if fmt == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        writer.writerows([[as_text(row.get(name)) for name in columns] for row in rows])
        return buffer.getvalue().encode("utf-8-sig"), "text/csv"  # 带 BOM，Excel 打开中文不乱码
    if fmt == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2).encode(), "application/json"
    if fmt == "jsonl":
        return "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows).encode(), "application/x-ndjson"
    raise UserError("导出格式只支持 xlsx、csv、json、jsonl")


def write_xlsx(sheets: list[tuple[str, list[str], list[dict]]]) -> bytes:
    """每个工作表写成（表名，列名，数据行）。"""
    workbook = Workbook(write_only=True)
    for title, columns, rows in sheets:
        sheet = workbook.create_sheet(title)
        sheet.freeze_panes = "A2"
        for index, name in enumerate(columns, start=1):
            longest = max((len(as_text(row.get(name))) for row in rows[:50]), default=0)
            sheet.column_dimensions[get_column_letter(index)].width = min(max(12, len(name) * 2, longest * 1.6), 50)
        header = [_cell(sheet, name) for name in columns]
        for cell in header:
            cell.font = Font(bold=True)
            cell.fill = PatternFill("solid", fgColor="E8ECF5")
        sheet.append(header)
        for row in rows:
            sheet.append([_cell(sheet, row.get(name)) for name in columns])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _cell(sheet, value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return WriteOnlyCell(sheet, value)
    content = ILLEGAL_CHARACTERS_RE.sub("", as_text(value))[:EXCEL_CELL_LIMIT]
    cell = WriteOnlyCell(sheet, content)
    cell.data_type = "s"  # 固定成文本，防止「=」开头的内容被 Excel 当公式执行
    cell.alignment = Alignment(wrap_text=True, vertical="top")
    return cell


# ---------- 样本里的值和文字互转 ----------
def as_text(value, indent: int | None = None) -> str:
    """JSON 导入的样本里可能有列表、对象，显示和编辑时转成文字。"""
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, indent=indent)


def from_text(content: str, old):
    """编辑框里的文字存回样本：没改就保留原值，原来是列表、数字这类的按 JSON 解析。"""
    content = content.replace("\r\n", "\n")
    if content == as_text(old, indent=2):
        return old
    if old is not None and not isinstance(old, str) and content.strip():
        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            if isinstance(old, (dict, list)):
                raise UserError("有一格原来是 JSON 格式，改完后格式不对，请检查括号和引号") from exc
    return content

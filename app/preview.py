"""报告在线预览。PDF、图片、网页直接显示；Word、Excel、Markdown、文本先转成网页。"""

import io
from html import escape
from pathlib import Path

import mammoth
from markdown_it import MarkdownIt
from openpyxl import load_workbook

from .errors import UserError
from .tables import as_text, decode

RAW = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
WEB = {".html": "text/html", ".htm": "text/html", ".svg": "image/svg+xml"}
TEXT = {".txt", ".log", ".csv", ".json", ".jsonl", ".yaml", ".yml", ".xml"}
CONVERTED = {".docx", ".xlsx", ".md", ".markdown"} | TEXT

MAX_TEXT = 300_000  # 文本最多显示多少字
MAX_ROWS, MAX_COLUMNS, MAX_SHEETS = 200, 50, 10

markdown = MarkdownIt("js-default")  # 这个模式会过滤 Markdown 里夹带的 HTML


def suffix(filename: str) -> str:
    return Path(filename).suffix.lower()


def available(filename: str) -> bool:
    return suffix(filename) in RAW.keys() | WEB.keys() | CONVERTED


def to_html(filename: str, path: Path) -> str:
    """把文件内容转成网页片段。"""
    kind = suffix(filename)
    try:
        if kind == ".docx":
            with path.open("rb") as file:
                return mammoth.convert_to_html(file).value
        if kind == ".xlsx":
            return _excel(path)
        content = decode(path.read_bytes())
    except UserError:
        raise
    except Exception as exc:  # 解析库遇到坏文件会抛各种异常
        raise UserError("这个文件打不开，请下载后查看") from exc
    if kind in (".md", ".markdown"):
        return markdown.render(content)
    more = "\n\n……内容太长，只显示开头，完整内容请下载" if len(content) > MAX_TEXT else ""
    return f"<pre>{escape(content[:MAX_TEXT])}{more}</pre>"


def _excel(path: Path) -> str:
    workbook = load_workbook(io.BytesIO(path.read_bytes()), read_only=True, data_only=True)
    parts = []
    for sheet in workbook.worksheets[:MAX_SHEETS]:
        sheet.reset_dimensions()
        rows = []
        for row in sheet.iter_rows(max_row=MAX_ROWS, max_col=MAX_COLUMNS, values_only=True):
            cells = [
                as_text(cell if isinstance(cell, (int, float, str)) or cell is None else str(cell)) for cell in row
            ]
            while cells and not cells[-1]:
                cells.pop()
            rows.append(cells)
        while rows and not rows[-1]:
            rows.pop()
        parts.append(f"<h2>{escape(sheet.title)}</h2>")
        if not rows:
            parts.append("<p>空表</p>")
            continue
        width = max(len(cells) for cells in rows)
        body = "".join(
            "<tr>"
            + "".join(f"<td><div>{escape(cell)}</div></td>" for cell in cells + [""] * (width - len(cells)))
            + "</tr>"
            for cells in rows
        )
        parts.append(f'<table class="sheet">{body}</table>')
        if len(rows) >= MAX_ROWS:
            parts.append(f"<p>只显示前 {MAX_ROWS} 行，完整内容请下载</p>")
    workbook.close()
    return "".join(parts)


def charset(content: bytes) -> str:
    try:
        content.decode("utf-8")
        return "utf-8"
    except UnicodeDecodeError:
        return "gb18030"

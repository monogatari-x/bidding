"""DOCX 解析（python-docx）：按文档顺序读段落与表格，切成虚拟页。

策略（D4）：
- DOCX 没有物理分页，按约 2500 字切"虚拟页"，page_no 从 1 递增；
- 表格按行拼 `单元格 | 单元格`，与正文保持文档顺序；
- 返回与 parse_pdf.PageParseReport 兼容的结构，复用页覆盖台账与 SourceBlock 落库；
- 不做 OCR（DOCX 是文本格式）；整档损坏计入 errors 并返回 total=0。
"""
from dataclasses import dataclass

from app.services.parse_pdf import BLANK_THRESHOLD_CHARS, PageParseReport

PARSER_ID = "python-docx-virtualpage"
VIRTUAL_PAGE_CHARS = 2500
PRINTED_PAGE_PREFIX = "虚拟页"


def parser_version() -> str:
    try:
        from importlib.metadata import version

        return version("python-docx")
    except Exception:  # noqa: BLE001  版本号只用于台账
        return "unknown"


def _iter_block_items(document):
    """按 body 顺序交替产出 Paragraph / Table（python-docx 官方推荐写法）。"""
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, document)
        elif isinstance(child, CT_Tbl):
            yield Table(child, document)


def _docx_lines(content: bytes) -> list[str]:
    import io

    from docx import Document
    from docx.text.paragraph import Paragraph

    document = Document(io.BytesIO(content))
    lines: list[str] = []
    for item in _iter_block_items(document):
        if isinstance(item, Paragraph):
            text = (item.text or "").strip()
            if text:
                lines.append(text)
        else:
            for row in item.rows:
                cells = [" ".join((cell.text or "").split()) for cell in row.cells]
                line = " | ".join(cells).strip()
                if line.replace("|", "").strip():
                    lines.append(line)
    return lines


def parse_docx_text(content: bytes) -> PageParseReport:
    report = PageParseReport()
    try:
        lines = _docx_lines(content)
    except Exception as e:  # noqa: BLE001  整档损坏/非 DOCX
        report.errors.append({"page_no": 0, "code": "DOCX_OPEN_FAILED", "message": str(e)[:200]})
        return report

    pages: list[str] = []
    cur: list[str] = []
    size = 0
    for line in lines:
        add = len(line) + 1
        if cur and size + add > VIRTUAL_PAGE_CHARS:
            pages.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += add
    if cur:
        pages.append("\n".join(cur))

    report.total_pages = len(pages)
    for idx, text in enumerate(pages, start=1):
        report.pages_text[idx] = text
        if len(text.strip()) < BLANK_THRESHOLD_CHARS:
            report.blank_pages += 1
            report.review_page_nos.append(idx)
        else:
            report.parsed_pages += 1
    return report

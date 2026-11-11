"""DOCX 解析（python-docx）：按文档顺序读段落与表格，切成虚拟页。

策略（D4）：
- DOCX 没有物理分页，按约 2500 字切"虚拟页"，page_no 从 1 递增；
- 表格按行拼 `单元格 | 单元格`，与正文保持文档顺序；
- 返回与 parse_pdf.PageParseReport 兼容的结构，复用页覆盖台账与 SourceBlock 落库；
- 不做 OCR（DOCX 是文本格式）；整档损坏计入 errors 并返回 total=0。

2026-11-11 修复：不少"DOCX"实际是老版 .doc（OLE2）、RTF 或 HTML 改名/错标 MIME，
python-docx 只会抛英文 `File is not a zip file`。这里按文件魔数先判真实格式，
给出可操作的中文错误，避免把裸异常暴露到页面。
"""
import io
import zipfile
from dataclasses import dataclass

from app.services.parse_pdf import BLANK_THRESHOLD_CHARS, PageParseReport

PARSER_ID = "python-docx-virtualpage"
VIRTUAL_PAGE_CHARS = 2500
PRINTED_PAGE_PREFIX = "虚拟页"

# DOCX 本质是 ZIP；老版 Word 是 OLE2 复合文档；RTF/HTML 是文本。
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # D0 CF 11 E0 A1 B1 1A E1
_RTF_MAGIC = b"{\\rtf"
_DOCX_MAIN_PART = "word/document.xml"
_TEXT_HEAD_PREFIXES = (b"<!doctype html", b"<html", b"<head", b"<body", b"<meta", b"<?xml")


def _zip_kind(content: bytes) -> str:
    """带 ZIP 魔数的内容再细分：docx / zip（能打开但不是 DOCX）/ damaged_zip（结构损坏）。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = set(zf.namelist())
            if _DOCX_MAIN_PART in names:
                return "docx"
            if "[Content_Types].xml" in names:
                try:
                    content_types = zf.read("[Content_Types].xml").decode("utf-8", "ignore")
                except (KeyError, zipfile.BadZipFile):
                    return "damaged_zip"
                # 常规 DOCX 主部件固定在 word/document.xml；OPC 规范允许非标准路径，
                # 因此按主文档内容类型兜底识别。
                if "wordprocessingml.document.main+xml" in content_types:
                    return "docx"
            return "zip"
    except (zipfile.BadZipFile, OSError, ValueError):
        return "damaged_zip"


def sniff_format(content: bytes) -> str:
    """按字节头粗判真实格式：docx/pdf/zip/damaged_zip/ole2/rtf/html/empty/unknown。"""
    if not content:
        return "empty"
    head = content[:8192]
    if head.startswith(b"%PDF"):
        return "pdf"
    if head.startswith(_ZIP_MAGICS):
        return _zip_kind(content)
    if head.startswith(_OLE2_MAGIC):
        return "ole2"
    text_head = head.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if text_head.startswith(_RTF_MAGIC):
        return "rtf"
    if any(text_head.startswith(prefix) for prefix in _TEXT_HEAD_PREFIXES):
        return "html"
    return "unknown"


def docx_format_problem(content: bytes) -> str | None:
    """内容不是有效 DOCX 时返回面向用户的中文说明；合法 DOCX 返回 None。"""
    kind = sniff_format(content)
    if kind == "docx":
        return None
    if kind == "ole2":
        return (
            "该文件实际是老版 Word（.doc）格式，不是 .docx（常见于 WPS 另存或直接改了扩展名）。"
            "请在 Word/WPS 中打开后选择「另存为 → Word 文档 (*.docx)」，再重新上传。"
        )
    if kind == "rtf":
        return (
            "该文件实际是 RTF 富文本格式，不是 .docx。"
            "请在 Word/WPS 中打开后选择「另存为 → Word 文档 (*.docx)」，再重新上传。"
        )
    if kind == "html":
        return (
            "该文件实际是网页（HTML/XML）文本，不是 .docx，"
            "可能是从网页导出或改扩展名得到的。请在 Word/WPS 中打开后另存为 .docx，再重新上传。"
        )
    if kind == "damaged_zip":
        return (
            "文件打开失败：ZIP 结构不完整或已损坏，可能上传中断或文件本身损坏。"
            "请重新上传；若仍失败，请在 Word/WPS 中打开后另存为 .docx 再上传。"
        )
    if kind == "zip":
        return (
            "该文件是一个 ZIP 压缩包，但不是 Word .docx 文档（缺少 word/document.xml）。"
            "请确认上传的是 Word 文档，而不是压缩包或 Excel 文件。"
        )
    if kind == "pdf":
        return "该文件实际是 PDF，不是 .docx。PDF 可直接上传解析，请按文件真实格式重新上传。"
    if kind == "empty":
        return "文件为空，无法解析。请重新上传有效的 .docx 文件。"
    return (
        "无法识别该文件格式：文件内容不是有效的 .docx（DOCX 本质是 ZIP 压缩包）。"
        "可能文件已损坏或扩展名与实际格式不符，请在 Word/WPS 中重新另存为 .docx 后上传。"
    )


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
    problem = docx_format_problem(content)
    if problem:
        report.errors.append({"page_no": 0, "code": "DOCX_FORMAT_MISMATCH", "message": problem})
        return report
    try:
        lines = _docx_lines(content)
    except Exception as e:  # noqa: BLE001  整档损坏/非 DOCX
        report.errors.append({
            "page_no": 0,
            "code": "DOCX_OPEN_FAILED",
            "message": "文件无法作为 .docx 打开：可能已损坏或格式不符，请在 Word/WPS 中重新另存为 .docx 后上传。",
            "detail": str(e)[:200],
        })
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

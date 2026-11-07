"""PDF 文字层解析（D2 主链路候选之一：pypdf）。

策略（对应任务书 D2）：
- 逐页提取文字层；异常页计入 failed_pages ��记录错误；
- 文字少于阈值判为 blank（疑似扫描/图像页），同时进入 review_page_nos 提示需 OCR/人工核对；
- 台账恒等式：total_pages = parsed_pages + failed_pages + blank_pages；
- 不做 OCR（OCR 与解析器对照在真实难页到位后按 D2 计划执行）。
"""
from dataclasses import dataclass, field

import pypdf

BLANK_THRESHOLD_CHARS = 10
PARSER_ID = "pypdf-textlayer"


@dataclass
class PageParseReport:
    total_pages: int = 0
    parsed_pages: int = 0
    failed_pages: int = 0
    blank_pages: int = 0
    review_page_nos: list[int] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    pages_text: dict[int, str] = field(default_factory=dict)  # 页号 -> 文字层文本


def parse_pdf_text_layer(content: bytes) -> PageParseReport:
    report = PageParseReport()
    try:
        reader = pypdf.PdfReader(io_bytes(content))
    except Exception as e:  # noqa: BLE001  整档损坏
        report.errors.append({"page_no": 0, "code": "PDF_OPEN_FAILED", "message": str(e)[:200]})
        return report
    report.total_pages = len(reader.pages)
    for idx, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as e:  # noqa: BLE001  单页失败不终止全档
            report.failed_pages += 1
            report.errors.append({"page_no": idx, "code": "PAGE_EXTRACT_FAILED", "message": str(e)[:200]})
            continue
        report.pages_text[idx] = text
        if len(text.strip()) < BLANK_THRESHOLD_CHARS:
            report.blank_pages += 1
            report.review_page_nos.append(idx)  # 疑似扫描页：待 OCR 或人工核对
        else:
            report.parsed_pages += 1
    return report


def io_bytes(content: bytes):
    import io

    return io.BytesIO(content)

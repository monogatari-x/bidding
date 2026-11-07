"""招标文件章节识别与要求分节（D7）。

目标：按招标文件真实结构（第X章 / 第X节 / X.Y 条款）把要求分组，让用户按“节”
核对与批量确认；不改变任何条目状态，所有条目原样返回、可展开、可逐条确认。

识别原则（宁可归入“未分节”，不硬猜）：
- 章节标题必须独占一行、标题部分 ≤ 30 字、不含句号/分号/冒号、不是目录行（含 3 个以上点）；
- 章：`第[一二三四五六七八九十百0-9]+章 标题`；
- 节：`第[0-9一二三四五六七八九十百]+节 标题`；
- 条款：`X.Y 标题`（两级数字；三级 `X.Y.Z` 视为条款正文，不另开节）；
- 章内出现“第X节”时以“节”为分组单位（如第四章合同条款）；
  否则以 X.Y 条款为分组单位；两者都没有则整章为一节。
- 章前内容、无来源页的要求 → “未分节”兜底组。

页面映射按文档版本各自计算（同项目可能有多份同内容文件），分节键用
“章标题 + 节标题”，使重复上传的同一份文件归入同一节。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Document, DocumentVersion, SourceBlock

_CN_NUM = {
    "一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6,
    "七": 7, "八": 8, "九": 9, "十": 10,
}

_CHAPTER_RE = re.compile(r"^第\s*([一二三四五六七八九十百0-9]+)\s*章[\s　]+(.{1,30})$")
_SECTION_RE = re.compile(r"^第\s*([0-9一二三四五六七八九十百]+)\s*节[\s　]+(.{1,30})$")
_CLAUSE_RE = re.compile(r"^(\d+\.\d+)[\s　]+(.{1,30})$")
_TOC_RE = re.compile(r"\.{3,}|…{2,}")
_BAD_TITLE_CHARS = "。；：☑□"
# 句式正文（不是条款名）：常见开头，避免把“1.1 本招标项目…已由…”当成标题
_CONTENT_PREFIXES = ("本招标项目", "本次招标", "本工程", "本标段")
_BAD_TAIL = "。；，、：:;,."
_UNMAPPED_KEY = "unmapped"


@dataclass
class SectionRef:
    key: str
    chapter: str
    section_title: str
    order: int
    first_page: int


@dataclass
class PageSection:
    chapter: str
    section_title: str
    key: str
    order: int
    first_page: int


def _clean(line: str) -> str:
    return re.sub(r"\s+", " ", (line or "").strip())


def _title_ok(title: str) -> bool:
    title = title.strip()
    if not title or len(title) > 30:
        return False
    if any(ch in title for ch in _BAD_TITLE_CHARS):
        return False
    if title[-1] in _BAD_TAIL:
        return False
    return True


def classify_heading(line: str) -> tuple[str, str] | None:
    """识别一行是否为章/节/条款标题；返回 (kind, title) 或 None。

    kind: chapter / section / clause。标题保留原文编号（如“1.4 投标人资格要求”）。
    """
    text = _clean(line)
    if not text or _TOC_RE.search(text):
        return None

    m = _CHAPTER_RE.match(text)
    if m and _title_ok(m.group(2)):
        return "chapter", f"第{m.group(1)}章 {m.group(2).strip()}"

    m = _SECTION_RE.match(text)
    if m and _title_ok(m.group(2)):
        return "section", f"第{m.group(1)}节 {m.group(2).strip()}"

    m = _CLAUSE_RE.match(text)
    if m:
        # 前附表常见“条款名 + 值”同行（如“2.1 构成招标文件的其他资料 补遗…”），
        # 只取条款名，避免把一整行表格值当成节标题；分组仍按页码，不受影响。
        name = m.group(2).strip().split(" ")[0]
        if name.startswith(_CONTENT_PREFIXES):
            return None
        if _title_ok(name):
            return "clause", f"{m.group(1)} {name}"

    return None


def _chapter_number(title: str) -> int:
    m = re.match(r"第([一二三四五六七八九十百0-9]+)章", title)
    if not m:
        return 9999
    raw = m.group(1)
    if raw.isdigit():
        return int(raw)
    if raw in _CN_NUM:
        return _CN_NUM[raw]
    if raw.startswith("十"):
        return 10 + _CN_NUM.get(raw[1:], 0)
    if "十" in raw:
        tens, _, ones = raw.partition("十")
        return _CN_NUM.get(tens, 1) * 10 + _CN_NUM.get(ones, 0)
    return 9999


def scan_pages(pages: dict[int, str]) -> dict[int, PageSection]:
    """从 page_no → 文本 计算每页所属章节。

    两遍：
    1. 找出所有章/节/条款标题及其页码；
    2. 确定每个章区间内是否出现“第X节”：有则按节分组，否则按 X.Y 条款分组，
       两者都没有则整章为一节；章前内容归“未分节”。
    """
    headings: list[tuple[int, str, str]] = []  # (page, kind, title)
    for page_no in sorted(pages):
        for line in (pages[page_no] or "").splitlines():
            found = classify_heading(line)
            if found:
                headings.append((page_no, found[0], found[1]))

    # 章区间：headings 中相邻 chapter 之间（按页码顺序）
    chapter_marks = [(p, t) for p, kind, t in headings if kind == "chapter"]
    result: dict[int, PageSection] = {}

    def chapter_bounds(idx: int) -> tuple[int, int | None, str | None]:
        if idx >= len(chapter_marks):
            return 0, None, None
        start, title = chapter_marks[idx]
        end = chapter_marks[idx + 1][0] if idx + 1 < len(chapter_marks) else None
        return start, end, title

    # 章前内容
    first_start = chapter_marks[0][0] if chapter_marks else None
    if first_start is not None:
        for page_no in sorted(pages):
            if page_no >= first_start:
                break
            # 章前内容（使用说明/目录）归入兜底组，排序放最后
            result[page_no] = PageSection("未分章", "未分节", _UNMAPPED_KEY, 999999, page_no)

    for idx, (start, chapter_title) in enumerate(chapter_marks):
        end = chapter_marks[idx + 1][0] if idx + 1 < len(chapter_marks) else None
        in_range = [
            (p, kind, t) for p, kind, t in headings
            if p >= start and (end is None or p < end) and kind != "chapter"
        ]
        sections = [(p, t) for p, kind, t in in_range if kind == "section"]
        clauses = [(p, t) for p, kind, t in in_range if kind == "clause"]
        if sections:
            boundaries = sections
            mode = "section"
        elif clauses:
            boundaries = clauses
            mode = "clause"
        else:
            boundaries = []
            mode = "chapter"

        order = _chapter_number(chapter_title) * 1000 + idx
        pages_of_chapter = [p for p in sorted(pages) if p >= start and (end is None or p < end)]
        if not pages_of_chapter:
            continue
        if mode == "chapter":
            for page_no in pages_of_chapter:
                result[page_no] = PageSection(
                    chapter_title, "", f"{chapter_title}||", order, start
                )
            continue

        # 每个边界生效到下一个边界（跨章则到章末）
        for bound_idx, (bps, btitle) in enumerate(boundaries):
            next_bp = boundaries[bound_idx + 1][0] if bound_idx + 1 < len(boundaries) else None
            for page_no in pages_of_chapter:
                if page_no < bps:
                    # 章首到第一个节之前：归到本章第一节之前（章级）
                    result.setdefault(
                        page_no,
                        PageSection(chapter_title, "", f"{chapter_title}||", order, start),
                    )
                    continue
                if next_bp is not None and page_no >= next_bp:
                    continue
                if end is not None and page_no >= end:
                    continue
                result[page_no] = PageSection(
                    chapter_title, btitle, f"{chapter_title}||{btitle}", order, bps
                )
    return result


def _page_texts(db: Session, version_id: UUID) -> dict[int, str]:
    blocks = (
        db.query(SourceBlock)
        .filter(SourceBlock.document_version_id == version_id)
        .order_by(SourceBlock.page_no)
        .all()
    )
    pages: dict[int, str] = {}
    for block in blocks:
        # 同页 OCR 结果优先（与 P02 分页查看一致）
        if block.page_no not in pages or block.block_type == "ocr_page":
            pages[block.page_no] = block.text or ""
    return pages


def load_block_sections(db: Session, project_id: UUID) -> tuple[dict[str, SectionRef], dict[str, SectionRef]]:
    """返回 (block_id → 章节, 章节键 → SectionRef)，覆盖项目内全部文档版本。"""
    documents = db.query(Document).filter(Document.project_id == project_id).all()
    block_section: dict[str, SectionRef] = {}
    sections: dict[str, SectionRef] = {}
    for doc in documents:
        versions = db.query(DocumentVersion).filter(DocumentVersion.document_id == doc.id).all()
        for version in versions:
            pages = _page_texts(db, version.id)
            page_map = scan_pages(pages)
            blocks = (
                db.query(SourceBlock)
                .filter(SourceBlock.document_version_id == version.id)
                .all()
            )
            for block in blocks:
                page = page_map.get(block.page_no)
                if page is None:
                    ref = SectionRef(_UNMAPPED_KEY, "未分章", "未分节", 999999, block.page_no)
                else:
                    ref = SectionRef(
                        page.key, page.chapter, page.section_title, page.order, page.first_page
                    )
                block_section[str(block.id)] = ref
                sections.setdefault(ref.key, ref)
    return block_section, sections


def is_critical(item: dict) -> bool:
    """关键项：否决项 / 评分项 / 强制性资格条件。"""
    return bool(
        item.get("is_disqualifying")
        or item.get("category") == "scoring"
        or (item.get("category") == "eligibility" and item.get("mandatory"))
    )


def build_sections_view(items: list[dict], block_section: dict[str, SectionRef]) -> dict:
    """把要求按第一节（source_ids 第一个可解析块）所属章节分组。

    不丢条目：所有 items 都会进入某个节（无法映射的进“未分节”）。
    """
    groups: dict[str, dict] = {}
    for item in items:
        ref = None
        for source_id in item.get("source_ids") or []:
            ref = block_section.get(str(source_id))
            if ref is not None:
                break
        if ref is None:
            ref = SectionRef(_UNMAPPED_KEY, "未分章", "未分节", 999999, 10**6)
        group = groups.get(ref.key)
        if group is None:
            group = {
                "section_key": ref.key,
                "chapter": ref.chapter,
                "section_title": ref.section_title,
                "item_count": 0,
                "critical_count": 0,
                "_order": (ref.order, ref.first_page),
                "_first_page": min(item.get("source_pages") or [10**6]),
                "items": [],
            }
            groups[ref.key] = group
        group["items"].append(item)
        group["item_count"] += 1
        if is_critical(item):
            group["critical_count"] += 1
        pages = item.get("source_pages") or []
        if pages:
            group["_first_page"] = min(group["_first_page"], min(pages))

    ordered = sorted(groups.values(), key=lambda g: (g["_order"], g["_first_page"]))
    for group in ordered:
        group.pop("_order", None)
        group.pop("_first_page", None)
        group["items"].sort(key=lambda it: (it.get("source_pages") or [10**6])[0])

    critical_total = sum(1 for item in items if is_critical(item))
    unmapped = sum(g["item_count"] for g in ordered if g["section_key"] == _UNMAPPED_KEY)
    return {
        "summary": {
            "raw": len(items),
            "sections": len(ordered),
            "critical": critical_total,
            "unmapped": unmapped,
        },
        "sections": ordered,
    }

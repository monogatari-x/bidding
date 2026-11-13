"""D11：从招标文件提取“评标办法评分项 + 投标文件格式章节”结构。

目标（S1 已核实）：
- 评标办法 2.2.4（2）“勘察设计方案（30 分）”下 5 个评分项，按原文顺序；
- 投标文件格式中“五、……十、……”6 个强制章节；
- 每项带来源页（物理页与页脚印刷页码）。

实现原则：
- 只读：不修改任何文档/页块/要求/事实；
- 规则/关键词为主，不调用模型；提取不到时返回空数组，由目录生成回退；
- PDF 文字层表格会被拆成“列内换行 + 跨页”，这里用“去空白字符流 + 字符→页码映射”
  做定位，既能跨页合并“勘察设计组织机构设/置及岗位职责”，也不会引入正文内容。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.llm import AnthropicCompatClient, LLMError, quality_client
from app.models import Document, DocumentVersion, SourceBlock

logger = logging.getLogger(__name__)

# D15：中文数字编号支持 一～二十（不再限定 五～十）
_CN_DIGITS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_CN_NUMERALS = {1: "一", 2: "二", 3: "三", 4: "四", 5: "五", 6: "六", 7: "七", 8: "八", 9: "九"}
_CN_NUMERALS[10] = "十"
for _n in range(11, 21):
    _CN_NUMERALS[_n] = ("二十" if _n == 20 else f"十{_CN_NUMERALS[_n % 10]}")
CN_NUMERALS = _CN_NUMERALS
CN_NUMERAL_MAX = 20

# 投标文件格式章节：任选连续 6 项匹配（与 D11 的“五～十”语义一致，只是不再限定起点）
FORMAT_RUN_LENGTH = 6
# 格式章节标题是短标题；招标文件使用说明/法律条款的长句不是章节名
MAX_FORMAT_TITLE_LEN = 30

# 评标办法 2.2.4（2）评分项：关键词 → 原文标题。
# 标题来自 S1 原文（跨页被拆开的单元格已按原意合并）；顺序由命中位置决定，不按本表顺序。
SCORING_ITEM_RULES = [
    (
        "org",
        "勘察设计组织机构设置及岗位职责",
        ("组织机构设置", "组织机构", "岗位职责"),
    ),
    (
        "scheme",
        "勘察设计方案",
        ("勘察设计方案", "设计方案"),
    ),
    (
        "quality",
        "质量保证措施",
        ("质量保证措施", "质量保证体系"),
    ),
    (
        "schedule",
        "进度保证措施",
        ("进度保证措施", "进度计划"),
    ),
    (
        "difficulty",
        "勘察设计工作重点、难点分析",
        ("重点、难点分析", "重点难点分析", "重点、难点"),
    ),
]

_SCORING_MARKER = re.compile(r"2\.2\.4[（(]2[）)]")
_SCORING_END_MARKER = re.compile(r"2\.2\.4[（(]3[）)]")
_PRINTED_PAGE_RE = re.compile(r"^\s*[—\-–]\s*(\d+)\s*[—\-–]")
_ANY_DIGIT_RE = re.compile(r"\d")
_CN_HEADING_RE = re.compile(r"([一二三四五六七八九十]{1,3})、")
_SCHEME_TRIGGER_RE = re.compile(
    r"(?:勘察设计|设计|技术)?方案[^。；;]{0,12}(?:应|需)包括"
    r"(?:[（(]但不限于[）)])?(?:下列|以下)内容"
)
# 方案内容清单：阿拉伯数字或中文数字编号 + 顿号
_CONTENT_ARABIC_RE = re.compile(r"(?<!\d)(\d{1,2})、")
_CONTENT_CN_RE = re.compile(r"([一二三四五六七八九十]{1,3})、")
_SCORING_LOOKBACK = 2600
_MAX_TITLE_LEN = 80
_MAX_SCHEME_ITEMS = 30


def parse_cn_numeral(token: str) -> int | None:
    """把 一～二十 解析成整数；不合法返回 None。"""
    token = (token or "").strip()
    if not token or len(token) > 3:
        return None
    if "十" in token:
        head, _, tail = token.partition("十")
        tens = 1 if not head else _CN_DIGITS.get(head)
        ones = 0 if not tail else _CN_DIGITS.get(tail)
        if tens is None or ones is None:
            return None
        value = tens * 10 + ones
    else:
        if len(token) != 1:
            return None
        value = _CN_DIGITS.get(token)
    if value is None or not (1 <= value <= CN_NUMERAL_MAX):
        return None
    return value


def cn_numeral(value: int) -> str:
    return _CN_NUMERALS.get(value, str(value))


def _numeral_marker(value: int, *, chinese: bool) -> str:
    return f"{cn_numeral(value)}、" if chinese else f"{value}、"


def _norm_title_key(title: str) -> str:
    """标题归一化：去空白/标点，用于合并去重。"""
    return re.sub(r"[\s（）()、，,。；;：:·\-—_/]+", "", title or "").lower()


@dataclass
class _Page:
    page_no: int
    text: str
    printed_page: str | None


def _load_pages(db: Session, document_version_id: UUID) -> list[_Page]:
    """读取某版本页文本；同页有 OCR 结果时优先 OCR（与 P02 查看器一致）。"""
    rows = (
        db.query(SourceBlock)
        .filter(SourceBlock.document_version_id == document_version_id)
        .order_by(SourceBlock.page_no)
        .all()
    )
    by_page: dict[int, SourceBlock] = {}
    for block in rows:
        current = by_page.get(block.page_no)
        if current is None or block.block_type == "ocr_page":
            by_page[block.page_no] = block
    pages: list[_Page] = []
    for page_no in sorted(by_page):
        block = by_page[page_no]
        text = block.text or ""
        printed = block.printed_page
        if not printed:
            first_line = text.splitlines()[0] if text.splitlines() else ""
            match = _PRINTED_PAGE_RE.match(first_line)
            if match:
                printed = match.group(1)
        pages.append(_Page(page_no=page_no, text=text, printed_page=printed))
    return pages


def _compact(pages: list[_Page]) -> tuple[str, list[int], list[str | None]]:
    """去空白字符流 + 每个字符所属物理页/印刷页，便于跨行跨页匹配。"""
    chars: list[str] = []
    page_of: list[int] = []
    printed_of: list[str | None] = []
    for page in pages:
        for ch in page.text:
            if ch.isspace():
                continue
            chars.append(ch)
            page_of.append(page.page_no)
            printed_of.append(page.printed_page)
    return "".join(chars), page_of, printed_of


def _find_all(text: str, pattern: re.Pattern) -> list[int]:
    positions: list[int] = []
    start = 0
    while True:
        match = pattern.search(text, start)
        if match is None:
            break
        positions.append(match.start())
        start = match.start() + 1
    return positions


def _page_label(page_no: int, printed: str | None) -> str:
    return f"p{printed}" if printed else f"p{page_no}"


def _quote_window(text: str, start: int, end: int, *, radius: int = 60) -> str:
    left = max(0, start - radius)
    right = min(len(text), end + radius)
    return text[left:right]


def _scoring_block(compact: str) -> tuple[int, int, str] | None:
    """定位真正的 2.2.4（2）评分表，而不是正文里“按 2.2.4（2）目计算得分”的引用。"""
    starts = _find_all(compact, _SCORING_MARKER)
    if not starts:
        return None
    best: tuple[int, int, int] | None = None  # (score, start, end)
    for start in starts:
        end_match = _SCORING_END_MARKER.search(compact, start + 5)
        end = end_match.start() if end_match else min(len(compact), start + 6000)
        end = min(end, start + 6000)
        block = compact[start:end]
        score = 0
        for keyword in ("组织机构", "勘察设计方案", "质量保证措施", "进度保证措施", "重点", "难点"):
            if keyword in block:
                score += 1
        if "评分标准" in block:
            score += 1
        if "目规定的评审因素" in block:
            score -= 3
        if len(block) < 120:
            score -= 2
        if best is None or score > best[0]:
            best = (score, start, end)
    if best is None or best[0] <= 0:
        return None
    _, start, end = best
    return start, end, compact[start:end]


def _is_scoring_header_match(block: str, position: int, pattern: str) -> bool:
    """跳过“2.2.4（2） 勘察设计方案（30.00 分）”这类表头命中。

    S1 原文表头被跨页拆成“勘察设计方/案（30.00分）”，不会命中；但其他招标文件
    可能是连续文字，若不过滤会把表头误当成“勘察设计方案”评分项。S2 的表头被 PDF
    文字层拆成“勘察设计方案(30分”而没有右括号，这里也一并过滤。
    """
    tail = block[position + len(pattern) : position + len(pattern) + 24]
    return bool(re.match(r"[（(]\s*\d+(?:\.\d+)?\s*分", tail))


def _extract_procurement_scoring_sections(compact, page_of, printed_of):
    """Government-procurement tables may have no 2.2.4 anchor.

    Split independently scored '供应商提供的…方案' items, retaining the other
    literal personnel/capability table rows rather than their umbrella row.
    """
    ranges = []
    for header in re.finditer(r'第[一二三四五六七八九十百0-9]+章(?:评审标准|评标办法|评分标准)', compact):
        end = re.search(r'第[一二三四五六七八九十百0-9]+章', compact[header.end():])
        stop = header.end() + end.start() if end else len(compact)
        ranges.append((header.end(), stop))
    best = []
    for start, stop in ranges:
        text = compact[start:stop]
        hits = []
        nested = list(re.finditer(r'\d+[、.．](?:供应商|投标人)提供的([^。；;|]{2,45})[。；;]', text))
        for index, match in enumerate(nested):
            end = nested[index + 1].start() if index + 1 < len(nested) else len(text)
            if re.search(r'得\d+(?:\.\d+)?分', text[match.end():min(end, match.end() + 900)]):
                hits.append((start + match.start(), match.group(1), text[match.start():match.end()]))
        for match in re.finditer(r'\d+\|([^|]{2,80})\|\d+(?:\.\d+)?分\|', text):
            title = re.sub(r'\d+(?:\.\d+)?%$', '', match.group(1))
            # A scheme table umbrella is already represented by its scored children.
            if '方案' in title and nested:
                continue
            if re.search(r'人员|团队|履约|能力|技术|勘察|设计|质量|进度|重点|难点', title):
                hits.append((start + match.start(), title, match.group(0)))
        if len(hits) > len(best):
            best = hits
    sections, seen = [], set()
    for position, title, quote in sorted(best):
        if title in seen:
            continue
        seen.add(title)
        number = len(sections) + 1
        page, printed = page_of[position], printed_of[position]
        sections.append({'key': f'scoring:{number}', 'kind': 'scoring', 'order': number, 'title': title,
                         'source_page': page, 'printed_page': printed, 'source_page_label': _page_label(page, printed), 'quote': quote[:240]})
    return sections


def _extract_scoring_sections(
    compact: str, page_of: list[int], printed_of: list[str | None]
) -> list[dict]:
    """提取 2.2.4(2) 评分表里的评分项。

    PDF 文字层里表格单元格的顺序不可靠：S1 的“2.2.4（2）”表头在 5 个评分项之前，
    S2 的表头却排在评分项之后（合并单元格被排在表格末尾）。因此不能只取表头之后
    的文本，而是以表头为锚点，向前后各取一段，再为每个评分项选“离锚点最近”的
    命中；这样两种版式都能拿到全部 5 项，也不会把前文的引用误当评分项。
    """
    block_info = _scoring_block(compact)
    if block_info is None:
        return _extract_procurement_scoring_sections(compact, page_of, printed_of)
    anchor_start, anchor_end, _ = block_info
    search_start = max(0, anchor_start - _SCORING_LOOKBACK)
    search_end = min(len(compact), anchor_end)

    hits: list[tuple[int, str, str]] = []
    for key, title, patterns in SCORING_ITEM_RULES:
        best: tuple[int, int, str] | None = None  # (distance, position, pattern)
        for pattern in patterns:
            for match in re.finditer(pattern, compact[search_start:search_end]):
                position = search_start + match.start()
                if _is_scoring_header_match(compact, position, pattern):
                    continue
                # 跳过“2.2.4（2）目规定的评审因素……”这类正文引用
                tail = compact[position + len(pattern) : position + len(pattern) + 8]
                if tail.startswith("部分") or "目规定的评审因素" in compact[
                    max(0, position - 30) : position + 10
                ]:
                    continue
                distance = abs(position - anchor_start)
                if best is None or distance < best[0]:
                    best = (distance, position, pattern)
        if best is not None:
            hits.append((best[1], key, title))
    hits.sort(key=lambda item: item[0])

    sections: list[dict] = []
    seen: set[str] = set()
    for order, (absolute, key, title) in enumerate(hits, start=1):
        if key in seen:
            continue
        seen.add(key)
        page_no = page_of[absolute]
        printed = printed_of[absolute]
        sections.append(
            {
                "key": f"scoring:{order}",
                "kind": "scoring",
                "order": order,
                "title": title,
                "rule_key": key,
                "source_page": page_no,
                "printed_page": printed,
                "source_page_label": _page_label(page_no, printed),
                "quote": _quote_window(compact, absolute, absolute + len(title))[:240],
            }
        )
    return sections


def _format_title(compact: str, start: int, end: int) -> str:
    raw = compact[start:end]
    raw = re.split(r"[；;。]", raw)[0]
    raw = re.sub(r"^[、，,:：\s]+", "", raw)
    return raw.strip()[:40]


def _heading_candidates(compact: str) -> list[tuple[int, int, str]]:
    """所有“一、”～“二十、”标题候选：(位置, 数值, 标记)。"""
    out: list[tuple[int, int, str]] = []
    for match in _CN_HEADING_RE.finditer(compact):
        value = parse_cn_numeral(match.group(1))
        if value is None:
            continue
        out.append((match.start(), value, match.group(0)))
    return out


def _is_toc_page(text: str) -> bool:
    head = re.sub(r"\s+", "", (text or "")[:80])
    return "目录" in head or "目次" in head


def _extract_multipart_response_formats(page_texts, page_of, printed_of):
    """Read actual form headings in qualification/other-response parts, including restarted numbering."""
    from app.services import document_policy
    raw = '\n'.join(page_texts[k] for k in sorted(page_texts))
    if not ('资格性响应文件' in raw and re.search(r'其他响应(?:性)?文件', raw)):
        return []
    best = []
    for heading in re.finditer(r'第[一二三四五六七八九十百0-9]+章\s*(?:投标|响应|响)文件格式', raw):
        next_chapter = re.search(r'^\s*(?:第[一二三四五六七八九十百0-9]+章|合同\s*$)', raw[heading.end():], re.M)
        stop = heading.end() + next_chapter.start() if next_chapter else len(raw)
        rows = []
        body = raw[heading.end():stop]
        candidates = [(m.start(), m.group(1), m.group(2), m.group(0).strip())
                      for m in re.finditer(r'([一二三四五六七八九十]{1,3})、([^\n]{2,100})', body)]
        # Some DOCX templates omit the identity form's numeral entirely.
        candidates += [(m.start(), '', m.group(0).strip(), m.group(0).strip())
                       for m in re.finditer(r'^\s*(?:法定代表人|单位负责人)(?:/单位负责人)?身份证明书\s*$', body, re.M)]
        for position, numeral, raw_title, quote in sorted(candidates):
            title = raw_title.strip().rstrip('。；;')
            if document_policy.kind(title) != 'form' and not re.fullmatch(r'项目服务方案[（(]格式自拟[）)]', title):
                continue
            compact_position = len(re.sub(r'\s+', '', raw[:heading.end() + position]))
            page, printed = page_of[compact_position], printed_of[compact_position]
            number = len(rows) + 1
            rows.append({'key': f'format:{number}', 'kind': 'format', 'order': number, 'number': number,
                         'numeral': numeral or '未编号', 'title': title, 'quote': quote,
                         'source_page': page, 'printed_page': printed, 'source_page_label': _page_label(page, printed)})
        if len(rows) > len(best):
            best = rows
    return best


def _extract_format_sections(
    compact: str,
    page_of: list[int],
    printed_of: list[str | None],
    page_texts: dict[int, str] | None = None,
) -> list[dict]:
    """找连续 6 项中文数字编号章节名（支持 一～二十，不再限定 五～十）。

    招标文件里会有多组中文编号列表（目录、正文条款、方案内容清单），因此沿用 D11
    的“连续 6 项 + 标题关键词评分”策略：从任意合法起点（一～十五）向后找连续 6 项，
    再选标题最像“勘察设计/方案/保证/安全/建议/重点难点”的那一组。S1 会选出
    “五、…十、”，S2 的“七、勘察设计方案 / 八、其他资料”不足 6 项，返回空。

    目录页（页首含“目录/目次”）上的中文编号是目录条目，不是投标文件格式章节，
    一律不参与，避免 S2 p106 的“一、投标函…七、勘察设计方案”被误识别。
    """
    page_texts = page_texts or {}
    candidates = _heading_candidates(compact)
    runs: list[list[dict]] = []
    max_start = CN_NUMERAL_MAX - FORMAT_RUN_LENGTH + 1
    for index, (position, value, _marker) in enumerate(candidates):
        if value > max_start:
            continue
        if _is_toc_page(page_texts.get(page_of[position], "")):
            continue
        positions: list[tuple[int, int, str]] = [(position, value, _marker)]
        cursor = position
        ok = True
        for step in range(1, FORMAT_RUN_LENGTH):
            expected = value + step
            found: tuple[int, int, str] | None = None
            for nxt in candidates[index + 1 :]:
                if nxt[0] - cursor > 800:
                    break
                if _is_toc_page(page_texts.get(page_of[nxt[0]], "")):
                    continue
                if nxt[1] == expected:
                    found = nxt
                    break
            if found is None:
                ok = False
                break
            positions.append(found)
            cursor = found[0]
        if not ok:
            continue

        items: list[dict] = []
        for offset, (pos, number, marker) in enumerate(positions):
            next_position = (
                positions[offset + 1][0]
                if offset + 1 < len(positions)
                else min(len(compact), pos + 80)
            )
            title = _format_title(compact, pos + len(marker), next_position)
            if not (2 <= len(title) <= MAX_FORMAT_TITLE_LEN):
                continue
            if _ANY_DIGIT_RE.search(title) or "…" in title or "..." in title:
                continue
            # 标题里又出现“八、”等编号，说明上一项标题吃到了下一章，视为无效整组
            if _CN_HEADING_RE.search(title) or "目录" in title:
                continue
            items.append(
                {
                    "key": f"format:{number}",
                    "kind": "format",
                    "order": number,
                    "number": number,
                    "numeral": cn_numeral(number),
                    "title": title,
                    "source_page": page_of[pos],
                    "printed_page": printed_of[pos],
                    "source_page_label": _page_label(page_of[pos], printed_of[pos]),
                    "quote": compact[pos : pos + len(marker) + len(title)][:240],
                }
            )
        if len(items) >= FORMAT_RUN_LENGTH:
            runs.append(items)

    if not runs:
        return _extract_multipart_response_formats(page_texts, page_of, printed_of)

    def run_score(items: list[dict]) -> int:
        titles = " ".join(item["title"] for item in items)
        score = len(items) * 2
        for keyword in ("勘察设计", "方案", "保证", "安全", "建议", "重点", "难点"):
            if keyword in titles:
                score += 3
        return score

    return max(runs, key=run_score)


def _parse_content_items(
    compact: str,
    start: int,
    page_of: list[int],
    printed_of: list[str | None],
    *,
    chinese: bool,
) -> list[dict]:
    """从“应包括下列内容”之后解析连续编号清单；序列断掉即停止。"""
    items: list[dict] = []
    cursor = start
    for number in range(1, _MAX_SCHEME_ITEMS + 1):
        marker = _numeral_marker(number, chinese=chinese)
        position = compact.find(marker, cursor, cursor + 320)
        if position < 0:
            break
        body_start = position + len(marker)
        terminator = None
        for idx in range(body_start, min(len(compact), body_start + 220)):
            if compact[idx] in "；;。.":
                terminator = idx
                break
        if terminator is None:
            break
        title = compact[body_start:terminator].strip().strip("、，,：:")
        if not (2 <= len(title) <= _MAX_TITLE_LEN):
            break
        items.append(
            {
                "position": position,
                "title": title,
                "quote": compact[position : terminator + 1][:240],
                "source_page": page_of[position],
                "printed_page": printed_of[position],
                "source_page_label": _page_label(page_of[position], printed_of[position]),
            }
        )
        cursor = terminator + 1
    return items


def _extract_scheme_contents(
    compact: str, page_of: list[int], printed_of: list[str | None]
) -> list[dict]:
    """提取“勘察设计方案应包括（但不限于）下列内容”后的方案内容清单。

    S2 原文（p126）用阿拉伯数字 1、…10、，S1 原文（p114）用中文数字 一、…十、；
    两种编号都支持，跨页由去空白字符流自动合并。至少 3 项才视为有效清单。
    """
    best: list[dict] = []
    for trigger in _SCHEME_TRIGGER_RE.finditer(compact):
        start = trigger.end()
        while start < len(compact) and compact[start] in "：:，,。；;、 \n":
            start += 1
        for chinese in (False, True):
            items = _parse_content_items(
                compact, start, page_of, printed_of, chinese=chinese
            )
            if len(items) > len(best):
                best = items
    if len(best) < 3:
        return []

    sections: list[dict] = []
    for order, item in enumerate(best, start=1):
        sections.append(
            {
                "key": f"content:{order}",
                "kind": "content",
                "order": order,
                "title": item["title"],
                "source_page": item["source_page"],
                "printed_page": item["printed_page"],
                "source_page_label": item["source_page_label"],
                "quote": item["quote"],
            }
        )
    return sections


def _document_candidates(db: Session, project_id: UUID) -> list[tuple[Document, DocumentVersion]]:
    documents = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.role == "tender")
        .order_by(Document.created_at, Document.id)
        .all()
    )
    candidates: list[tuple[Document, DocumentVersion]] = []
    for document in documents:
        versions = (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_id == document.id)
            .order_by(DocumentVersion.revision.desc())
            .all()
        )
        for version in versions:
            candidates.append((document, version))
    return candidates


def _empty_result(
    project_id: UUID, warnings: list[str], *, extraction_method: str = "rules"
) -> dict:
    return {
        "project_id": str(project_id),
        "document": None,
        "scoring_sections": [],
        "format_sections": [],
        "scheme_contents": [],
        "extraction_method": extraction_method,
        "extraction": {
            "source": extraction_method,
            "scoring_count": 0,
            "format_count": 0,
            "contents_count": 0,
            "fallback": True,
        },
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# D15：LLM 辅助提取（规则法结果不完整时的 fallback）
# ---------------------------------------------------------------------------

LLM_FALLBACK_MAX_CHARS = 24000
LLM_FALLBACK_PAGE_PAD = 2


def _llm_fallback_enabled() -> bool:
    """测试环境通过 BIDPOC_LLM_STRUCTURE_FALLBACK=0 关闭，避免真实网关调用。"""
    return bool(
        getattr(settings, "llm_structure_fallback", True)
        and settings.llm_base_url
        and settings.llm_api_key
    )


def _fallback_pages(pages: list[_Page]) -> list[_Page]:
    """取“评分标准/2.2.4”页与“投标文件格式/方案内容清单”页各 ±2 页。"""
    selected: set[int] = set()
    for page in pages:
        text = page.text or ""
        if re.search(r'(?:^|\n)\s*(?:目\s*录|目\s*次)\s*(?:\n|$)', text):
            continue
        if "2.2.4" in text or "评分标准" in text or "评审标准" in text:
            selected.update(range(page.page_no - LLM_FALLBACK_PAGE_PAD, page.page_no + LLM_FALLBACK_PAGE_PAD + 1))
        if any(word in text for word in ('投标文件格式', '响应文件格式', '响文件格式', '、勘察设计方案', '方案应包括', '方案编制内容')):
            selected.update(range(page.page_no - LLM_FALLBACK_PAGE_PAD, page.page_no + LLM_FALLBACK_PAGE_PAD + 1))
    return [page for page in pages if page.page_no in selected]


def _fallback_input_text(pages: list[_Page]) -> str:
    chunks = [f"【第{page.page_no}页】\n{page.text or ''}" for page in pages]
    return "\n".join(chunks)[:LLM_FALLBACK_MAX_CHARS]


def _llm_structure_validator(data: dict) -> None:
    for key in ("scoring_sections", "format_sections", "scheme_contents"):
        value = data.get(key)
        if value is None:
            continue
        if not isinstance(value, list):
            raise ValueError(f"{key} 必须是数组")
        for idx, item in enumerate(value):
            if not isinstance(item, dict):
                raise ValueError(f"{key} 第 {idx + 1} 项不是对象")
            if not str(item.get("title") or "").strip():
                raise ValueError(f"{key} 第 {idx + 1} 项缺少 title")
            if not str(item.get("quote") or "").strip():
                raise ValueError(f"{key} 第 {idx + 1} 项缺少 quote")


def _extract_json(text: str) -> dict:
    t = (text or "").strip()
    if not t:
        raise ValueError("模型返回空内容")
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", t)
        t = re.sub(r"\s*```$", "", t)
    start = t.find("{")
    end = t.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("找不到 JSON 对象")
    data = json.loads(t[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象")
    return data


def _ground_llm_items(
    items: list, pages: list[_Page], warnings: list[str], label: str
) -> list[dict]:
    """quote 归一化后必须能在某输入页原文中找到；找不到丢弃并记 warning。"""
    page_texts = [
        (page, re.sub(r"\s+", "", page.text or "")) for page in pages
    ]
    grounded: list[dict] = []
    combined = ''.join(text for _, text in page_texts)
    chapter_end = re.compile(r'第[一二三四五六七八九十百0-9]+章')

    def in_category_context(position: int, markers) -> bool:
        for marker in markers:
            if marker.end() > position:
                continue
            next_chapter = chapter_end.search(combined, marker.end())
            if next_chapter is None or position < next_chapter.start():
                return True
        return False

    scheme_markers = list(re.finditer(
        r'(?:方案[^。；;]{0,12}(?:应|需)包括(?:[（(]但不限于[）)])?(?:下列|以下)内容|方案编制内容[:：])', combined))
    format_markers = list(re.finditer(r'(?:投标|响应|响)文件格式', combined))
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        quote = str(item.get("quote") or "").strip()
        if not title or not quote:
            continue
        needle = re.sub(r"\s+", "", quote)
        matched_page = None
        for page, text in page_texts:
            if needle and needle in text:
                matched_page = page
                break
        if matched_page is None:
            warnings.append(
                f"LLM 辅助提取的{label}「{title[:40]}」quote 未能回链到原文页，已丢弃。"
            )
            continue
        # A verbatim procurement clause is not proof that it is an outline item.
        # Keep category provenance as well as text provenance.
        if label in ('格式章节', '方案内容清单'):
            title_key = _norm_title_key(title)
            if not title_key or title_key not in _norm_title_key(quote):
                warnings.append(f'LLM辅助提取的{label}「{title[:40]}」标题未出现在所引原文中，已丢弃。')
                continue
            markers = format_markers if label == '格式章节' else scheme_markers
            located = None
            offset = 0
            for page, text in page_texts:
                position = text.find(needle)
                while position >= 0:
                    if in_category_context(offset + position, markers):
                        located = page
                        break
                    position = text.find(needle, position + 1)
                if located is not None:
                    break
                offset += len(text)
            if located is None:
                warnings.append(f'LLM辅助提取的{label}「{title[:40]}」原文不属于对应目录区域，已丢弃。')
                continue
            matched_page = located
        grounded.append(
            {
                "title": title[:80],
                "quote": quote[:240],
                "source_page": matched_page.page_no,
                "printed_page": matched_page.printed_page,
                "source_page_label": _page_label(
                    matched_page.page_no, matched_page.printed_page
                ),
            }
        )
    return grounded


def _llm_assist_structure(
    pages: list[_Page], warnings: list[str]
) -> dict[str, list[dict]]:
    """调用 LLM 补充抽取；任何异常都只记 warning，由调用方保留规则法结果。"""
    empty = {"scoring_sections": [], "format_sections": [], "scheme_contents": []}
    if not _llm_fallback_enabled():
        return empty
    selected_pages = _fallback_pages(pages)
    text = _fallback_input_text(selected_pages)
    if not text:
        warnings.append("LLM 辅助提取：未找到评分标准/投标文件格式相关页，已跳过。")
        return empty

    system = (
        "你是招标文件结构抽取助手。只输出一个合法 JSON 对象，不要 Markdown 代码块，"
        "不要解释。\n"
        "任务：从给定页文本中抽取技术标目录依据，分三类：\n"
        "1. scoring_sections：评标办法实际列出的技术方案、团队人员配置、履约能力相关评分栏目，"
        "按原文保持栏目粒度和顺序；不得只抽方案而漏人员/能力栏目，不把栏目中的细目再造为同级栏目；\n"
        "2. format_sections：投标或响应文件格式区域实际列出的文书或技术章节，"
        "包括授权书、身份证明、承诺函、联合体协议、资格证明、报价函/表、商务应答、基本情况/业绩表，"
        "以及确有格式标题的人员、技术方案、保密、安全、建议。法律商务表单也须提取，后续系统会分流，不写成技术正文；\n"
        "3. scheme_contents：招标文件明确列出的方案编制内容清单（如“勘察设计方案应包括"
        "下列内容：1、工程概况；2、……”）。\n"
        "采购服务内容、质量要求、成果要求、安全责任等合同条款不等于方案编制目录；"
        "format_sections只能来自投标/响应文件格式区域中的实际标题，不得自行概括合同条款增加格式标题。\n"
        "硬约束：每一项必须给出 title 与 quote；quote 必须逐字摘自给定页文本（可跨行，"
        "但不得改写、不得编造）；找不到依据就不要输出该项。\n"
        '输出结构：{"scoring_sections":[{"title":"...","quote":"..."}],'
        '"format_sections":[{"title":"...","quote":"..."}],'
        '"scheme_contents":[{"title":"...","quote":"..."}]}'
    )
    prompt = f"以下为招标文件按页截取的原文：\n\n{text}\n\n请抽取上述三类结构。只输出 JSON。"
    try:
        client = quality_client(AnthropicCompatClient)
        result = client.chat(system, [{"role": "user", "content": prompt}], max_tokens=8192, thinking=False)
        data = _extract_json(result.text)
        _llm_structure_validator(data)
    except LLMError as exc:
        warnings.append(f"LLM 辅助提取失败（{exc.code}），已保留规则法结果。")
        return empty
    except (ValueError, json.JSONDecodeError) as exc:
        warnings.append(f"LLM 辅助提取输出不合格（{exc}），已保留规则法结果。")
        return empty
    except Exception as exc:  # 模型网关客户端初始化等异常不能影响规则法结果
        logger.warning("LLM 辅助提取异常：%s", exc)
        warnings.append("LLM 辅助提取异常，已保留规则法结果。")
        return empty

    return {
        "scoring_sections": _ground_llm_items(
            data.get("scoring_sections") or [], selected_pages, warnings, "评分项"
        ),
        "format_sections": _ground_llm_items(
            data.get("format_sections") or [], selected_pages, warnings, "格式章节"
        ),
        "scheme_contents": _ground_llm_items(
            data.get("scheme_contents") or [], selected_pages, warnings, "方案内容清单"
        ),
    }


def _merge_titled(primary: list[dict], secondary: list[dict]) -> tuple[list[dict], int]:
    out = list(primary)
    seen = {_norm_title_key(item.get("title") or "") for item in out}
    added = 0
    for item in secondary:
        key = _norm_title_key(item.get("title") or "")
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(item)
        added += 1
    return out, added


def _renumber(items: list[dict], *, kind: str) -> list[dict]:
    for order, item in enumerate(items, start=1):
        item["order"] = order
        if kind == "scoring":
            item["key"] = f"scoring:{order}"
            item["kind"] = "scoring"
        elif kind == "content":
            item["key"] = f"content:{order}"
            item["kind"] = "content"
    return items


def _finalize_format_items(items: list[dict]) -> list[dict]:
    """给 LLM 补充的格式章节补齐 number/numeral/key（规则法项保持原编号）。"""
    used = {item.get("number") for item in items if item.get("number")}
    next_number = 1
    for item in items:
        if item.get("number"):
            item.setdefault("kind", "format")
            item.setdefault("order", item["number"])
            item.setdefault("numeral", cn_numeral(int(item["number"])))
            item.setdefault("key", f"format:{item['number']}")
            continue
        while next_number in used:
            next_number += 1
        item["number"] = next_number
        item["order"] = next_number
        item["numeral"] = cn_numeral(next_number)
        item["key"] = f"format:{next_number}"
        item["kind"] = "format"
        used.add(next_number)
        next_number += 1
    return items


def extract_tender_structure(db: Session, project_id: UUID) -> dict:
    """提取招标文件结构。只读；没有可用招标文件时返回空结构 + warnings。

    D15：新增 `scheme_contents`（方案编制内容清单），并在规则法结果不完整
    （评分项 <2 且无内容清单）时尝试 LLM 辅助提取；LLM 失败/回链失败只降级，
    不抛 500。
    """
    warnings: list[str] = []
    candidates = _document_candidates(db, project_id)
    if not candidates:
        return _empty_result(
            project_id, ["未找到招标文件（role=tender），目录将回退到标准章节库/模型规划。"]
        )

    best: dict | None = None
    for document, version in candidates:
        pages = _load_pages(db, version.id)
        if not pages:
            warnings.append(f"《{document.title}》v{version.revision} 没有可用的页文本，已跳过。")
            continue
        compact, page_of, printed_of = _compact(pages)
        page_texts = {page.page_no: page.text for page in pages}
        scoring_sections = _extract_scoring_sections(compact, page_of, printed_of)
        format_sections = _extract_format_sections(
            compact, page_of, printed_of, page_texts
        )
        scheme_contents = _extract_scheme_contents(compact, page_of, printed_of)
        extraction_method = "rules"

        # 规则法不完整时才请 LLM；S1/S2 都能由规则法拿到内容清单，不会触发模型调用
        if len(scoring_sections) < 2 and not scheme_contents:
            llm = _llm_assist_structure(pages, warnings)
            if any(llm.values()):
                extraction_method = "rules+llm"
                scoring_sections, scoring_added = _merge_titled(
                    scoring_sections, llm["scoring_sections"]
                )
                if scoring_added:
                    scoring_sections = _renumber(scoring_sections, kind="scoring")
                format_sections, _ = _merge_titled(
                    format_sections, llm["format_sections"]
                )
                format_sections = _finalize_format_items(format_sections)
                scheme_contents, contents_added = _merge_titled(
                    scheme_contents, llm["scheme_contents"]
                )
                if contents_added:
                    scheme_contents = _renumber(scheme_contents, kind="content")

        if not scoring_sections and not format_sections and not scheme_contents:
            warnings.append(
                f"《{document.title}》v{version.revision} 未识别到 2.2.4（2）评分项、"
                "方案内容清单或投标文件格式章节。"
            )
            continue
        result = {
            "project_id": str(project_id),
            "document": {
                "id": str(document.id),
                "title": document.title,
                "version_id": str(version.id),
                "revision": version.revision,
                "page_count": len(pages),
            },
            "scoring_sections": scoring_sections,
            "format_sections": format_sections,
            "scheme_contents": scheme_contents,
            "extraction_method": extraction_method,
            "extraction": {
                "source": extraction_method,
                "scoring_count": len(scoring_sections),
                "format_count": len(format_sections),
                "contents_count": len(scheme_contents),
                "fallback": not bool(scoring_sections or scheme_contents),
            },
            "warnings": [],
        }
        if scoring_sections or scheme_contents:
            if scheme_contents and len(scheme_contents) < 3:
                result["warnings"].append(
                    f"方案内容清单只识别到 {len(scheme_contents)} 项，请人工核对。"
                )
            if scoring_sections and len(scoring_sections) < 5:
                result["warnings"].append(
                    f"只识别到 {len(scoring_sections)} 个评分项（S1 标准为 5 个），按实际结构生成。"
                )
            if not format_sections and not scheme_contents:
                result["warnings"].append("未识别到投标文件格式第五～十项，格式补充章节可能不全。")
            result["warnings"] = list(dict.fromkeys(warnings + result["warnings"]))
            return result
        if best is None or len(format_sections) > len(best["format_sections"]):
            best = result

    if best is not None:
        best["warnings"] = list(dict.fromkeys(warnings + best.get("warnings", [])))
        best["extraction"]["fallback"] = True
        best["warnings"].append(
            "未识别到评标办法 2.2.4(2) 评分项或方案内容清单，目录将回退到标准章节库/模型规划。"
        )
        return best

    warnings.append("所有招标文件都未识别到可用结构，目录将回退到标准章节库/模型规划。")
    return _empty_result(project_id, list(dict.fromkeys(warnings)))

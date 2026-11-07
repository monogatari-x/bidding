"""D17：事实完整取证（F03/F05，验收 T01）。

三件事（全部通用，不绑定具体项目/页码）：
1. 枚举完整性：识别“共分 N 段/共 N 个标段/N 个单元”及随后的 (1)…(2)… 枚举；
   对已抽取的规模类事实核对分量条目数，缺段 → status='gap'（不是 missing_fact）；
2. 跨页条目：证据回链时自动附加命中页的下一页文本（原文条目跨页断行是常态）；
3. 定向补抽：取枚举所在页 ±1 页文本，只让模型补缺失段；quote 必须能在相邻页
   逐字回链，补到则升级 candidate，补不到保留 gap 并注明“已检索相邻页未取得”。

同时提供规模指标的确定性解析（规则法），与 LLM 抽取互补：
- 解析 “治理河长 6.065km / 疏浚平整河道 5.1km / 新建堤防 10.20km / 基础加固 0.562km”；
- 总量与分段事实分别带 ``conditions.total / conditions.segment / segment_name``；
- 不猜测、不换算单位、不改数字。
"""
from __future__ import annotations

import json
import re

SCALE_METRICS = (
    # (metric key, 中文标签, 匹配词)
    ("river_length", "治理河长", ("治理河长", "治理长度", "河道长度", "河长")),
    ("dredging_length", "疏浚平整河道", ("疏浚平整河道", "疏浚长度", "疏浚")),
    ("embankment_length", "新建堤防", ("新建堤防", "堤防长度")),
    ("foundation_reinforcement", "基础加固", ("基础加固",)),
    ("bank_protection", "护岸", ("护岸",)),
)
SEGMENT_DECL_RE = re.compile(r"共\s*(?:分\s*)?([一二三四五六七八九十两\d]+)\s*(?:个)?\s*(?:标段|段|单元|区段)")
ENTRY_RE = re.compile(r"[（(]\s*(\d{1,2})\s*[）)]")
UNIT_PATTERN = r"(km|KM|公里|m|米)"
NUM_UNIT_RE = r"([-+]?\d+(?:\.\d+)?)\s*" + UNIT_PATTERN
CHINESE_DIGITS = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
SECTION_BREAK_RE = re.compile(r"\n\s*\d+(?:\.\d+)+\s*[、.]?\s*|\n\s*第[一二三四五六七八九十]+[章条节]")
NORMALIZE_RE = re.compile(r"\s+")


def normalize(text: str | None) -> str:
    return NORMALIZE_RE.sub("", str(text or ""))


def chinese_number(token: str) -> int | None:
    token = str(token or "").strip()
    if not token:
        return None
    if token.isdigit():
        return int(token)
    if token in CHINESE_DIGITS:
        return CHINESE_DIGITS[token]
    # 十一 / 二十 / 二十三
    if "十" in token:
        left, _, right = token.partition("十")
        tens = CHINESE_DIGITS.get(left, 1) if left else 1
        ones = CHINESE_DIGITS.get(right, 0) if right else 0
        return tens * 10 + ones
    return None


def find_declared_segments(text: str) -> dict | None:
    """识别“共分 N 段/N 个标段”，返回声明与枚举位置。"""
    match = SEGMENT_DECL_RE.search(text or "")
    if not match:
        return None
    declared = chinese_number(match.group(1))
    if not declared or declared < 2:
        return None
    tail = text[match.end() : match.end() + 3000]
    entries = []
    for entry in ENTRY_RE.finditer(tail):
        no = int(entry.group(1))
        if no < 1 or no > declared:
            continue
        entries.append({"no": no, "start": match.end() + entry.start(), "end": None})
    # 只保留连续 1..N 的条目，避免把评分项编号误当分段
    ordered = []
    expected = 1
    for entry in entries:
        if entry["no"] == expected:
            ordered.append(entry)
            expected += 1
        if expected > declared:
            break
    if len(ordered) < 2:
        return None
    for index, entry in enumerate(ordered):
        if index + 1 < len(ordered):
            entry["end"] = ordered[index + 1]["start"]
        else:
            boundary = SECTION_BREAK_RE.search(text, entry["start"] + 1)
            entry["end"] = boundary.start() if boundary and boundary.start() > entry["start"] else min(
                len(text), entry["start"] + 1200
            )
    return {
        "declared": declared,
        "start": match.start(),
        "end": match.end(),
        "entries": ordered,
        "declaration_quote": text[match.start() : match.end() + 30].strip(),
    }


def _clause_quote(text: str, start: int, end: int, limit: int = 120) -> str:
    left = max(0, start - 30)
    right = min(len(text), end + 30)
    quote = re.sub(r"\s+", "", text[left:right]).strip("，。；、,; ")
    return quote[:limit]


def _metric_pattern(aliases: tuple[str, ...]) -> re.Pattern:
    joined = "|".join(re.escape(alias) for alias in aliases)
    # 允许跨页换行（原文条目跨页断行是常态），但不得跨句号/分号
    return re.compile(rf"(?:{joined})[^。；;]{{0,24}}?{NUM_UNIT_RE}")


def parse_scale_facts(
    text: str,
    *,
    page_no: int | None = None,
    source_ids: list[str] | None = None,
    segment: str | None = None,
    segment_name: str | None = None,
    total: bool = False,
    declared_segments: int | None = None,
) -> list[dict]:
    """从一段原文中解析规模数值；只解析出现过的指标，不补猜。"""
    facts: list[dict] = []
    for key, label, aliases in SCALE_METRICS:
        pattern = _metric_pattern(aliases)
        for match in pattern.finditer(text or ""):
            value = match.group(1)
            unit = match.group(2)
            if unit in ("公里", "KM"):
                unit = "km"
            conditions: dict = {"total": bool(total)}
            if segment is not None:
                conditions["segment"] = str(segment)
            if segment_name:
                conditions["segment_name"] = segment_name
            if declared_segments:
                conditions["declared_segments"] = int(declared_segments)
            facts.append(
                {
                    "key": key,
                    "object_label": (
                        f"{label}（总）" if total else f"{label}（第{segment}段）"
                        if segment
                        else label
                    ),
                    "value_type": "decimal",
                    "value": value,
                    "unit": unit,
                    "quote": _clause_quote(text, match.start(), match.end()),
                    "conditions": conditions,
                    "source_ids": list(source_ids or []),
                    "page_no": page_no,
                    "status": "candidate",
                }
            )
    return facts


def extract_scale_facts_from_document(text: str, *, page_no=None, source_ids=None) -> list[dict]:
    """从整份招标文本中解析总量 + 分段值（通用枚举；没有枚举时只取总量）。"""
    declaration = find_declared_segments(text)
    facts: list[dict] = []
    if declaration:
        # 总量：声明出现之前的近段文本（“综合治理…新建堤防25.30km…共分2段”）
        head_start = max(0, declaration["start"] - 600)
        # 只取到枚举声明为止，避免把 (1)/(2) 的分段值误当总量
        head = text[head_start : declaration["end"] + 10]
        facts.extend(
            parse_scale_facts(
                head,
                page_no=page_no,
                source_ids=source_ids,
                total=True,
                declared_segments=declaration["declared"],
            )
        )
        for entry in declaration["entries"]:
            segment_text = text[entry["start"] : entry["end"]]
            # 段名：编号后到第一个指标词之间的短句
            name_match = re.match(r"[（(]\s*\d{1,2}\s*[）)]\s*([^，。；\n]{0,40})", segment_text)
            segment_name = (
                re.sub(r"(段|治理河长|疏浚|新建堤防|基础加固|护岸).*$", "", name_match.group(1)).strip()
                if name_match
                else None
            )
            facts.extend(
                parse_scale_facts(
                    segment_text,
                    page_no=page_no,
                    source_ids=source_ids,
                    segment=str(entry["no"]),
                    segment_name=segment_name or None,
                    total=False,
                    declared_segments=declaration["declared"],
                )
            )
    else:
        facts.extend(parse_scale_facts(text, page_no=page_no, source_ids=source_ids, total=True))
    return facts


def extract_scope_facts_from_document(text: str, *, page_no=None, source_ids=None) -> list[dict]:
    """规则法抽取服务阶段/服务期限/合同范围（F02）；LLM 抽不到时的确定性兜底。"""
    facts: list[dict] = []
    normalized = re.sub(r"\s+", " ", text or "")
    scope_match = re.search(
        r"招标范围\s*(?:[：:])?\s*(?:☑|√|■|□)?\s*([^。；\n]{0,40}?阶段)\s*的?\s*(勘察设计|设计|咨询|施工)",
        normalized,
    )
    if scope_match:
        stage_text = re.sub(r"\s+", "", scope_match.group(1))
        quote = normalized[scope_match.start() : scope_match.end() + 20].strip()
        facts.append(
            {
                "key": "service_stage_scope",
                "object_label": "服务阶段（合同范围）",
                "value_type": "text",
                "value": stage_text,
                "unit": None,
                "quote": quote,
                "conditions": {"scope_source": "招标范围"},
                "source_ids": list(source_ids or []),
                "page_no": page_no,
                "status": "candidate",
            }
        )
        facts.append(
            {
                "key": "contract_scope",
                "object_label": "合同工作范围",
                "value_type": "text",
                "value": normalized[scope_match.start() : scope_match.end() + 40].strip(),
                "unit": None,
                "quote": quote,
                "conditions": {},
                "source_ids": list(source_ids or []),
                "page_no": page_no,
                "status": "candidate",
            }
        )
    duration_match = re.search(
        r"(?:勘察设计)?服务期限\s*(?:[：:])?\s*(\d+(?:\.\d+)?)\s*(日|天|日历天|个月|月)",
        normalized,
    )
    if duration_match:
        value = duration_match.group(1)
        unit = duration_match.group(2)
        if unit in ("日", "天"):
            unit = "日历天"
        facts.append(
            {
                "key": "service_duration",
                "object_label": "勘察设计服务期限",
                "value_type": "duration",
                "value": value,
                "unit": unit,
                "quote": normalized[duration_match.start() : duration_match.end() + 20].strip(),
                "conditions": {},
                "source_ids": list(source_ids or []),
                "page_no": page_no,
                "status": "candidate",
            }
        )
    return facts


def segment_source_text(declaration: dict, text: str, segment_no: int) -> str:
    for entry in declaration.get("entries") or []:
        if int(entry["no"]) == int(segment_no):
            return text[entry["start"] : entry["end"]]
    return ""


def check_segment_completeness(
    facts: list[dict],
    tender_text: str,
) -> list[dict]:
    """核对分度量与枚举声明；返回 gap 描述（detail 含声明/已取/缺段）。

    只有“缺失段的原文确实提到该指标”才判 gap；原文未提到的指标视为确实没有。
    """
    declaration = find_declared_segments(tender_text)
    if not declaration:
        return []
    declared = declaration["declared"]
    by_metric: dict[str, set[int]] = {}
    for fact in facts:
        conditions = fact.get("conditions") or {}
        segment = conditions.get("segment")
        if segment in (None, ""):
            continue
        try:
            segment_no = int(str(segment))
        except (TypeError, ValueError):
            continue
        metric = fact.get("key")
        by_metric.setdefault(str(metric), set()).add(segment_no)

    gaps: list[dict] = []
    for key, label, aliases in SCALE_METRICS:
        found = by_metric.get(key) or set()
        # 只有该指标在至少一个分段中被取到、或者原文存在枚举指标词时才检查
        mentioned_segments = set()
        for entry in declaration["entries"]:
            segment_text = tender_text[entry["start"] : entry["end"]]
            if any(alias in segment_text for alias in aliases):
                mentioned_segments.add(int(entry["no"]))
        if not mentioned_segments:
            continue
        missing = sorted(mentioned_segments - found)
        if not missing:
            continue
        gaps.append(
            {
                "key": key,
                "object_label": f"{label}（分段完整性）",
                "declared_segments": declared,
                "found_segments": sorted(found),
                "missing_segments": missing,
                "detail": (
                    f"声明共 {declared} 段，已取 {len(found)} 段"
                    f"（{sorted(found) or '无'}），缺第 {missing} 段；"
                    "已按枚举页 ±1 页定向补抽。"
                ),
                "source_quote": declaration["declaration_quote"],
            }
        )
    return gaps


def adjacent_pages_corpus(blocks: list, page_no: int, *, span: int = 1) -> tuple[str, list]:
    """返回命中页 ±span 页的合并文本与块列表（同一 document_version 内）。"""
    if not blocks:
        return "", []
    document_version_id = getattr(blocks[0], "document_version_id", None)
    wanted = [
        block
        for block in blocks
        if getattr(block, "document_version_id", None) == document_version_id
        and abs(int(getattr(block, "page_no", 0)) - int(page_no)) <= span
    ]
    wanted.sort(key=lambda block: int(getattr(block, "page_no", 0)))
    text = "\n".join(
        f"【第{getattr(block, 'page_no', '')}页】\n{getattr(block, 'text', '')}" for block in wanted
    )
    return text, wanted


def cross_page_append(blocks: list, hit_block) -> list:
    """证据回链：命中页自动附加下一页块（跨页条目）。返回去重后的块列表。"""
    if hit_block is None:
        return []
    page_no = int(getattr(hit_block, "page_no", 0))
    version = getattr(hit_block, "document_version_id", None)
    selected = {str(getattr(hit_block, "id", "")): hit_block}
    for block in blocks or []:
        if getattr(block, "document_version_id", None) != version:
            continue
        if int(getattr(block, "page_no", 0)) == page_no + 1:
            selected[str(getattr(block, "id", ""))] = block
    return list(selected.values())


REEXTRACT_PROMPT = """你是水利工程设计招标文件的定向补抽器。只输出一个 JSON 数组，不要解释。
给定：① 招标文件中“共分 N 段”枚举所在页及相邻页文本；② 已抽取的分段事实摘要；③ 缺失段号。
任务：只补抽缺失段中出现的下列规模指标（没有出现就不要输出）：
治理河长、疏浚平整河道、新建堤防、基础加固、护岸。
每条输出：
{"key":"river_length|dredging_length|embankment_length|foundation_reinforcement|bank_protection",
 "segment":"段号(数字字符串)", "value":"数字（不改写、不换算）", "unit":"km 或 m",
 "quote":"原文逐字摘录（≤120字，必须来自给定文本）"}
规则：quote 必须能在给定文本中逐字找到；不得推断、不得补算总量；只输出 JSON 数组。"""


def build_reextract_prompt(
    page_text: str,
    gap: dict,
    existing: list[dict],
    *,
    declared: int | None = None,
) -> str:
    lines = [
        f"缺失段号：{gap.get('missing_segments')}",
        f"已抽分段摘要：{json.dumps(existing, ensure_ascii=False)}",
    ]
    if declared:
        lines.append(f"枚举声明：共 {declared} 段")
    lines.extend(["", "原文（枚举页 ±1 页）：", page_text[:12000]])
    return "\n".join(lines)


def parse_reextract_output(text: str) -> list[dict]:
    if not text or not text.strip():
        return []
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    start, end = value.find("["), value.rfind("]")
    if start < 0 or end <= start:
        return []
    try:
        data = json.loads(value[start : end + 1])
    except json.JSONDecodeError:
        return []
    return data if isinstance(data, list) else []


VALID_KEYS = {key for key, _, _ in SCALE_METRICS}


def validate_reextracted(items: list[dict], corpus: str, *, missing_segments: list) -> list[dict]:
    """定向补抽结果校验：key 合法、段号在缺失段内、quote 可在相邻页逐字回链。"""
    corpus_norm = normalize(corpus)
    valid: list[dict] = []
    missing = {str(x) for x in missing_segments}
    for item in items or []:
        if not isinstance(item, dict):
            continue
        key = str(item.get("key") or "").strip()
        segment = str(item.get("segment") or "").strip()
        quote = str(item.get("quote") or "").strip()
        value = str(item.get("value") or "").strip()
        if key not in VALID_KEYS or segment not in missing or not value:
            continue
        if not quote or normalize(quote) not in corpus_norm:
            continue
        valid.append(
            {
                "key": key,
                "segment": segment,
                "value": value,
                "unit": str(item.get("unit") or "").strip() or None,
                "quote": quote,
            }
        )
    return valid


def targeted_reextract(
    client,
    page_text: str,
    gap: dict,
    existing: list[dict],
    *,
    declared: int | None = None,
    max_tokens: int = 2048,
) -> dict:
    """调用一次模型定向补抽；返回 {items, raw, error}，不抛异常由调用方决定。"""
    prompt = build_reextract_prompt(page_text, gap, existing, declared=declared)
    try:
        result = client.chat(
            REEXTRACT_PROMPT,
            [{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            thinking=False,
        )
    except Exception as exc:  # noqa: BLE001 - 补抽失败不阻断主流程
        return {"items": [], "raw": "", "error": f"{type(exc).__name__}: {exc}"}
    items = parse_reextract_output(result.text)
    valid = validate_reextracted(
        items, page_text, missing_segments=gap.get("missing_segments") or []
    )
    return {
        "items": valid,
        "raw": result.text or "",
        "error": None,
        "usage": {
            "model": result.model,
            "input_tokens": int(result.input_tokens or 0),
            "output_tokens": int(result.output_tokens or 0),
        },
    }

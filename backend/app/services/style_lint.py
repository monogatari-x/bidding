"""D16/D17：文风 lint（生成后自动跑，minor 级，不阻断）。

五类规则：
- STYLE_META_NARRATIVE：元叙述（“本章…”“本节将…”“响应性说明”“不替代”“综上”“众所周知”）；
- STYLE_PLACEHOLDER_IN_TEXT：占位符（【待核实】/【待确认】）被写进正文段落；
- STYLE_LIST_DUMP：单段“：X；Y；Z”式清单罗列（≥2 个顿号/分号且无动词）；
- STYLE_LONG_SENTENCE：单句超过 150 字且无标点断句；
- SENTENCE_ANOMALY（D17）：病句（6+ 字片段短距离重复、“的…的…的”叠句），
  由调用方触发一次单句 LLM 重写。

只提示、不改写正文；结果由调用方并入 revision.issues。
"""
from __future__ import annotations

import re

META_PATTERNS = (
    "本章",
    "本节将",
    "本节主要",
    "响应性说明",
    "不替代",
    "综上",
    "众所周知",
)
PLACEHOLDER_PATTERNS = ("【待核实】", "【待确认】")
VERB_MARKERS = (
    "应",
    "将",
    "由",
    "采用",
    "负责",
    "确保",
    "按",
    "进行",
    "开展",
    "建立",
    "落实",
    "组织",
    "完成",
    "提交",
    "复核",
    "审查",
    "配备",
    "配置",
    "制定",
    "执行",
    "保障",
    "满足",
    "达到",
    "形成",
    "通过",
    "包括",
    "结合",
    "根据",
    "拟",
    "对",
)
MAX_SENTENCE_CHARS = 150

# D28：防御性/免责性表述（用户人工审阅第1章后逐条指定）。
# 检测是确定性的；修复优先交给生成模型重写，程序只在能保证句子完整时做删除式兜底。
DEFENSIVE_PATTERNS: tuple[tuple[str, "re.Pattern[str]"], ...] = (
    ("按招标文件载明", re.compile(r"(?:按|根据|依据)?招标文件(?:及澄清文件)?载明")),
    ("须结合确认", re.compile(r"须结合[^。；\n]{0,60}?(?:确认|核实|确定)")),
    ("以…为准", re.compile(r"以[^。；\n]{0,60}?为准")),
    ("不在本节预设", re.compile(r"不在本[节章][^。；\n]{0,12}(?:预设|推定|作出)")),
    ("系末位精度舍入", re.compile(r"系[^。；\n]{0,24}(?:末位|精度|舍入)[^。；\n]{0,24}所致|系末位(?:精度)?舍入")),
    ("以澄清为准", re.compile(r"以澄清(?:文件)?(?:载明)?为准")),
    ("不以任一…替代", re.compile(r"不以任一[^。；\n]{0,80}?替代")),
    ("尚缺乏", re.compile(r"尚(?:缺乏|缺少|不能替代)")),
    ("现阶段不…判定", re.compile(
        r"现阶段[^。；\n]{0,40}(?:不|未)[^。；\n]{0,30}(?:判定|确定|评价|定论)"
    )),
    ("资料依据不足", re.compile(r"资料依据不足|依据不足(?:，|,)?本段需重新生成")),
    ("需以…为依据", re.compile(
        r"需(?:要)?以[^。；\n]{0,80}?为依据"
    )),
)

_DEFENSIVE_ANY_RE = re.compile("|".join(f"(?:{pattern.pattern})" for _, pattern in DEFENSIVE_PATTERNS))

# 可确定性删除的防御性从句（保留其前后的事实内容）。
_DEFENSIVE_CLAUSE_RES = (
    re.compile(r"^(?:(?:按|根据|依据)?招标文件(?:及澄清文件)?载明的[^，,。；;\n]{0,20}[，,]\s*)"),
    re.compile(r"^(?:(?:按|根据|依据)?招标文件(?:及澄清文件)?载明的?|招标文件载明)\s*"),
    re.compile(r"[，,；;]?\s*系[^。；\n]{0,30}(?:末位|精度|舍入)[^。；\n]{0,30}所致"),
    re.compile(r"[，,；;]?\s*(?:最终|具体)?[^，,。；;\n]{0,30}以[^，,。；;\n]{0,50}为准"),
    re.compile(r"[，,；;]?\s*须结合[^。；\n]{0,60}?(?:确认|核实|确定)"),
    re.compile(r"[，,；;]?\s*不在本[节章][^。；\n]{0,40}"),
    re.compile(r"[，,；;]?\s*不以任一[^。；\n]{0,80}?替代[^。；\n]{0,40}"),
    re.compile(r"[，,；;]?\s*现阶段[^。；\n]{0,50}(?:判定|确定|评价|定论)"),
    re.compile(r"[，,；;]?\s*需(?:要)?以[^。；\n]{0,80}?为依据"),
    re.compile(r"[，,；;]?\s*尚(?:缺乏|缺少)[^。；\n]{0,60}"),
)

_PREDICATE_MARKERS = (
    "位于", "地处", "流经", "覆盖", "包括", "达到", "新建", "治理", "疏浚", "加固",
    "建设", "实施", "承担", "开展", "完成", "形成", "构成", "反映", "表明", "体现",
    "影响", "需要", "增长", "推进", "保护", "保障", "提高", "降低", "减少",
    "规划", "划定", "设置", "位于", "汇入", "连接", "位于", "分布",
)


def _iter_text_units(blocks: list[dict]):
    """遍历可检测/可改写的文本单元：返回 (block, path, unit, text)。"""
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype in ("heading", "paragraph"):
            yield block, ["text"], btype, str(block.get("text") or "")
        elif btype == "list":
            for index, item in enumerate(block.get("items") or []):
                yield block, ["items", index], "list_item", str(item or "")
        elif btype == "table":
            if block.get("caption"):
                yield block, ["caption"], "table_caption", str(block.get("caption") or "")
            for index, header in enumerate(block.get("headers") or []):
                yield block, ["headers", index], "table_header", str(header or "")
            for row_index, row in enumerate(block.get("rows") or []):
                for col_index, cell in enumerate(row or []):
                    yield block, ["rows", row_index, col_index], "table_cell", str(cell or "")


def _get_unit(block: dict, path: list) -> str:
    value = block
    for key in path:
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and isinstance(key, int) and 0 <= key < len(value):
            value = value[key]
        else:
            return ""
    return str(value or "")


def get_text_unit(block: dict, path: list) -> str:
    """公开的文本单元读取（供 chapter_generation 组装重写上下文）。"""
    return _get_unit(block, path)


def _set_unit(block: dict, path: list, text: str) -> None:
    if not path:
        return
    value = block
    for key in path[:-1]:
        if isinstance(value, dict):
            value = value.get(key)
        elif isinstance(value, list) and isinstance(key, int) and 0 <= key < len(value):
            value = value[key]
        else:
            return
    last = path[-1]
    if isinstance(value, dict):
        value[last] = text
    elif isinstance(value, list) and isinstance(last, int) and 0 <= last < len(value):
        value[last] = text


def _numbers_in_text(text: str) -> set[str]:
    return {match.group(0) for match in re.finditer(r"\d+(?:\.\d+)?", text or "")}


def protected_technical_condition(text: str) -> bool:
    """A style-only pass cannot establish that these conditions are dispensable."""
    return bool(re.search(
        r'须结合|需(?:要)?以|以[^。；\n]{0,80}为准|不以任一|仅(?:在|当)|'
        r'(?:通过|完成|取得)[^。；\n]{0,30}(?:后|方可)', text or ''))


def sentence_is_complete(text: str) -> bool:
    """改写/删除后的句子是否仍完整通顺（保守判定，避免留下残句）。"""
    value = (text or "").strip()
    if len(value) < 6:
        return False
    if not re.search(r"[一-鿿]", value):
        return False
    if value[0] in "，、；：。！？,;:!?)）":
        return False
    if value[0] in "与和及其并而但且":
        return False
    if value[-1] in "，、；：,;:的和与及或为以在对按须需应将把被的了":
        return False
    if value.count("（") != value.count("）") or value.count("(") != value.count(")"):
        return False
    return True


def _sentence_looks_complete(text: str) -> bool:
    if not sentence_is_complete(text):
        return False
    return any(marker in text for marker in _PREDICATE_MARKERS) or bool(_numbers_in_text(text))


def _tidy_text(text: str) -> str:
    value = re.sub(r"[ \t]+", "", text or "")
    value = re.sub(r"([，、；：,;:])\s*(?:[，、；：,;:])+", r"\1", value)
    value = re.sub(r"^[，、；：,;:\s]+", "", value)
    value = re.sub(r"\s+", "", value)
    return value.strip()


def strip_defensive_text(text: str, *, allow_fragment: bool = False) -> str:
    """确定性删除防御性从句/整句；不能保证完整时保留原句（交给模型重写）。"""
    value = str(text or "")
    if not value:
        return value
    # Style alone cannot establish that a design condition, governing boundary
    # or conflicting quantity is dispensable. Keep it for substantive review.
    if protected_technical_condition(value):
        return value
    # 先移除含防御性表述的括注，如“（分段合计24.29km，以澄清为准）”。
    def _drop_parenthetical(match):
        inner = match.group(0)
        return "" if _DEFENSIVE_ANY_RE.search(inner) else inner

    value = re.sub(r"[（(][^（）()]{0,200}[）)]", _drop_parenthetical, value)
    sentences = re.split(r"(?<=[。！？；\n])", value)
    kept: list[str] = []
    for raw in sentences:
        sentence = raw.strip()
        if not sentence:
            continue
        body = sentence.rstrip("。！？；\n")
        trailing = sentence[len(body):]
        if not _DEFENSIVE_ANY_RE.search(body):
            kept.append(sentence)
            continue
        working = body
        for pattern in _DEFENSIVE_CLAUSE_RES:
            working = pattern.sub("", working)
        working = _tidy_text(working)
        if not working:
            continue
        # 只剩“口径/资料载明”这类无数据的元话语，整句删除。
        if not _numbers_in_text(working) and ("口径" in working or "资料载明" in working):
            continue
        if allow_fragment or _sentence_looks_complete(working):
            kept.append(working + trailing)
    return _tidy_text("".join(kept))


def detect_defensive_statements(blocks: list[dict]) -> list[dict]:
    """返回防御性表述命中：{block_id, path, unit, sentence, patterns, snippets}。"""
    out: list[dict] = []
    for block, path, unit, text in _iter_text_units(blocks):
        block_id = str(block.get("id") or "")
        for sentence in _sentences(text):
            patterns: list[str] = []
            snippets: list[str] = []
            for name, pattern in DEFENSIVE_PATTERNS:
                match = pattern.search(sentence)
                if not match:
                    continue
                if name not in patterns:
                    patterns.append(name)
                snippet = match.group(0)
                if snippet not in snippets:
                    snippets.append(snippet)
            if patterns:
                out.append(
                    {
                        "block_id": block_id,
                        "path": list(path),
                        "unit": unit,
                        "sentence": sentence,
                        "patterns": patterns,
                        "snippets": snippets,
                    }
                )
    return out


def strip_defensive_unit(blocks: list[dict], hit: dict, *, allow_fragment: bool = False) -> bool:
    """对单条命中做确定性删除；返回是否改动。

    所有文本单元均保护数值与重要技术条件，不因同值出现在其他单元而删除。
    自动改写默认关闭；显式启用时也不自动处理受保护的技术条件。
    """
    block_id = str(hit.get("block_id") or "")
    path = [*(hit.get("path") or [])]
    block = next((b for b in blocks or [] if isinstance(b, dict) and str(b.get("id") or "") == block_id), None)
    if block is None or not path:
        return False
    original = _get_unit(block, path)
    cleaned = strip_defensive_text(original, allow_fragment=allow_fragment)
    if cleaned == original:
        return False
    if _numbers_in_text(original) - _numbers_in_text(cleaned):
        return False
    _set_unit(block, path, cleaned)
    return True


def apply_defensive_rewrites(
    blocks: list[dict], rewrites: list[dict], *, allow_fragment: bool = False
) -> tuple[int, list[dict]]:
    """把模型返回的防御性表述改写/删除写回正文。

    - rewritten 为空字符串表示整句删除；
    - 删除不得让当前文本单元丢失数值，必要技术条件留给人工审查；
    - 改写后该文本单元不得再命中防御性模式，且句子须完整。
    """
    by_id = {str(b.get("id") or ""): b for b in blocks or [] if isinstance(b, dict)}
    applied = 0
    rejected: list[dict] = []
    for item in rewrites or []:
        if not isinstance(item, dict):
            continue
        block_id = str(item.get("block_id") or "")
        path = [*(item.get("path") or [])]
        original = str(item.get("original") or "").strip()
        rewritten = str(item.get("rewritten") or "").strip()
        if protected_technical_condition(original):
            rejected.append({'block_id':block_id,'path':path,'reason':'technical_condition_requires_review'})
            continue
        block = by_id.get(block_id)
        if block is None or not path or not original:
            rejected.append({"block_id": block_id, "path": path, "reason": "missing_block_or_text"})
            continue
        unit_text = _get_unit(block, path)
        if original not in unit_text:
            rejected.append({"block_id": block_id, "path": path, "reason": "original_not_found"})
            continue
        old_numbers = _numbers_in_text(unit_text)
        if rewritten:
            if not allow_fragment and not sentence_is_complete(rewritten):
                rejected.append({"block_id": block_id, "path": path, "reason": "rewritten_incomplete"})
                continue
            new_text = unit_text.replace(original, rewritten, 1)
        else:
            pattern = re.compile(re.escape(original) + r"[。！？；]?")
            new_text = pattern.sub("", unit_text, count=1)
            new_text = re.sub(r"[ \t]{2,}", " ", new_text).strip()
        # 数值保护：原句数值不得从本块彻底消失。
        other_numbers: set[str] = set()
        for other_block, other_path, _unit, other_text in _iter_text_units([block]):
            if other_path != path:
                other_numbers |= _numbers_in_text(other_text)
        new_numbers = _numbers_in_text(new_text)
        missing = old_numbers - new_numbers - other_numbers
        if missing:
            rejected.append(
                {
                    "block_id": block_id,
                    "path": path,
                    "reason": "number_lost",
                    "numbers": sorted(missing),
                }
            )
            continue
        previous = unit_text
        _set_unit(block, path, new_text)
        remaining = [
            hit
            for hit in detect_defensive_statements([block])
            if str(hit.get("block_id")) == block_id and list(hit.get("path")) == path
        ]
        if remaining:
            _set_unit(block, path, previous)
            rejected.append(
                {
                    "block_id": block_id,
                    "path": path,
                    "reason": "still_defensive",
                    "patterns": remaining[0].get("patterns"),
                }
            )
            continue
        applied += 1
    return applied, rejected


def _block_text(block: dict) -> str:
    btype = block.get("type")
    if btype in ("heading", "paragraph"):
        return str(block.get("text") or "")
    if btype == "list":
        return "\n".join(str(x) for x in (block.get("items") or []))
    if btype == "table":
        parts = [str(block.get("caption") or "")]
        parts.extend(str(x) for x in (block.get("headers") or []))
        for row in block.get("rows") or []:
            parts.extend(str(x) for x in (row or []))
        return "\n".join(parts)
    return ""


def _paragraphs(blocks: list[dict]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for index, block in enumerate(blocks or []):
        if not isinstance(block, dict):
            continue
        if block.get("type") != "paragraph":
            continue
        bid = str(block.get("id") or f"b{index + 1}")
        text = str(block.get("text") or "").strip()
        if text:
            out.append((bid, text))
    return out


def _meta_narrative(text: str) -> list[str]:
    return [pattern for pattern in META_PATTERNS if pattern in text]


def _is_list_dump(text: str) -> bool:
    # 逐句判断，避免别处分句里的动词掩盖本句的清单式罗列
    for sentence in re.split(r"[。！？\n]", text):
        separators = sentence.count("、") + sentence.count("；") + sentence.count(";")
        if separators < 2:
            continue
        if any(marker in sentence for marker in VERB_MARKERS):
            continue
        # 至少 3 个短语（分隔符把句子切成 ≥3 段）
        parts = [p for p in re.split(r"[、；;]", sentence) if p.strip()]
        if len(parts) >= 3:
            return True
    return False


def _long_sentences(text: str) -> list[str]:
    sentences = [s.strip() for s in re.split(r"[。！？；;\n]", text) if s.strip()]
    return [s for s in sentences if len(s) > MAX_SENTENCE_CHARS]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"[。！？；;\n]", text) if s.strip()]


def _repeated_ngram(text: str) -> tuple[str, str] | None:
    """连续/短距离重复的 6+ 字片段，如“按招标文件载明的服务期限按招标文件载明”。"""
    compact = re.sub(r"\s+", "", text or "")
    for size in range(12, 5, -1):
        for index in range(0, len(compact) - size + 1):
            gram = compact[index : index + size]
            if re.search(r'[，,、；;：:。]', gram):
                continue  # enumerated roles may legitimately share a suffix
            if len(set(gram)) < 3:  # 全是同一字的重复不在此规则
                continue
            # 至少 3 个汉字，避免把“8.0km、8.0km”这类数值并列误判为病句
            if sum(1 for char in gram if "一" <= char <= "鿿") < 3:
                continue
            second = compact.find(gram, index + size)
            if second >= 0 and second - index <= size + 30:
                return "repeated_ngram", gram
    return None


def _stacked_de(text: str) -> str | None:
    """“的…的…的”叠句（短距离 3 个“的”）或“的的”。"""
    if "的的" in (text or ""):
        return "的的"
    match = re.search(r"的[^。！？；\n]{0,12}的[^。！？；\n]{0,12}的", text or "")
    return match.group(0) if match else None


def detect_sentence_anomalies(blocks: list[dict]) -> list[dict]:
    """返回需要重写的病句：{block_id, sentence, type, snippet}。"""
    out: list[dict] = []
    for block_id, text in _paragraphs(blocks):
        for sentence in _sentences(text):
            repeated = _repeated_ngram(sentence)
            if repeated:
                out.append(
                    {
                        "block_id": block_id,
                        "sentence": sentence,
                        "type": repeated[0],
                        "snippet": repeated[1],
                    }
                )
                continue
            stacked = _stacked_de(sentence)
            if stacked:
                out.append(
                    {
                        "block_id": block_id,
                        "sentence": sentence,
                        "type": "stacked_de",
                        "snippet": stacked,
                    }
                )
    return out


def apply_sentence_rewrites(blocks: list[dict], rewrites: list[dict]) -> tuple[int, list[dict]]:
    """把模型返回的改写信句替换回正文；只替换原句确实存在的，返回 (成功数, 拒绝项)。"""
    by_block = {str(block.get("id") or ""): block for block in blocks or [] if isinstance(block, dict)}
    applied = 0
    rejected: list[dict] = []
    for item in rewrites or []:
        if not isinstance(item, dict):
            continue
        block_id = str(item.get("block_id") or "")
        original = str(item.get("original") or "").strip()
        rewritten = str(item.get("rewritten") or "").strip()
        block = by_block.get(block_id)
        if block is None or not original or not rewritten:
            rejected.append({"block_id": block_id, "reason": "missing_block_or_text"})
            continue
        text = str(block.get("text") or "")
        if original not in text:
            rejected.append({"block_id": block_id, "reason": "original_not_found"})
            continue
        if detect_sentence_anomalies([{"id": block_id, "type": "paragraph", "text": rewritten}]):
            rejected.append({"block_id": block_id, "reason": "still_anomalous", "rewritten": rewritten})
            continue
        block["text"] = text.replace(original, rewritten, 1)
        applied += 1
    return applied, rejected


# D44/B2：中文叙述句中残留的英文 token（Hall 类命中）。
# 白名单显式维护：计量单位、通行缩写、法规/标准代号前缀。新增项只在此处追加，
# 不在正则里放宽——放宽会让检测失去判别力。
RESIDUAL_LATIN_WHITELIST = frozenset(
    {
        # 计量单位
        "MM", "CM", "DM", "M", "KM", "HM", "KG", "G", "MG", "T", "L", "ML",
        "M3", "M2", "M³", "M²", "HM2", "KM2", "KM²", "HA", "D", "H", "MIN", "S",
        "KW", "MW", "KWH", "KVA", "KV", "V", "A", "MA", "HZ", "DB", "DB(A)",
        "MPA", "KPA", "PA", "NTU", "MG/L", "MG/M3", "L/S", "M3/D", "T/D", "M/S",
        "R/MIN", "NTU", "PH", "COD", "BOD", "BOD5", "SS", "DO", "TN", "TP",
        "ORP", "MLSS", "SVI", "HRT", "SRT", "PM2.5", "PM10", "TDS",
        # 气体/化学/材料
        "CO2", "CO₂", "SO2", "NOX", "NO2", "CH4", "H2S", "CL", "NH3-N",
        "HDPE", "PVC", "PE", "PPR", "FRPP", "UPVC", "Q235B", "Q345B", "C25", "C30",
        # 通行业务缩写
        "GDP", "GNP", "CPI", "GEP", "AAAA", "AI", "GIS", "BIM", "RS", "GPS",
        "IOT", "ICT", "SCADA", "PLC", "DCS", "UPS", "EPS", "CCTV", "LED",
        "MBR", "A2O", "A2/O", "A/O", "AAO", "AO", "SBR", "MBBR", "UV", "RO", "NF", "UF",
        "DN", "PN", "ID", "URL", "URI", "API", "HTTP", "HTTPS", "WWW",
        "PDF", "DOCX", "XLSX", "TXT", "CSV", "JSON", "XML",
        "GB", "GBT", "JGJ", "CJJ", "SL", "HJ", "DB", "ISO", "IEC", "SAR",
        "DN500", "NO.", "VS", "ETC",
    }
)
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.\-·/][A-Za-z0-9]+)*")
# 标准/规范代号形态（GB/T 50014、JGJ 59、HJ 610、ISO 9001 等）一律放行。
_STANDARD_CODE_RE = re.compile(
    r"^(?:GB|GBZ|GBT|GBJ|JGJ|CJJ|CJ|SL|HJ|DL|QX|NY|LY|JTG|JTS|JT|SH|SY|YB|TB|CECS"
    r"|ISO|IEC|EN|DIN|ASTM|API)(?:/[A-Z])?(?:[\-.·/][A-Z0-9]+)*$"
)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
# 公路编号（G245 国道、S71 省道、X001 县道）是专名，不是残留外文；正文常与中文
# 混排（“G245 县城过境段改线”），不白名单会在真实导出的正文里大量误报。
_ROAD_CODE_RE = re.compile(r"^[GSX]\d{1,4}$")
# 已带中文括注的英文缩写（“BIM（建筑信息模型）”）视为已解释，不算残留。
_CJK_CHAR = re.compile(r"[一-鿿]")


def _residual_latin_tokens(text: str) -> list[str]:
    """返回中文叙述句中不在白名单里的拉丁词（按出现顺序去重）。

    只在“中文句子”里判：整句汉字不足 4 个（纯英文标题、参数行、URL）不判，
    避免误伤引用原文与外文资料名。
    """
    value = _URL_RE.sub(" ", str(text or ""))
    tokens: list[str] = []
    for sentence in re.split(r"[。！？；;\n]", value):
        if len(_CJK_CHAR.findall(sentence)) < 4:
            continue
        for match in _LATIN_TOKEN_RE.finditer(sentence):
            token = match.group(0)
            upper = token.upper().rstrip(".")
            if not upper or upper in RESIDUAL_LATIN_WHITELIST or len(upper) < 2:
                continue
            if _STANDARD_CODE_RE.match(upper):
                continue
            if _ROAD_CODE_RE.match(upper):
                continue
            if token not in tokens:
                tokens.append(token)
    return tokens


def lint_blocks(blocks: list[dict]) -> list[dict]:
    """返回文风 issue 列表（severity=minor）。"""
    issues: list[dict] = []
    for block_id, text in _paragraphs(blocks):
        hits = _meta_narrative(text)
        if hits:
            issues.append(
                {
                    "code": "STYLE_META_NARRATIVE",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": f"正文出现元叙述/自证句式：{'、'.join(hits)}；首句应直接进入实质内容。",
                    "detail": {"patterns": hits, "rule_source": "style_lint"},
                }
            )
        placeholders = [p for p in PLACEHOLDER_PATTERNS if p in text]
        if placeholders:
            issues.append(
                {
                    "code": "STYLE_PLACEHOLDER_IN_TEXT",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": (
                        f"正文段落出现占位符 {'、'.join(placeholders)}；"
                        "占位符只允许出现在待确认事项清单，正文应改为“按招标文件载明（见待确认事项）”或省略。"
                    ),
                    "detail": {"placeholders": placeholders, "rule_source": "style_lint"},
                }
            )
        defensive = detect_defensive_statements([{"id": block_id, "type": "paragraph", "text": text}])
        if defensive:
            patterns = []
            for hit in defensive:
                for name in hit["patterns"]:
                    if name not in patterns:
                        patterns.append(name)
            issues.append(
                {
                    "code": "STYLE_DEFENSIVE",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": (
                        f"正文出现防御性/免责性表述：{'、'.join(patterns)}；"
                        "请区分冗余套话与必要技术条件，审阅后改写；保留数字、合同边界与实质限定。"
                    ),
                    "detail": {
                        "patterns": patterns,
                        "sentences": [hit["sentence"][:200] for hit in defensive[:3]],
                        "rule_source": "style_lint",
                    },
                }
            )
        if _is_list_dump(text):
            issues.append(
                {
                    "code": "STYLE_LIST_DUMP",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": "正文段落呈清单式罗列（≥3 个名词短语以顿号/分号连接且无动词），应改写为叙述。",
                    "detail": {"rule_source": "style_lint"},
                }
            )
        latin = _residual_latin_tokens(text)
        if latin:
            issues.append(
                {
                    "code": "STYLE_RESIDUAL_LATIN",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": (
                        f"正文中文叙述中残留英文词：{'、'.join(latin[:5])}；"
                        "请改为中文表述，确需保留的计量单位/通行缩写应加中文括注。"
                    ),
                    "detail": {
                        "tokens": latin[:10],
                        "occurrences": [{"block_id": block_id, "token": token} for token in latin[:10]],
                        "rule_source": "style_lint",
                    },
                }
            )
        long_sentences = _long_sentences(text)
        if long_sentences:
            issues.append(
                {
                    "code": "STYLE_LONG_SENTENCE",
                    "severity": "minor",
                    "block_id": block_id,
                    "message": (
                        f"正文存在 {len(long_sentences)} 个超过 {MAX_SENTENCE_CHARS} 字且无标点断句的长句，"
                        "请拆分。"
                    ),
                    "detail": {
                        "count": len(long_sentences),
                        "sample": long_sentences[0][:80],
                        "rule_source": "style_lint",
                    },
                }
            )
        anomalies = detect_sentence_anomalies([{"id": block_id, "type": "paragraph", "text": text}])
        if anomalies:
            issues.append(
                {
                    "code": "SENTENCE_ANOMALY",
                    "severity": "minor",
                    "block_id": block_id,
                    "status": "found",
                    "message": (
                        f"正文存在病句（{'重复片段' if anomalies[0]['type'] == 'repeated_ngram' else '叠句'}）："
                        f"“{anomalies[0]['snippet'][:60]}”，已触发单句重写。"
                    ),
                    "detail": {
                        "type": anomalies[0]["type"],
                        "snippet": anomalies[0]["snippet"],
                        "sentence": anomalies[0]["sentence"][:200],
                        "rule_source": "style_lint",
                    },
                }
            )
    # 表格/列表中的防御性表述同样计入（正文以单元为准）。
    for block in blocks or []:
        if not isinstance(block, dict) or block.get("type") not in ("list", "table"):
            continue
        hits = detect_defensive_statements([block])
        if not hits:
            continue
        patterns = []
        for hit in hits:
            for name in hit["patterns"]:
                if name not in patterns:
                    patterns.append(name)
        issues.append(
            {
                "code": "STYLE_DEFENSIVE",
                "severity": "minor",
                "block_id": str(block.get("id") or ""),
                "message": (
                    f"表格/列表出现防御性/免责性表述：{'、'.join(patterns)}；"
                    "请审阅括注是否承载技术条件或数量差异，保留数字与实质限定后再改写。"
                ),
                "detail": {
                    "patterns": patterns,
                    "sentences": [hit["sentence"][:200] for hit in hits[:3]],
                    "rule_source": "style_lint",
                },
            }
        )
    return issues

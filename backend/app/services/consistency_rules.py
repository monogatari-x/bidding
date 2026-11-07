"""D17：数值一致性确定性规则（总量 vs 分量，不调 LLM）。

规则来源：F04 / 验收案例 T02、T03。
- 同类同单位事实组内部做“总量 vs 分量求和”比较；
- 相对差 ≤0.5% **或** 绝对差在总量末位精度内（如 14.07 的 0.005km）→ rounding_note；
- 超出容差 → conflict（保留双值双来源，绝不自动凑平、绝不改数）；
- 生成侧消费：把冲突清单/舍入说明注入提示词，并在生成后检查正文是否把冲突写成“一致”。

事实约定（通用，不绑定具体项目）：
- ``conditions.total is True`` 或 object_label 含“总/合计/全段/全长” → 总量；
- ``conditions.segment`` 存在（如 "1"/"2"）或 object_label 含“段” → 分量；
- 同一 metric（key 归一化）且单位相同的事实才同组比较。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation, getcontext

# 通用规模/范围指标归一化（中英文同义写法 → 稳定 metric key）
METRIC_ALIASES = (
    ("river_length", ("治理河长", "河道长度", "治理长度", "河长", "river_length")),
    ("dredging_length", ("疏浚长度", "疏浚平整河道", "疏浚", "dredging_length")),
    ("embankment_length", ("新建堤防", "堤防长度", "堤防", "embankment_length")),
    ("foundation_reinforcement", ("基础加固", "foundation_reinforcement")),
    ("bank_protection", ("护岸长度", "护岸", "bank_protection")),
    ("lot_count", ("标段数", "标段", "lot_count")),
    ("service_duration", ("服务期限", "工期", "service_duration")),
)

TOTAL_MARKERS = ("总量", "总长", "合计", "全段", "全长", "总规模", "total")
SEGMENT_MARKERS = ("分段", "段)", "第1段", "第2段", "第3段", "segment")

# 冲突被“正确呈现”的标注词；含这些词的句子不判为“未标注冲突”
CONFLICT_ANNOTATIONS = (
    "冲突",
    "不一致",
    "不相符",
    "不符",
    "差异",
    "相差",
    "偏差",
    "两种口径",
    "两套口径",
    "双口径",
    "以澄清为准",
    "待澄清",
    "需澄清",
    "以招标人澄清",
    "提请澄清",
    "复核",
)
ASSERT_EQUAL_WORDS = ("一致", "吻合", "相符", "等于", "恰好相等", "完全一致")

_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")


def _decimal(value) -> Decimal | None:
    if value in (None, ""):
        return None
    text = str(value).strip().replace(",", "").replace("，", "")
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None


def normalize_number(token: str) -> str:
    """数值归一化：去尾零、去前导零（保留 0.x），用于文本中数值匹配。"""
    text = str(token or "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    if text.startswith("0") and len(text) > 1 and text[1] != ".":
        text = text.lstrip("0") or "0"
    return text


def numbers_in(text: str) -> set[str]:
    return {normalize_number(tok) for tok in _NUMBER_RE.findall(str(text or ""))}


def decimal_places(value) -> int:
    text = str(value or "").strip().replace(",", "")
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def metric_key(key: str | None, object_label: str | None = None) -> str:
    """把中英文事实 key / 对象名归一到稳定 metric；未识别时返回原 key。"""
    raw = f"{key or ''} {object_label or ''}".lower()
    for metric, aliases in METRIC_ALIASES:
        for alias in aliases:
            if alias.lower() in raw:
                return metric
    return re.sub(r"\s+", "_", (key or "").strip().lower()) or "unknown"


def fact_role(fact: dict) -> str:
    """返回 total / component / unknown。"""
    conditions = fact.get("conditions") or {}
    if conditions.get("total") is True:
        return "total"
    if conditions.get("total") is False or conditions.get("segment") not in (None, ""):
        return "component"
    label = str(fact.get("object_label") or "")
    if any(marker in label for marker in TOTAL_MARKERS):
        return "total"
    if "段" in label or any(marker in label for marker in SEGMENT_MARKERS):
        return "component"
    return "unknown"


def _facts_as_dicts(facts) -> list[dict]:
    out = []
    for fact in facts or []:
        if isinstance(fact, dict):
            out.append(fact)
            continue
        out.append(
            {
                "id": str(getattr(fact, "id", "")),
                "key": getattr(fact, "key", ""),
                "object_label": getattr(fact, "object_label", ""),
                "value": getattr(fact, "value", None),
                "unit": getattr(fact, "unit", None),
                "value_type": getattr(fact, "value_type", ""),
                "conditions": getattr(fact, "conditions", None) or {},
                "source_ids": list(getattr(fact, "source_ids", None) or []),
                "status": getattr(fact, "status", ""),
            }
        )
    return out


def check_numeric_consistency(facts, *, relative_tolerance: float = 0.005) -> list[dict]:
    """对事实集合做总量 vs 分量一致性检查，返回结果列表（纯函数，不写库）。"""
    rows = _facts_as_dicts(facts)
    groups: dict[tuple[str, str], list[dict]] = {}
    for row in rows:
        value = _decimal(row.get("value"))
        if value is None:
            continue
        unit = str(row.get("unit") or "").strip()
        metric = metric_key(row.get("key"), row.get("object_label"))
        role = fact_role(row)
        if role == "unknown":
            continue
        row["_decimal"] = value
        row["_role"] = role
        row["_metric"] = metric
        groups.setdefault((metric, unit), []).append(row)

    results: list[dict] = []
    for (metric, unit), items in groups.items():
        totals = [row for row in items if row["_role"] == "total"]
        components = [row for row in items if row["_role"] == "component"]
        if not totals or len(components) < 2:
            continue
        # 同组多个总量时逐个与分量比较；分量集合不变
        for total in totals:
            total_value = total["_decimal"]
            component_sum = sum((row["_decimal"] for row in components), Decimal("0"))
            if total_value == 0 and component_sum == 0:
                continue
            diff = abs(total_value - component_sum)
            base = abs(total_value) or abs(component_sum) or Decimal("1")
            relative = float(diff / base)
            tolerance = Decimal(str(relative_tolerance))
            last_digit = (
                Decimal("0.5") * (Decimal("10") ** (-decimal_places(total.get("value"))))
                if decimal_places(total.get("value"))
                else Decimal("0.5")
            )
            if diff == 0:
                status = "consistent"
            elif diff <= last_digit:
                status = "rounding"
            else:
                status = "conflict"
            components_sorted = sorted(
                components,
                key=lambda row: str((row.get("conditions") or {}).get("segment") or ""),
            )
            result = {
                "metric": metric,
                "key": total.get("key"),
                "object_label": total.get("object_label"),
                "unit": unit,
                "status": status,
                "total": _side(total),
                "components": [_side(row) for row in components_sorted],
                "sum": _fmt(component_sum),
                "diff": _fmt(diff),
                "relative_diff": round(relative, 6),
                "last_digit_tolerance": _fmt(last_digit),
                "relative_tolerance": relative_tolerance,
                "derivation": {
                    "arithmetic": "Decimal",
                    "decimal_context_precision": getcontext().prec,
                    "quantity_rounding": "no rounding to source quantity precision",
                    "operand_fact_ids": [total.get('id')] + [r.get('id') for r in components_sorted],
                    "operand_decimal_places": {str(r.get('id')): decimal_places(r.get('value'))
                                               for r in [total, *components_sorted]},
                    "sum_expression": ' + '.join(str(r.get('value')) for r in components_sorted),
                    "difference_expression": f"abs({total.get('value')} - ({' + '.join(str(r.get('value')) for r in components_sorted)}))",
                    "unit": unit,
                    "relative_diff_display_precision": 6,
                    "use": "comparison only; does not replace tender value or approve conflict",
                },
            }
            result["message"] = _message(result)
            results.append(result)
    results.sort(key=lambda item: (0 if item["status"] == "conflict" else 1, item["metric"]))
    return results


def _side(row: dict) -> dict:
    conditions = row.get("conditions") or {}
    return {
        "fact_id": row.get("id"),
        "value": row.get("value"),
        "unit": row.get("unit"),
        "object_label": row.get("object_label"),
        "segment": conditions.get("segment"),
        "segment_name": conditions.get("segment_name"),
        "source_ids": list(row.get("source_ids") or []),
        "status": row.get("status"),
    }


def _fmt(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def _message(result: dict) -> str:
    label = result.get("object_label") or result["metric"]
    unit = result.get("unit") or ""
    components = result["components"]
    parts = " + ".join(f"{item['value']}{unit}" for item in components)
    if result["status"] == "conflict":
        return (
            f"{label}：总量 {result['total']['value']}{unit} 与分段合计 {components[0]['value']}"
            f"…={result['sum']}{unit} 相差 {result['diff']}{unit}"
            f"（相对 {result['relative_diff'] * 100:.2f}%），按实质冲突处理；"
            "保留两种原文口径与来源，以澄清为准。"
        )
    if result["status"] == "rounding":
        return (
            f"{label}：总量 {result['total']['value']}{unit} 与分段合计 {parts}"
            f"={result['sum']}{unit} 相差 {result['diff']}{unit}，"
            f"在末位精度（{result['last_digit_tolerance']}{unit}）内，按精度舍入提示处理。"
        )
    return f"{label}：总量 {result['total']['value']}{unit} 与分段合计 {result['sum']}{unit} 一致。"


def _claims_equal(text: str) -> bool:
    """判断句子是否在声称“一致/吻合”，排除“不一致/尚未一致”等否定表述。"""
    # Correct component arithmetic is not a claim that the conflicting total
    # agrees. Only mask a verified addition; other equality assertions stay live.
    addition = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(?:km|千米|公里)?\s*(?:加|\+|＋)\s*'
                          r'(\d+(?:\.\d+)?)\s*(?:km|千米|公里)?\s*等于\s*(\d+(?:\.\d+)?)(?![\d.])')
    def arithmetic(match):
        left, right, result = (Decimal(v) for v in match.groups())
        return match.group().replace('等于', '合计为') if left + right == result else match.group()
    text = addition.sub(arithmetic, text)
    for word in ASSERT_EQUAL_WORDS:
        start = 0
        while True:
            index = text.find(word, start)
            if index < 0:
                break
            prefix = text[max(0, index - 3) : index]
            if not any(neg in prefix for neg in ("不", "未", "无", "非", "并不")):
                return True
            start = index + len(word)
    return False


def conflicts(results: list[dict]) -> list[dict]:
    return [item for item in results if item.get("status") == "conflict"]


def roundings(results: list[dict]) -> list[dict]:
    return [item for item in results if item.get("status") == "rounding"]


def attach_adopted_bases(results: list[dict], facts, *, as_of=None) -> list[dict]:
    """人工采用基准与算术结果分开保存；只绑定本次时点和原操作数修订。"""
    from copy import deepcopy
    copied = deepcopy(results)
    for fact in facts:
        if (getattr(fact, 'key', None) != 'numeric_basis_adoption'
                or getattr(fact, 'status', None) != 'confirmed'
                or not getattr(fact, 'confirmation_id', None)):
            continue
        conditions = fact.conditions or {}
        if not as_of or conditions.get('valid_replay_as_of') != as_of:
            continue
        for item in copied:
            if (item['metric'] != conditions.get('metric')
                    or str(item['total']['fact_id']) != conditions.get('total_fact_id')
                    or {str(x['fact_id']) for x in item['components']} != set(conditions.get('component_fact_ids') or [])
                    or conditions.get('adopted_total') not in (item['total']['value'], item['sum'])):
                continue
            item['adopted_basis'] = {'fact_id': str(fact.id), 'statement': fact.value,
                'source_ids': list(fact.source_ids or []), 'adopted_total': conditions['adopted_total'],
                'historical_replay_only': True, 'arithmetic_conflict_resolved': False}
    return copied


def prompt_section(results: list[dict]) -> str:
    """生成提示词中的“已知冲突清单 / 舍入说明”块（无内容时返回空串）。"""
    conflict_items = conflicts(results)
    rounding_items = roundings(results)
    if not conflict_items and not rounding_items:
        return ""
    lines = ["【数值一致性清单（服务端确定性计算）】"]
    if conflict_items:
        lines.append("已知冲突清单（硬约束）：保留原始两种口径与差异；已有人工采用决定的按该决定组织正文，未决项如实并列两种口径并写明相差数值：")
        for item in conflict_items:
            total = item["total"]
            parts = " + ".join(
                f"{c['value']}{item['unit']}" for c in item["components"]
            )
            lines.append(
                f"- {item['object_label'] or item['metric']}：原文总口径 {total['value']}{item['unit']}；"
                f"分段口径 {parts} = {item['sum']}{item['unit']}；"
                f"相差 {item['diff']}{item['unit']}（相对 {item['relative_diff'] * 100:.2f}%）。"
            )
            adopted = item.get('adopted_basis')
            if adopted:
                lines.append(f"  已确认采用决定（fact_id={adopted['fact_id']}）：{adopted['statement']}。"
                             '这只确定本次历史回放采用基准，不消除算术冲突，不代表发包人正式澄清。')
        lines.append(
            "没有采用决定的冲突仍须并列两种口径并如实写明相差数值；有决定的不得反复当作未决事项。"
            "禁止写“一致/吻合/相符”，禁止自行改数或只写一种口径；"
            "不得写“以澄清为准/最终以…为准/须结合招标文件确认/不以任一口径替代”等防御性套话。"
        )
    if rounding_items:
        lines.append("舍入说明（提示级）：以下总量与分段合计的差异在末位精度内，可直接按总量口径书写：")
        for item in rounding_items:
            parts = " + ".join(f"{c['value']}{item['unit']}" for c in item["components"])
            lines.append(
                f"- {item['object_label'] or item['metric']}：{item['total']['value']}{item['unit']} "
                f"vs {parts} = {item['sum']}{item['unit']}，差 {item['diff']}{item['unit']}；"
                "正文只写总量口径，不写“系末位精度舍入所致”等解释。"
            )
    return "\n".join(lines)


def apply_results_to_facts(facts, results: list[dict]) -> list[dict]:
    """把检查结果写回事实对象（仅内存，由调用方 commit）。

    - conflict：总量事实 status='conflict'，conditions.consistency 与 conditions.conflicts 保留双值双来源；
    - rounding / consistent：conditions.consistency 记录算式，不改 value、不覆盖旧值。
    返回实际发生修改的事实 ID 列表（字符串）。
    """
    by_id = {str(getattr(fact, "id", "")): fact for fact in facts or [] if not isinstance(fact, dict)}
    changed: list[str] = []
    for item in results:
        total_id = str(item["total"].get("fact_id") or "")
        total = by_id.get(total_id)
        if total is None:
            continue
        conditions = dict(total.conditions or {})
        if item["status"] == "conflict":
            conflicts_payload = conditions.get("conflicts")
            conflicts_payload = list(conflicts_payload) if isinstance(conflicts_payload, list) else []
            for comp in item["components"]:
                entry = {
                    "value": f"{comp['value']}{item['unit'] or ''}",
                    "source_refs": list(comp.get("source_ids") or []),
                    "fact_id": comp.get("fact_id"),
                    "segment": comp.get("segment"),
                    "object_label": comp.get("object_label"),
                }
                if entry not in conflicts_payload:
                    conflicts_payload.append(entry)
            conditions["conflicts"] = conflicts_payload
            total.status = "conflict"
        conditions["consistency"] = {
            "status": item["status"],
            "metric": item["metric"],
            "unit": item["unit"],
            "sum": item["sum"],
            "diff": item["diff"],
            "relative_diff": item["relative_diff"],
            "message": item["message"],
            "component_fact_ids": [c.get("fact_id") for c in item["components"]],
        }
        total.conditions = conditions
        changed.append(total_id)
    return changed


# 冲突披露：只认实质差异/澄清类表述；“复核”等泛词不能单独充当披露。
CONFLICT_STRONG_MARKERS = (
    "冲突", "不一致", "不相符", "不符", "两种口径", "两套口径", "双口径",
    "以澄清为准", "待澄清", "需澄清", "以招标人澄清", "提请澄清",
)
CONFLICT_DISCLOSURE_MARKERS = CONFLICT_STRONG_MARKERS + ("差异", "相差", "偏差")
ROUNDING_MARKERS = ("舍入", "精度", "末位")


def _claims_rounding(text: str) -> bool:
    """识别将差异解释成舍入的断言，保留“并非/不能解释为”等否定表述。"""
    for clause in re.split(r"[，,：:]", text):
        if "舍入" not in clause and not re.search(
            r"(?:差异|偏差|误差|归因|解释|所致|造成|导致|范围内)", clause
        ):
            continue
        for match in re.finditer(r"舍入|精度|末位", clause):
            prefix = clause[:match.start()]
            if not re.search(
                r"(?:并非|不是|不属于|不属|不能|不可|不得|不应|超出|超过|不在|并不|非).{0,10}$",
                prefix,
            ):
                return True
    return False


def _paragraphs(text: str) -> list[str]:
    """按空行分段落；表格/列表的逐行记录按行作为独立单元，避免跨行串读。"""
    out: list[str] = []
    for chunk in re.split(r"\n\s*\n", str(text or "")):
        lines = [line.strip() for line in chunk.split("\n") if line.strip()]
        if len(lines) <= 1:
            if chunk.strip():
                out.append(chunk.strip())
        else:
            out.extend(lines)
    return out


def _sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"[。；;！!？?]", str(text or "")) if part.strip()]


def _metric_tokens(item: dict) -> set[str]:
    label = str(item.get("object_label") or "")
    cleaned = re.sub(r"[（(].*?[)）]", "", label)
    tokens = {label, cleaned}
    for suffix in ("总长", "总量", "长度", "规模"):
        if cleaned.endswith(suffix) and len(cleaned) > len(suffix) + 1:
            tokens.add(cleaned[: -len(suffix)])
    for metric, aliases in METRIC_ALIASES:
        if metric == item.get("metric"):
            tokens.update(alias for alias in aliases if len(alias) >= 2)
    return {re.sub(r"[\s，,。；;：:、（）()]", "", tok) for tok in tokens if len(tok) >= 2}


def _sentence_discloses(
    sentence: str,
    involved: set[str],
    operand_values: set[str],
    sum_value: str,
    diff_value: str,
) -> bool:
    nums = numbers_in(sentence)
    if not nums & involved or _claims_equal(sentence):
        return False
    strong = any(word in sentence for word in CONFLICT_STRONG_MARKERS)
    # 澄清措辞不能抵消同一句中错误的舍入解释。
    if _claims_rounding(sentence):
        return False
    has_marker = any(word in sentence for word in CONFLICT_DISCLOSURE_MARKERS)
    has_sum_or_diff = bool(sum_value and sum_value in nums) or bool(
        diff_value and diff_value in nums
    )
    if has_sum_or_diff and has_marker:
        return True
    # 未写合计/差值时，至少要把总口径与分段口径并列并明确承认差异/冲突；
    # 只并列数值、不说明差异的（如单纯引用规模）仍不算披露。
    return has_marker and operand_values <= nums and (
        strong or any(word in sentence for word in ("总分", "分段合计", "分项合计"))
        or bool(re.search(r"合计.{0,4}总(?:量|口径|规模|长)|总(?:量|口径|规模|长).{0,4}合计", sentence))
    )


def _paragraph_discloses(
    paragraph: str,
    item: dict,
    involved: set[str],
    operand_values: set[str],
    sum_value: str,
    diff_value: str,
) -> bool:
    nums = numbers_in(paragraph)
    if not nums & involved:
        return False
    # 绑定本组指标：出现对象/指标名，或同段并列至少两个本组操作数。
    bound = any(token in paragraph for token in _metric_tokens(item)) or len(
        nums & operand_values
    ) >= 2
    if not bound:
        return False
    return any(
        _sentence_discloses(sentence, involved, operand_values, sum_value, diff_value)
        for sentence in _sentences(paragraph)
    )


def detect_unmarked_conflicts(block_texts: list[tuple[str, str]], results: list[dict]) -> list[dict]:
    """生成后检查：正文出现冲突组数值但未带冲突标注 → CONFLICT_VALUE_UNMARKED。

    披露判定以段落（而非单句）为范围：跨句写出总量、分段、合计、差值及采用口径
    也算完整披露。但合计/差值必须与本组指标同段绑定，不能用别的指标或很远段落
    的“复核/澄清”字样冒充。``block_texts`` 为 [(block_id, text), ...]。
    """
    conflict_items = conflicts(results)
    if not conflict_items:
        return []
    issues: list[dict] = []
    paragraphs = [(block_id, _paragraphs(text)) for block_id, text in block_texts]

    for item in conflict_items:
        total_value = normalize_number(item["total"].get("value") or "")
        comp_values = {normalize_number(c.get("value") or "") for c in item["components"]}
        sum_value = normalize_number(item.get("sum") or "")
        diff_value = normalize_number(item.get("diff") or "")
        operand_values = ({total_value} | comp_values) - {""}
        involved = (operand_values | {sum_value, diff_value}) - {""}

        disclosures = [
            (index, paragraph)
            for index, (_, units) in enumerate(paragraphs)
            for paragraph in units
            if _paragraph_discloses(
                paragraph, item, involved, operand_values, sum_value, diff_value
            )
        ]
        chapter_annotated = bool(disclosures)

        for index, (block_id, units) in enumerate(paragraphs):
            if not units:
                continue
            equal_hit: set[str] | None = None
            pair_hit: set[str] | None = None
            rounding_hit: set[str] | None = None
            any_hit: set[str] = set()
            for paragraph in units:
                nums = numbers_in(paragraph)
                hit = nums & involved
                if not hit:
                    continue
                any_hit |= hit
                previous_nums: set[str] = set()
                for sentence in _sentences(paragraph):
                    sentence_nums = numbers_in(sentence)
                    names_other_metric = not any(
                        token in sentence for token in _metric_tokens(item)
                    ) and any(
                        metric != item.get("metric")
                        and any(alias in sentence for alias in aliases if len(alias) >= 2)
                        for metric, aliases in METRIC_ALIASES
                    )
                    inherited = not sentence_nums and not names_other_metric and bool(
                        previous_nums & involved
                    )
                    if (sentence_nums & involved or inherited) and _claims_rounding(sentence):
                        rounding_hit = hit
                    if sentence_nums & involved and _claims_equal(sentence):
                        equal_hit = sentence_nums & involved
                        break
                    previous_nums = sentence_nums
                has_sum_or_diff = bool(sum_value and sum_value in nums) or bool(
                    diff_value and diff_value in nums
                )
                has_total_and_component = bool(total_value and total_value in nums) and bool(
                    nums & comp_values
                )
                if has_sum_or_diff or has_total_and_component:
                    pair_hit = pair_hit or hit
                if equal_hit:
                    break
            if equal_hit:
                reason, hit = "正文声称一致", equal_hit
            elif rounding_hit:
                reason, hit = "正文把实质冲突表述为舍入/精度差异", rounding_hit
            elif pair_hit and not any(abs(owner - index) <= 1 for owner, _ in disclosures):
                # 同块或紧邻块有完整披露才算数；很远的另一段不能替本块背书。
                reason = "正文未标注冲突口径"
                hit = pair_hit
            elif not chapter_annotated and any_hit:
                reason, hit = "正文未标注冲突口径", any_hit
            else:
                continue
            issues.append(
                {
                    "code": "CONFLICT_VALUE_UNMARKED",
                    "severity": "blocker",
                    "block_id": block_id,
                    "status": "found",
                    "message": (
                        f"{reason}：{item['object_label'] or item['metric']} 存在"
                        f" {item['total']['value']}{item['unit']} 与分段合计 {item['sum']}{item['unit']}"
                        f"（差 {item['diff']}{item['unit']}）的实质冲突，"
                        "须准确呈现总量、分段合计、差值及已确认的采用办法；"
                        "尚未确认的事项列入待核清单，禁止将实质差异写成一致或舍入。"
                    ),
                    "detail": {
                        "metric": item["metric"],
                        "numbers": sorted(hit),
                        "total": item["total"],
                        "components": item["components"],
                        "sum": item["sum"],
                        "diff": item["diff"],
                        "rule_source": "consistency_rules",
                    },
                }
            )
            break
    return issues

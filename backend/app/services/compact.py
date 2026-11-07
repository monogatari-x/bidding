"""要求/事实“精简视图”（D6）——可解释的合并，绝不自动确认。

规则（对应 D6 任务书 §2）：
1. 近似重复合并：同类别内归一化文本相似度 ≥ 0.92（difflib.SequenceMatcher），
   保留信息最全（归一化文本最长、有分值/解释优先）的一条为主条，其余进 merged_ids；
2. 碎片过滤：归一化后长度 < 8、纯页码/符号、页眉页脚样式的条目进 ignored_ids，
   默认不显示（已确认的条目不隐藏，避免藏掉人工结论）；
3. 评分父子折叠：scoring 类中分值 ≥ 20 的顶层项为主条；同类别内文本前缀与主条
   （归一化后前 4 字）相同的子项挂 child_ids，默认折叠、展开可见；
4. 其余按类别分组。

不改变任何条目状态，不写库；所有被合并/忽略的条目 ID 都返回，前端可展开核对。
POC 没有章节结构字段，父子折叠只按文本前缀，宁可少合并也不误合并。
"""
import difflib
import re
import unicodedata
from decimal import Decimal, InvalidOperation

CATEGORY_ORDER = [
    "rejection",
    "eligibility",
    "scoring",
    "service",
    "deliverable",
    "schedule",
    "format",
    "personnel",
    "other",
]

_KEEP_RE = re.compile(r"[㐀-䶿一-鿿A-Za-z0-9]")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?")
_PAGE_ONLY_RE = re.compile(r"^[\s\-—–_·.。、,，:：()（）\[\]【】第页pP0-9]{1,12}$")
_PAGE_HEADER_RE = re.compile(
    r"^(第\s*\d+\s*页(\s*[/，,]?\s*共\s*\d+\s*页)?|[-—–]\s*\d+\s*[-—–]|page\s*\d+(\s*of\s*\d+)?)$",
    re.IGNORECASE,
)
SIMILARITY_THRESHOLD = 0.92
SCORING_PARENT_MIN_SCORE = 20.0
PREFIX_CHARS = 4


def normalize(text: str | None) -> str:
    """去空白/标点、全角转半角、英文小写；只保留汉字/字母/数字。"""
    if not text:
        return ""
    normalized = unicodedata.normalize("NFKC", text)
    return "".join(_KEEP_RE.findall(normalized)).lower()


def is_fragment(text: str | None) -> bool:
    """碎片判定：太短、纯页码/符号、页眉页脚。"""
    norm = normalize(text)
    if len(norm) < 8:
        return True
    raw = (text or "").strip()
    if _PAGE_ONLY_RE.match(raw) or _PAGE_HEADER_RE.match(raw):
        return True
    return False


def _score_value(score: str | None) -> float:
    if not score:
        return 0.0
    try:
        return float(Decimal(str(score)))
    except (InvalidOperation, ValueError):
        return 0.0


def _info_key(item: dict) -> tuple:
    """信息量排序：归一化文本越长越“全”，其次有分值、有解释、硬性。"""
    return (
        len(normalize(item.get("quote"))),
        1 if item.get("score") else 0,
        len(item.get("interpretation") or ""),
        1 if item.get("mandatory") else 0,
    )


def _ratio(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _numbers(text: str) -> set[str]:
    """文本中的数字集合（金额/工期/条款号）。数字不同的一律不合并。"""
    return set(_NUM_RE.findall(unicodedata.normalize("NFKC", text or "")))


def _group_of_category(items: list) -> list[dict]:
    """同类别内做近似重复合并，返回若干 {main, merged, norm, children}。"""
    ordered = sorted(items, key=_info_key, reverse=True)
    groups: list[dict] = []
    for item in ordered:
        norm = normalize(item.get("quote"))
        nums = _numbers(item.get("quote"))
        target = None
        for group in groups:
            # 相似度高但数字不同（如 3.5.1/3.5.2、50000/80000）视为不同要求，绝不合并
            if nums != group["nums"]:
                continue
            if _ratio(norm, group["norm"]) >= SIMILARITY_THRESHOLD:
                target = group
                break
        if target is None:
            groups.append(
                {"main": item, "norm": norm, "nums": nums, "merged": [], "children": []}
            )
        else:
            target["merged"].append(item)
    return groups


def _fold_scoring_children(groups: list[dict]) -> list[dict]:
    """评分父子折叠：分值≥20 为主条，同前缀子项挂到主条下面。"""
    parents = [
        g for g in groups if _score_value(g["main"].get("score")) >= SCORING_PARENT_MIN_SCORE
    ]
    if not parents:
        return groups
    parent_ids = {id(p) for p in parents}
    kept = []
    for group in groups:
        if id(group) in parent_ids:
            kept.append(group)
            continue
        norm = group["norm"]
        target = None
        # 前缀越长的父项优先（更具体的章节名优先）
        for parent in sorted(parents, key=lambda p: len(p["norm"]), reverse=True):
            prefix = parent["norm"][:PREFIX_CHARS]
            if len(prefix) >= PREFIX_CHARS and norm.startswith(prefix) and norm != parent["norm"]:
                target = parent
                break
        if target is None:
            kept.append(group)
        else:
            target["children"].append(group["main"])
            target["children"].extend(group["merged"])
    return kept


def compact_requirements(items: list) -> dict:
    """输入已转成 dict 的 RequirementOut 列表，返回精简视图。"""
    raw = len(items)
    ignored: list[dict] = []
    active: list[dict] = []
    for item in items:
        # 已确认条目永不隐藏：人工结论比“视觉降噪”重要
        if item["status"] == "candidate" and is_fragment(item.get("quote")):
            ignored.append(item)
        else:
            active.append(item)

    by_category: dict[str, list[dict]] = {}
    for item in active:
        by_category.setdefault(item["category"], []).append(item)

    ordered_categories = [c for c in CATEGORY_ORDER if c in by_category]
    ordered_categories += sorted(c for c in by_category if c not in CATEGORY_ORDER)

    groups: list[dict] = []
    for category in ordered_categories:
        merged_groups = _group_of_category(by_category[category])
        if category == "scoring":
            merged_groups = _fold_scoring_children(merged_groups)
        for group in merged_groups:
            main = group["main"]
            merged_ids = [m["id"] for m in group["merged"]]
            child_ids = [c["id"] for c in group["children"]]
            groups.append(
                {
                    "category": category,
                    "main": main,
                    "merged_ids": merged_ids,
                    "child_ids": child_ids,
                    "count": 1 + len(merged_ids) + len(child_ids),
                }
            )

    cat_index = {c: i for i, c in enumerate(ordered_categories)}
    groups.sort(
        key=lambda g: (
            cat_index.get(g["category"], 99),
            (g["main"].get("source_pages") or [10**6])[0],
            -g["count"],
        )
    )

    return {
        "summary": {
            "raw": raw,
            "canonical": len(groups),
            "ignored": len(ignored),
            "merged": sum(len(g["merged_ids"]) + len(g["child_ids"]) for g in groups),
        },
        "groups": groups,
        "ignored_ids": [i["id"] for i in ignored],
        "items": items,
    }


def compact_facts(items: list) -> dict:
    """事实按 key 分组：同 key 只一条主条，值不同则标冲突（都保留可展开）。"""
    by_key: dict[str, list[dict]] = {}
    for item in items:
        by_key.setdefault(item["key"], []).append(item)

    groups = []
    conflicts = 0
    for key, rows in by_key.items():
        # 主条优先：已确认 > 有值 > 有来源页
        ordered = sorted(
            rows,
            key=lambda f: (
                1 if f["status"] == "confirmed" else 0,
                1 if f["status"] == "conflict" else 0,
                1 if f.get("value") not in (None, "") else 0,
                1 if f.get("source_pages") else 0,
                len(f.get("value") or ""),
            ),
            reverse=True,
        )
        values = {f"{f.get('value') or ''}|{f.get('unit') or ''}" for f in rows}
        conflict_detail = []
        for f in rows:
            conditions = f.get("conditions") or {}
            for item in conditions.get("conflicts") or []:
                if isinstance(item, dict) and item.get("value"):
                    conflict_detail.append(
                        {
                            "value": item.get("value"),
                            "source_refs": item.get("source_refs") or [],
                            "fact_id": item.get("fact_id"),
                            "segment": item.get("segment"),
                        }
                    )
        has_conflict = (
            len(values) > 1
            or conflict_detail != []
            or any(f.get("status") == "conflict" for f in rows)
        )
        if has_conflict:
            conflicts += 1
        gap_rows = [f for f in rows if f.get("status") == "gap"]
        groups.append(
            {
                "key": key,
                "main": ordered[0],
                "ids": [f["id"] for f in rows],
                "count": len(rows),
                "has_conflict": has_conflict,
                "conflict_values": conflict_detail,
                "has_gap": bool(gap_rows),
                "gap_detail": [
                    (f.get("conditions") or {}).get("detail") for f in gap_rows
                ],
                "values": sorted(values),
            }
        )

    return {
        "summary": {"raw": len(items), "groups": len(groups), "conflicts": conflicts},
        "groups": groups,
        "items": items,
    }

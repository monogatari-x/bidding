"""D17：服务范围锁定（F02 / 验收 T04）。

- 从事实中读取 ``service_stage_scope`` / ``contract_scope`` / ``service_duration``；
- 生成前把“合同范围锁定”硬约束注入提示词（不得添加未购买阶段）；
- 生成后确定性检查正文/标题是否出现 scope 外阶段词 → SCOPE_INFLATION（blocker）；
- 蓝图 key_points/role/bridge 同样受约束（生成后清洗越界要点）。

机制通用：阶段词来自固定行业词表，是否“越界”只取决于本项目 scope 事实，不绑定项目。
"""
from __future__ import annotations

import re

STAGE_KEYWORDS = (
    "预可行性研究",
    "可行性研究",
    "可研",
    "项目建议书",
    "初步设计",
    "招标设计",
    "施工图设计",
    "施工图",
)
EXCLUSION_MARKERS = ("不含", "不包括", "不包含", "不涉及", "无需", "不需要", "未包含", "未购买")
DEFAULT_STAGE_HELP = "可研、初步设计、招标设计、施工图设计"

_NORMALIZE_RE = re.compile(r"\s+")


def _normalize(text: str | None) -> str:
    return _NORMALIZE_RE.sub("", str(text or ""))


def scope_facts(facts) -> list[dict]:
    out = []
    for fact in facts or []:
        if isinstance(fact, dict):
            key = str(fact.get("key") or "")
            value = fact.get("value")
        else:
            key = str(getattr(fact, "key", "") or "")
            value = getattr(fact, "value", None)
        if key in ("service_stage_scope", "service_stage", "contract_scope", "service_duration"):
            out.append(
                {
                    "id": str(fact.get("id") if isinstance(fact, dict) else getattr(fact, "id", "")),
                    "key": key,
                    "value": value,
                    "unit": fact.get("unit") if isinstance(fact, dict) else getattr(fact, "unit", None),
                    "object_label": fact.get("object_label")
                    if isinstance(fact, dict)
                    else getattr(fact, "object_label", ""),
                }
            )
    return out


def allowed_stage_keywords(facts) -> set[str]:
    """scope 文本中明确包含的阶段词才是允许的（其余均为未购买阶段）。"""
    text = _normalize(" ".join(str(item.get("value") or "") for item in scope_facts(facts)))
    return {keyword for keyword in STAGE_KEYWORDS if keyword in text}


def scope_summary(facts) -> dict:
    items = scope_facts(facts)
    stage = next((item for item in items if item["key"] in ("service_stage_scope", "service_stage")), None)
    duration = next((item for item in items if item["key"] == "service_duration"), None)
    contract = next((item for item in items if item["key"] == "contract_scope"), None)
    return {
        "stage": (stage or {}).get("value"),
        "stage_fact_id": (stage or {}).get("id"),
        "duration": (duration or {}).get("value"),
        "duration_unit": (duration or {}).get("unit"),
        "duration_fact_id": (duration or {}).get("id"),
        "contract_scope": (contract or {}).get("value"),
        "allowed_stage_keywords": sorted(allowed_stage_keywords(facts)),
    }


def prompt_section(facts, project_stage: str | None = None) -> str:
    summary = scope_summary(facts)
    stage = summary.get("stage") or project_stage or "（招标文件未载明）"
    duration = summary.get("duration")
    duration_text = (
        f"{duration} {summary.get('duration_unit') or ''}".strip() if duration else "（未载明）"
    )
    lines = [
        "【合同范围锁定（硬约束）】",
        f"- 本项目购买的服务阶段：{stage}；服务期限：{duration_text}。",
        "- 本单位承担的工作阶段/任务必须属于上述范围；不得添加"
        f"{DEFAULT_STAGE_HELP}等未购买阶段。",
        "- 本单位服务节点使用上述服务期限；建设施工进度是另一个设计对象，不得由服务天数推算施工工期或施工强度。",
        "- 若原文未提供某阶段的工作内容，不得用行业通用全过程模板补写。",
        "- 可收集核验既有已批准成果作为当前阶段输入，资料形成阶段不等于新增承接阶段；须判断其适用性，不因名称含阶段词就排除。",
    ]
    allowed = summary.get("allowed_stage_keywords") or []
    if allowed:
        lines.append(f"- scope 明确包含的阶段词：{'、'.join(allowed)}（仅这些阶段可展开）。")
    return "\n".join(lines)


def _excluded_near(text: str, keyword: str) -> bool:
    index = text.find(keyword)
    safe = []
    while index >= 0:
        start = max(text.rfind(mark, 0, index) for mark in ('，', ',', '。', '；', ';', '\n')) + 1
        prefix = text[start:index]
        window = re.split(r'但|然而|转而', prefix)[-1][-12:]
        suffix = text[index+len(keyword):index+len(keyword)+30]
        existing = bool(re.search(r'(?:已批准|已审定|既有|原有|批复的)(?:的|最终版|现有|本项目|本工程|工程)*$', prefix))
        document = bool(re.match(r'(?:设计)?(?:成果|报告|文件|图纸|资料|批复)', suffix))
        action = any(mark in prefix+suffix for mark in ('收集', '接收', '核对', '核验', '复核', '引用', '采用', '利用', '参考'))
        # Document handover is an activity concerning a drawing, not a promise to
        # procure its production stage. An explicit new compilation still fails.
        handover = (keyword == '施工图' and suffix.startswith('技术交底')
                    and not re.search(r'编制|绘制|新增|设计', window))
        sentence_start=max(text.rfind(mark,0,index) for mark in ('。','；',';','\n'))+1
        sentence_prefix=text[sentence_start:index]
        # Describing an authority's existing approval is not purchasing its
        # production stage. This says nothing about the factual source validity.
        approval_context=(document and bool(re.search(
            r'(?:已由|已获|已批准|已批复|局以|委以|委员会以)[^。；\n]{0,160}(?:批复|批准|审定)',sentence_prefix)))
        new_work=bool(re.search(
            r'(?:我单位|我方|本单位|本次|本合同)[^。；\n]{0,50}(?:将|拟|负责|承担|承接|新增|编制|重编|修编)',
            sentence_prefix+suffix))
        safe.append(any(marker in window for marker in EXCLUSION_MARKERS) or (existing and document and action)
                    or handover or (approval_context and not new_work))
        index = text.find(keyword, index + len(keyword))
    return bool(safe) and all(safe)


def _block_text(block: dict) -> str:
    btype = block.get("type")
    if btype in ('equation', 'diagram'):
        from app.services.method_assets import authored_text
        return authored_text(block)
    if btype in ("heading", "paragraph"):
        return str(block.get("text") or "")
    if btype == "list":
        return "\n".join(str(item) for item in (block.get("items") or []))
    if btype == "table":
        parts = [str(block.get("caption") or "")]
        parts.extend(str(item) for item in (block.get("headers") or []))
        for row in block.get("rows") or []:
            parts.extend(str(item) for item in (row or []))
        return "\n".join(parts)
    return ""


def detect_scope_inflation(
    blocks: list[dict],
    facts,
    *,
    project_stage: str | None = None,
) -> list[dict]:
    """正文/标题出现 scope 外阶段词 → SCOPE_INFLATION（blocker）。"""
    allowed = allowed_stage_keywords(facts)
    if project_stage:
        allowed |= {keyword for keyword in STAGE_KEYWORDS if keyword in _normalize(project_stage)}
    issues: list[dict] = []
    for block in blocks or []:
        if not isinstance(block, dict):
            continue
        text = _block_text(block)
        if not text:
            continue
        hits = []
        for keyword in STAGE_KEYWORDS:
            if keyword not in text:
                continue
            if keyword in allowed:
                continue
            if _excluded_near(text, keyword):
                continue
            hits.append(keyword)
        if hits:
            issues.append(
                {
                    "code": "SCOPE_INFLATION",
                    "severity": "blocker",
                    "block_id": str(block.get("id") or ""),
                    "status": "found",
                    "message": (
                        f"正文出现合同范围外的服务阶段：{'、'.join(dict.fromkeys(hits))}；"
                        "本项目仅购买招标文件载明的服务阶段，请删除或改为 scope 内工作。"
                    ),
                    "detail": {
                        "out_of_scope": list(dict.fromkeys(hits)),
                        "allowed": sorted(allowed),
                        "rule_source": "scope_lock",
                    },
                }
            )
    return issues


def detect_heading_scope_inflation(
    headings: list[tuple[str, str]],
    facts,
    *,
    project_stage: str | None = None,
) -> list[dict]:
    return detect_scope_inflation(
        [{"id": block_id, "type": "heading", "text": text} for block_id, text in headings],
        facts,
        project_stage=project_stage,
    )


def blueprint_scope_issues(blueprint_json: dict | None, facts, *, project_stage: str | None = None) -> list[dict]:
    """检查蓝图 role/key_points/bridge/terminology 是否含 scope 外阶段。"""
    if not blueprint_json:
        return []
    allowed = allowed_stage_keywords(facts)
    if project_stage:
        allowed |= {keyword for keyword in STAGE_KEYWORDS if keyword in _normalize(project_stage)}
    issues: list[dict] = []
    for chapter in blueprint_json.get("chapters") or []:
        texts = [str(chapter.get("role") or ""), str(chapter.get("bridge_to_next") or "")]
        texts.extend(str(item) for item in (chapter.get("key_points") or []))
        hits = []
        for text in texts:
            for keyword in STAGE_KEYWORDS:
                if keyword in text and keyword not in allowed and not _excluded_near(text, keyword):
                    hits.append(keyword)
        if hits:
            issues.append(
                {
                    "code": "SCOPE_INFLATION",
                    "severity": "blocker",
                    "status": "found",
                    "message": (
                        f"蓝图第{chapter.get('order')}章「{chapter.get('title')}」含合同范围外阶段："
                        f"{'、'.join(dict.fromkeys(hits))}。"
                    ),
                    "detail": {
                        "chapter_order": chapter.get("order"),
                        "chapter_title": chapter.get("title"),
                        "out_of_scope": list(dict.fromkeys(hits)),
                        "allowed": sorted(allowed),
                        "rule_source": "scope_lock",
                    },
                }
            )
    return issues


def scrub_blueprint_scope(blueprint_json: dict, facts, *, project_stage: str | None = None) -> list[str]:
    """移除蓝图 key_points 中越界阶段句；返回 warnings（原地修改 blueprint_json）。"""
    allowed = allowed_stage_keywords(facts)
    if project_stage:
        allowed |= {keyword for keyword in STAGE_KEYWORDS if keyword in _normalize(project_stage)}
    warnings: list[str] = []
    for chapter in blueprint_json.get("chapters") or []:
        kept = []
        for point in chapter.get("key_points") or []:
            bad = [
                keyword
                for keyword in STAGE_KEYWORDS
                if keyword in point and keyword not in allowed and not _excluded_near(point, keyword)
            ]
            if bad:
                warnings.append(
                    f"蓝图第{chapter.get('order')}章要点含合同范围外阶段"
                    f"（{'、'.join(bad)}），已剔除该条要点：{str(point)[:60]}"
                )
                continue
            kept.append(point)
        chapter["key_points"] = kept
    return warnings

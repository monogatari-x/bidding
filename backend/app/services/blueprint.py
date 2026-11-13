"""D16：全篇蓝图（Document Blueprint）。

一次 LLM 调用产出全篇层面的写作规划：
- style_basis：全篇文风基调；
- terminology：全篇统一术语（≥10 条）；
- chapters：每个一级章节的 role / key_points / bridge_to_next；
- global_caution：全篇一致性注意事项。

防幻觉：蓝图中出现的数值必须来自输入白名单（已确认要求原文、事实、招标结构、目录标题/目标），
发现白名单外数值 → 剔除该句并记 warning，绝不把新数值带进后续章节生成。

多版本：每次生成 version=max+1（draft）；activate 后同项目仅一个 active。
"""
from __future__ import annotations

import json
import logging
import re
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.errors import err
from app.llm import AnthropicCompatClient, LLMError, quality_client
from app.models import (
    Chapter,
    DocumentBlueprint,
    FactRevision,
    Project,
    RequirementRevision,
    User,
)
from app.services import audit
from app.services import scope_lock
from app.services import tender_structure
from app.services import topic_coverage

logger = logging.getLogger(__name__)

BLUEPRINT_MAX_TOKENS = 8192
MIN_TERMINOLOGY = 10
NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？；;])")
_TOPIC_KEYS = ("style_basis", "terminology", "chapters", "global_caution")


# ---------------------------------------------------------------------------
# 数据装配
# ---------------------------------------------------------------------------


def _latest_by_logical(rows: list, attr: str = "logical_id") -> list:
    latest: dict = {}
    for row in rows:
        key = getattr(row, attr)
        current = latest.get(key)
        if current is None or row.revision > current.revision:
            latest[key] = row
    return list(latest.values())


def _confirmed_requirements(db: Session, project_id: UUID) -> list[RequirementRevision]:
    rows = (
        db.query(RequirementRevision)
        .filter(
            RequirementRevision.project_id == project_id,
            RequirementRevision.status.in_(("candidate", "confirmed")),
        )
        .order_by(RequirementRevision.created_at)
        .all()
    )
    latest = _latest_by_logical(rows)
    return sorted(latest, key=lambda row: (0 if row.status == "confirmed" else 1, row.category))


def _facts(db: Session, project_id: UUID) -> list[FactRevision]:
    rows = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed")),
        )
        .order_by(FactRevision.created_at)
        .all()
    )
    return sorted(_latest_by_logical(rows), key=lambda row: (0 if row.status == "confirmed" else 1, row.key))


def _active_roots(db: Session, project_id: UUID) -> list[Chapter]:
    return (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project_id,
            Chapter.parent_id.is_(None),
            Chapter.level == 1,
            Chapter.archived.is_(False),
        )
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )


def _children(db: Session, project_id: UUID) -> dict[str, list[Chapter]]:
    rows = (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.archived.is_(False))
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )
    grouped: dict[str, list[Chapter]] = {}
    for row in rows:
        if row.parent_id:
            grouped.setdefault(str(row.parent_id), []).append(row)
    return grouped


def _normalize_number(token: str) -> str:
    value = token.strip()
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    if value.startswith("0") and len(value) > 1 and value[1] != ".":
        value = value.lstrip("0") or "0"
    return value


def _numbers(text: str) -> set[str]:
    return {_normalize_number(token) for token in NUMBER_RE.findall(str(text or ""))}


def _build_allowed_corpus(
    requirements: list[RequirementRevision],
    facts: list[FactRevision],
    roots: list[Chapter],
    structure: dict,
) -> set[str]:
    corpus: set[str] = set()
    for req in requirements:
        corpus |= _numbers(req.quote or "")
        corpus |= _numbers(req.interpretation or "")
    for fact in facts:
        corpus |= _numbers(fact.value or "")
        corpus |= _numbers(fact.unit or "")
        corpus |= _numbers(fact.object_label or "")
        corpus |= _numbers(fact.key or "")
        if fact.conditions:
            corpus |= _numbers(json.dumps(fact.conditions, ensure_ascii=False))
    for chapter in roots:
        corpus |= _numbers(chapter.title or "")
        corpus |= _numbers(chapter.objective or "")
        corpus |= _numbers(chapter.source or "")
    for key in ("scoring_sections", "format_sections", "scheme_contents"):
        for item in structure.get(key) or []:
            corpus |= _numbers(item.get("title") or "")
            corpus |= _numbers(item.get("quote") or "")
    return corpus


def _scrub_text(text: str, allowed: set[str], warnings: list[str], label: str) -> str:
    """剔除含白名单外数值的句子；返回清洗后的文本。"""
    value = str(text or "").strip()
    if not value:
        return ""
    kept: list[str] = []
    for sentence in _SENTENCE_SPLIT_RE.split(value):
        if not sentence:
            continue
        bad = sorted(num for num in _numbers(sentence) if num not in allowed)
        if bad:
            warnings.append(
                f"{label}含白名单外数值 {'、'.join(bad)}，已剔除该句：{sentence.strip()[:60]}"
            )
            continue
        kept.append(sentence)
    return "".join(kept).strip()


# 专业包明确禁止的防御性/第一人称表述；蓝图是后续各章文风的源头，必须在这里拦住
_STYLE_BANNED = (
    "按招标文件载明", "符合招标文件要求", "以招标文件为准", "按招标文件的要求",
    "我方", "我们", "本章将", "本节将", "下面介绍",
)
# 否定语境（"不使用我方""禁止写本章将"）是在陈述禁令本身，不是违规用法
_NEGATION_MARKERS = ("不使用", "不写", "不用", "禁止", "不得", "避免", "不应", "不可")
# 文风规则自带的常量（来自专业包 system.md 的写作纪律），不是项目数据
_STYLE_RULE_CONSTANTS = frozenset({"150"})


def _scrub_banned_style(text: str, warnings: list[str], label: str) -> str:
    """剔除含禁用表述（防御性套语/第一人称/元叙述）的句子。

    - 否定语境（“不使用我方”“禁止写本章将”）放行：那是规则说明，不是违规；
    - 全被剔空时保留原文并提示人工复核。
    """
    value = str(text or "").strip()
    if not value:
        return ""
    kept: list[str] = []
    hit_words: set[str] = set()
    removed = 0
    for sentence in _SENTENCE_SPLIT_RE.split(value):
        if not sentence:
            continue
        hits = [w for w in _STYLE_BANNED if w in sentence]
        if hits:
            # 句中同时出现否定标记 → 视为规则描述，保留
            if any(marker in sentence for marker in _NEGATION_MARKERS):
                kept.append(sentence)
                continue
            hit_words.update(hits)
            removed += 1
            warnings.append(f"{label}含禁止表述「{'/'.join(hits)}」，已剔除：{sentence.strip()[:60]}")
            continue
        kept.append(sentence)
    result = "".join(kept).strip()
    if removed and not result:
        warnings.append(f"{label}整段均为禁止表述（{'/'.join(sorted(hit_words))}），已保留原文但需人工重写")
        return value
    return result or value


def _scrub_point_list(items: list, allowed: set[str], warnings: list[str], label: str) -> list[str]:
    out: list[str] = []
    for index, item in enumerate(items or [], start=1):
        cleaned = _scrub_text(str(item or ""), allowed, warnings, f"{label}要点{index}")
        if cleaned:
            out.append(cleaned)
    return out


# ---------------------------------------------------------------------------
# 生成
# ---------------------------------------------------------------------------


def _outline_input(
    roots: list[Chapter], children: dict[str, list[Chapter]]
) -> list[dict]:
    data = []
    for chapter in roots:
        subs = [
            child.title
            for child in children.get(str(chapter.id), [])
            if child.level > 1
        ]
        data.append(
            {
                "order": chapter.order_no,
                "title": chapter.title,
                "objective": chapter.objective or "",
                "subsections": subs,
            }
        )
    return data


def _build_prompt(
    project: Project,
    roots: list[Chapter],
    children: dict[str, list[Chapter]],
    requirements: list[RequirementRevision],
    facts: list[FactRevision],
    structure: dict,
    instruction: str | None,
    scope_section: str | None = None,
    skill_fragment: str | None = None,
) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）的总编。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：在已确认的技术标目录基础上，产出全篇蓝图，供后续每章分别生成时统一遵循。\n"
        "硬约束：\n"
        "1. 只能基于给定目录、已确认要求与项目事实规划；禁止编造项目事实、数值、单位、日期、金额。\n"
        "2. chapters 必须覆盖全部一级章节，order 使用给定目录 order_no；role 说明本章在全篇中的分工，"
        "key_points 给 3~5 条可执行的写作要点，bridge_to_next 说明与下一章如何衔接。\n"
        "3. terminology 至少 10 条，用于全篇统一用词；usage 写成“全篇统一用 X，不写 Y”的形式。\n"
        "4. style_basis 3~5 句，写清人称、语气、段落组织、引用节奏；禁止元叙述与免责句。\n"
        "5. 采购事实、工程参数和企业资料中的数字不得编造；拟实施进度属于投标方案，"
        "有合同总周期时应规划阶段相对日、前置条件、提资和校审节点，明确为拟定计划而非采购指定日期。"
        "不得因采购未指定每阶段天数就只安排原则说明。未核验的工程或企业数值直接不写；"
        "**禁止**用“按招标文件载明”“符合招标文件要求”“以招标文件为准”等套语替代具体数据。\n"
        "6. style_basis 与 global_caution 面向正文写作：人称用第三人称客观陈述（可用“投标人”“本项目”），"
        "不得使用“我方”“我们”等第一人称；不得写“本章将……”“下面介绍……”等元叙述。\n"
        '输出结构：{"style_basis":"...",'
        '"terminology":[{"term":"...","definition":"...","usage":"..."}],'
        '"chapters":[{"order":1,"title":"...","role":"...","key_points":["...","...","..."],'
        '"bridge_to_next":"..."}],"global_caution":"..."}'
    )
    if skill_fragment:
        system = system + "\n\n" + skill_fragment.strip()
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        "",
        f"已确认技术标目录（共 {len(roots)} 个一级章节）：",
    ]
    for item in _outline_input(roots, children):
        lines.append(f"- order={item['order']} | {item['title']}")
        if item["objective"]:
            lines.append(f"  目标：{item['objective']}")
        if item["subsections"]:
            lines.append(f"  现有小节：{'、'.join(item['subsections'][:10])}")
    lines.extend(["", "已确认/候选要求（原文摘要，不得改写数值）："])
    for req in requirements[:80]:
        flags = []
        if req.mandatory:
            flags.append("强制")
        if req.is_disqualifying:
            flags.append("否决")
        if req.score:
            flags.append(f"分值{req.score}")
        lines.append(f"- {req.category} | {'/'.join(flags) or '一般'} | {(req.quote or '')[:220]}")
    lines.extend(["", "项目事实白名单（只能引用，不得新增数值）："])
    for fact in facts[:60]:
        value = fact.value if fact.value is not None else ""
        unit = f" {fact.unit}" if fact.unit else ""
        lines.append(f"- {fact.key} | {fact.object_label} | {value}{unit} | {fact.claim_type}")
    scoring = structure.get("scoring_sections") or []
    contents = structure.get("scheme_contents") or []
    formats = structure.get("format_sections") or []
    lines.extend(
        [
            "",
            "招标结构来源："
            f"方案内容清单 {len(contents)} 项 / 评标办法评分项 {len(scoring)} 项 / "
            f"投标文件格式章节 {len(formats)} 项。",
        ]
    )
    for item in contents[:20]:
        lines.append(f"- 内容清单：{item.get('title')}")
    for item in scoring[:20]:
        lines.append(f"- 评分项：{item.get('title')}")
    if scope_section:
        lines.extend(["", scope_section])
    if instruction:
        lines.extend(["", "【全篇蓝图修改意见（必须落实，不得因此编造事实或数值）】", instruction.strip()])
    lines.extend(
        [
            "",
            "请生成全篇蓝图：统一文风、统一术语、每章 role/key_points/bridge_to_next。只输出 JSON。",
        ]
    )
    return system, "\n".join(lines)


def _extract_json(text: str) -> dict:
    if not text or not text.strip():
        raise ValueError("模型返回空内容")
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("找不到 JSON 对象")
    data = json.loads(value[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象")
    return data


def _validate_shape(data: dict) -> None:
    if not isinstance(data.get("chapters"), list) or not data["chapters"]:
        raise ValueError("chapters 必须是非空数组")
    if not isinstance(data.get("terminology"), list):
        raise ValueError("terminology 必须是数组")
    if not str(data.get("style_basis") or "").strip():
        raise ValueError("缺少 style_basis")


def _normalize_chapters(
    raw: list,
    roots: list[Chapter],
    allowed: set[str],
    warnings: list[str],
) -> list[dict]:
    by_title = {re.sub(r"\s+", "", chapter.title): chapter for chapter in roots}
    by_order = {chapter.order_no: chapter for chapter in roots}
    result: dict[str, dict] = {}

    for item in raw:
        if not isinstance(item, dict):
            warnings.append("蓝图 chapters 中存在非对象条目，已忽略。")
            continue
        title = str(item.get("title") or "").strip()
        order = item.get("order")
        chapter = by_title.get(re.sub(r"\s+", "", title)) if title else None
        if chapter is None and isinstance(order, int):
            chapter = by_order.get(order)
        if chapter is None:
            if title:
                warnings.append(f"蓝图章节“{title}”不在当前目录中，已忽略。")
            continue
        if str(chapter.id) in result:
            continue
        key = f"第{chapter.order_no}章"
        role = _scrub_text(str(item.get("role") or ""), allowed, warnings, f"{key} role")
        points = _scrub_point_list(item.get("key_points") or [], allowed, warnings, key)
        bridge = _scrub_text(str(item.get("bridge_to_next") or ""), allowed, warnings, f"{key} 衔接")
        result[str(chapter.id)] = {
            "order": chapter.order_no,
            "title": chapter.title,
            "role": role,
            "key_points": points,
            "bridge_to_next": bridge,
        }

    for chapter in roots:
        entry = result.get(str(chapter.id))
        if entry is None:
            topics = topic_coverage.expand_topics(chapter.title)
            default_points = [
                f"说明“{topic}”的工作范围、依据与方法"
                for topic in topics[:4]
            ] or [
                f"说明{chapter.title}的工作范围与依据",
                f"说明{chapter.title}的组织安排与保障措施",
                f"说明{chapter.title}的成果与后续服务",
            ]
            result[str(chapter.id)] = {
                "order": chapter.order_no,
                "title": chapter.title,
                "role": (chapter.objective or f"本章围绕“{chapter.title}”展开，承接前章并回应招标要求。")[:300],
                "key_points": default_points,
                "bridge_to_next": "",
            }
            warnings.append(f"{chapter.title}：蓝图未给出 role/key_points，已按目录目标补默认值。")
    return [result[str(chapter.id)] for chapter in roots]


def _normalize_terminology(
    raw: list, allowed: set[str], warnings: list[str]
) -> list[dict]:
    terms: list[dict] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        term = _scrub_text(str(item.get("term") or ""), allowed, warnings, "术语")
        if not term or term in seen:
            continue
        seen.add(term)
        definition = _scrub_text(str(item.get("definition") or ""), allowed, warnings, f"术语“{term}”定义")
        usage = _scrub_text(str(item.get("usage") or ""), allowed, warnings, f"术语“{term}”用法")
        terms.append({"term": term, "definition": definition, "usage": usage})
    if len(terms) < MIN_TERMINOLOGY:
        warnings.append(
            f"蓝图术语只有 {len(terms)} 条（要求至少 {MIN_TERMINOLOGY} 条），已在 P04 提示人工补充。"
        )
    return terms


def generate_blueprint(
    db: Session,
    user: User,
    project: Project,
    instruction: str | None = None,
) -> dict:
    roots = _active_roots(db, project.id)
    if not roots:
        raise err("NO_OUTLINE", "项目还没有一级章节，请先在 P04 生成目录再生成全篇蓝图", 409)
    children = _children(db, project.id)
    requirements = _confirmed_requirements(db, project.id)
    facts = _facts(db, project.id)
    structure = tender_structure.extract_tender_structure(db, project.id)
    allowed = _build_allowed_corpus(requirements, facts, roots, structure)
    scope_section = scope_lock.prompt_section(
        scope_lock.scope_facts(facts), project.service_stage
    )
    # 蓝图是全篇文风的源头：必须消费当前专业包的写作纪律，否则后续各章会被错误基调带偏
    skill_fragment = None
    try:
        from app.services import skills as skill_service
        skill, _err = skill_service.try_load_skill(engineering_type=project.engineering_type)
        if skill:
            skill_fragment = skill_service.build_prompt_fragment(skill, roots[0].title if roots else "")
    except Exception:  # noqa: BLE001 - 专业包不可用时按基础约束生成，不阻断
        skill_fragment = None
    system, prompt = _build_prompt(
        project, roots, children, requirements, facts, structure, instruction,
        scope_section=scope_section, skill_fragment=skill_fragment,
    )

    client = quality_client(AnthropicCompatClient)
    messages = [{"role": "user", "content": prompt}]
    usage = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    data: dict | None = None
    repair = 0
    while True:
        result = client.chat(system, messages, max_tokens=BLUEPRINT_MAX_TOKENS, thinking=False)
        usage["model"] = result.model or usage["model"]
        usage["input_tokens"] += int(result.input_tokens or 0)
        usage["output_tokens"] += int(result.output_tokens or 0)
        try:
            data = _extract_json(result.text)
            _validate_shape(data)
            break
        except (ValueError, json.JSONDecodeError) as exc:
            if repair >= 1:
                raise LLMError("LLM_OUTPUT_INVALID", f"蓝图输出不符合要求（已重试 1 次）：{exc}") from exc
            repair += 1
            usage["retries"] += 1
            messages = [
                {"role": "user", "content": prompt},
                {"role": "assistant", "content": (result.text or "")[:20000]},
                {
                    "role": "user",
                    "content": (
                        "上一次输出无法解析为要求的 JSON。请只输出一个合法 JSON 对象，"
                        "必须包含 style_basis、terminology、chapters、global_caution。"
                    ),
                },
            ]

    warnings: list[str] = []
    # style_basis / global_caution 除了项目数据，还会写文风规则常量（如“单句超过150字拆分”）；
    # 这些常量不是编造的项目数值，单独放行，其余白名单外数字照常剔除。
    style_allowed = allowed | _STYLE_RULE_CONSTANTS
    style_basis = _scrub_banned_style(
        _scrub_text(str(data.get("style_basis") or ""), style_allowed, warnings, "文风基调"),
        warnings, "文风基调",
    )
    global_caution = _scrub_banned_style(
        _scrub_text(str(data.get("global_caution") or ""), style_allowed, warnings, "一致性注意事项"),
        warnings, "一致性注意事项",
    )
    terminology = _normalize_terminology(data.get("terminology") or [], allowed, warnings)
    chapters = _normalize_chapters(data.get("chapters") or [], roots, allowed, warnings)

    blueprint_json = {
        "style_basis": style_basis,
        "terminology": terminology,
        "chapters": chapters,
        "global_caution": global_caution,
        "_warnings": warnings,
        "_outline_fingerprint": [
            {"order": chapter.order_no, "title": chapter.title} for chapter in roots
        ],
    }
    # D17：蓝图同样受合同范围约束；越界阶段的 key_points 直接剔除并留 warning
    scope_warnings = scope_lock.scrub_blueprint_scope(
        blueprint_json, scope_lock.scope_facts(facts), project_stage=project.service_stage
    )
    if scope_warnings:
        warnings.extend(scope_warnings)
        blueprint_json["_warnings"] = warnings
    scope_issues = scope_lock.blueprint_scope_issues(
        blueprint_json, scope_lock.scope_facts(facts), project_stage=project.service_stage
    )
    if scope_issues:
        blueprint_json["_scope_issues"] = scope_issues
    version = (
        db.query(func.max(DocumentBlueprint.version))
        .filter(DocumentBlueprint.project_id == project.id)
        .scalar()
        or 0
    )
    row = DocumentBlueprint(
        tenant_id=user.tenant_id,
        project_id=project.id,
        version=int(version) + 1,
        blueprint_json=blueprint_json,
        status="draft",
        instruction=instruction,
        model=usage["model"],
        created_by=user.id,
    )
    db.add(row)
    db.flush()
    audit.record(
        db,
        user,
        "blueprint.generate",
        "project",
        project.id,
        {
            "blueprint_id": str(row.id),
            "version": row.version,
            "chapters": len(chapters),
            "terminology": len(terminology),
            "warnings": len(warnings),
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "instruction": (instruction or "")[:500] or None,
        },
    )
    db.commit()
    db.refresh(row)
    return {"blueprint": serialize_blueprint(row, include_warnings=True), "usage": usage, "warnings": warnings}


# ---------------------------------------------------------------------------
# 读取 / 激活 / 修订
# ---------------------------------------------------------------------------


def serialize_blueprint(row: DocumentBlueprint, *, include_warnings: bool = False) -> dict:
    payload = row.blueprint_json or {}
    data = {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "version": row.version,
        "status": row.status,
        "instruction": row.instruction,
        "model": row.model,
        "created_by": str(row.created_by) if row.created_by else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "style_basis": payload.get("style_basis") or "",
        "terminology": payload.get("terminology") or [],
        "chapters": payload.get("chapters") or [],
        "global_caution": payload.get("global_caution") or "",
        "outline_fingerprint": payload.get("_outline_fingerprint") or [],
    }
    if include_warnings:
        data["warnings"] = payload.get("_warnings") or []
    return data


def active_blueprint(db: Session, project_id: UUID) -> DocumentBlueprint | None:
    return (
        db.query(DocumentBlueprint)
        .filter(
            DocumentBlueprint.project_id == project_id,
            DocumentBlueprint.status == "active",
        )
        .order_by(DocumentBlueprint.version.desc())
        .first()
    )


def latest_blueprint(db: Session, project_id: UUID) -> DocumentBlueprint | None:
    return (
        db.query(DocumentBlueprint)
        .filter(DocumentBlueprint.project_id == project_id)
        .order_by(DocumentBlueprint.version.desc())
        .first()
    )


def get_blueprint_or_404(db: Session, blueprint_id: UUID) -> DocumentBlueprint:
    row = db.query(DocumentBlueprint).filter(DocumentBlueprint.id == blueprint_id).first()
    if row is None:
        raise err("BLUEPRINT_NOT_FOUND", "全篇蓝图不存在", 404)
    return row


def list_blueprints(db: Session, project_id: UUID) -> list[dict]:
    rows = (
        db.query(DocumentBlueprint)
        .filter(DocumentBlueprint.project_id == project_id)
        .order_by(DocumentBlueprint.version.desc())
        .all()
    )
    return [serialize_blueprint(row) for row in rows]


def activate_blueprint(
    db: Session, user: User, project: Project, blueprint_id: UUID | None = None
) -> dict:
    if blueprint_id is not None:
        row = (
            db.query(DocumentBlueprint)
            .filter(
                DocumentBlueprint.id == blueprint_id,
                DocumentBlueprint.project_id == project.id,
            )
            .first()
        )
    else:
        row = latest_blueprint(db, project.id)
    if row is None:
        raise err("BLUEPRINT_NOT_FOUND", "项目还没有全篇蓝图，请先生成", 404)
    others = (
        db.query(DocumentBlueprint)
        .filter(
            DocumentBlueprint.project_id == project.id,
            DocumentBlueprint.id != row.id,
            DocumentBlueprint.status == "active",
        )
        .all()
    )
    for other in others:
        other.status = "draft"
    row.status = "active"
    audit.record(
        db,
        user,
        "blueprint.activate",
        "project",
        project.id,
        {"blueprint_id": str(row.id), "version": row.version, "deactivated": len(others)},
    )
    db.commit()
    db.refresh(row)
    return {
        "blueprint": serialize_blueprint(row),
        "deactivated": len(others),
        "warning": (
            "已启用全篇蓝图；后续章节生成会注入文风、术语、本章分工与前情摘要。"
            if not others
            else f"已启用 v{row.version}，并停用之前 {len(others)} 个 active 版本。"
        ),
    }


def edit_blueprint(
    db: Session, user: User, project: Project, blueprint_id: UUID, body: dict
) -> dict:
    row = (
        db.query(DocumentBlueprint)
        .filter(
            DocumentBlueprint.id == blueprint_id,
            DocumentBlueprint.project_id == project.id,
        )
        .first()
    )
    if row is None:
        raise err("BLUEPRINT_NOT_FOUND", "全篇蓝图不存在", 404)
    roots = _active_roots(db, project.id)
    requirements = _confirmed_requirements(db, project.id)
    facts = _facts(db, project.id)
    structure = tender_structure.extract_tender_structure(db, project.id)
    allowed = _build_allowed_corpus(requirements, facts, roots, structure)
    warnings: list[str] = []
    payload = dict(row.blueprint_json or {})

    if "style_basis" in body and body["style_basis"] is not None:
        payload["style_basis"] = _scrub_text(
            str(body["style_basis"]), allowed, warnings, "文风基调"
        )
    if "global_caution" in body and body["global_caution"] is not None:
        payload["global_caution"] = _scrub_text(
            str(body["global_caution"]), allowed, warnings, "一致性注意事项"
        )
    if "terminology" in body and body["terminology"] is not None:
        payload["terminology"] = _normalize_terminology(body["terminology"], allowed, warnings)
    if "chapters" in body and body["chapters"] is not None:
        payload["chapters"] = _normalize_chapters(body["chapters"], roots, allowed, warnings)
    payload["_warnings"] = warnings
    row.blueprint_json = payload
    audit.record(
        db,
        user,
        "blueprint.edit",
        "project",
        project.id,
        {
            "blueprint_id": str(row.id),
            "version": row.version,
            "fields": sorted(set(body) & set(_TOPIC_KEYS)),
            "warnings": len(warnings),
        },
    )
    db.commit()
    db.refresh(row)
    return {"blueprint": serialize_blueprint(row, include_warnings=True), "warnings": warnings}


def blueprint_chapter_entry(blueprint_json: dict | None, chapter: Chapter) -> dict | None:
    """按标题优先、order 兜底匹配本章的蓝图条目。"""
    for item in (blueprint_json or {}).get("chapters") or []:
        if not isinstance(item, dict):
            continue
        if re.sub(r"\s+", "", str(item.get("title") or "")) == re.sub(
            r"\s+", "", chapter.title or ""
        ):
            return item
    for item in (blueprint_json or {}).get("chapters") or []:
        if isinstance(item, dict) and item.get("order") == chapter.order_no:
            return item
    return None


def build_blueprint_fragment(blueprint_json: dict | None, chapter: Chapter) -> str | None:
    """把蓝图转成章节生成提示词片段；无蓝图返回 None。"""
    if not blueprint_json:
        return None
    entry = blueprint_chapter_entry(blueprint_json, chapter)
    lines = ["【全篇蓝图（各章统一遵循）】"]
    style_basis = str(blueprint_json.get("style_basis") or "").strip()
    if style_basis:
        lines.extend(["文风基调：", style_basis])
    terminology = blueprint_json.get("terminology") or []
    if terminology:
        lines.append("")
        lines.append("全篇统一术语：")
        for item in terminology[:24]:
            term = str(item.get("term") or "").strip()
            if not term:
                continue
            detail = str(item.get("usage") or item.get("definition") or "").strip()
            lines.append(f"- {term}：{detail}" if detail else f"- {term}")
    if entry:
        lines.extend(["", f"本章在全篇中的分工（{entry.get('title') or chapter.title}）："])
        role = str(entry.get("role") or "").strip()
        if role:
            lines.append(role)
        points = [str(point) for point in (entry.get("key_points") or []) if str(point).strip()]
        if points:
            lines.append("本章写作要点：")
            lines.extend(f"{index}. {point}" for index, point in enumerate(points, start=1))
        bridge = str(entry.get("bridge_to_next") or "").strip()
        if bridge:
            lines.append(f"与下一章衔接：{bridge}")
    caution = str(blueprint_json.get("global_caution") or "").strip()
    if caution:
        lines.extend(["", f"全篇一致性注意事项：{caution}"])
    return "\n".join(lines)


def build_blueprint_fragment_for_prompt(
    db: Session, project_id: UUID, chapter: Chapter
) -> tuple[str | None, DocumentBlueprint | None]:
    row = active_blueprint(db, project_id)
    if row is None:
        return None, None
    return build_blueprint_fragment(row.blueprint_json, chapter), row

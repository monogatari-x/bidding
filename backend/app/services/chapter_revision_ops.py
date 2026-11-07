"""D9 章节级 AI 修改：按意见重做本章目录（replan）、按意见重写单个 block。

两条铁律：
- 只改元数据或指定 block，其他 block / claims / 引用白名单原样保留；
- 所有新版本 revision+1，旧版本不覆盖，全部写审计。
"""
from __future__ import annotations

import json
import re
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.errors import err
from app.llm import AnthropicCompatClient, LLMError
from app.models import (
    Chapter,
    ChapterPlanHistory,
    ChapterRevision,
    Document,
    DocumentVersion,
    FactRevision,
    Project,
    RequirementRevision,
    SourceBlock,
    User,
)
from app.services import audit
from app.services import chapter_generation as cg
from app.services import feedback as feedback_service
from app.services.outline_plan import serialize_plan_history

PROMPT_VERSION = "d9-v1"
MAX_INSTRUCTION = 4000


def _require_instruction(instruction: str | None) -> str:
    text = (instruction or "").strip()
    if not text:
        raise err("INSTRUCTION_REQUIRED", "请填写修改意见后再提交", 422)
    if len(text) > MAX_INSTRUCTION:
        raise err("INSTRUCTION_TOO_LONG", f"修改意见不能超过 {MAX_INSTRUCTION} 字", 422)
    return text


def _usage_dict(usage: dict) -> dict:
    return {
        "model": usage.get("model") or "",
        "input_tokens": usage.get("input_tokens") or 0,
        "output_tokens": usage.get("output_tokens") or 0,
        "retries": usage.get("retries") or 0,
    }


# ---------------------------------------------------------------------------
# B3 按意见重做本章目录
# ---------------------------------------------------------------------------


def _replan_validator(data: dict) -> None:
    if not str(data.get("title") or "").strip():
        raise ValueError("缺少 title")
    ids = data.get("requirement_revision_ids")
    if ids is not None and not isinstance(ids, list):
        raise ValueError("requirement_revision_ids 必须是数组")


def _replan_prompt(project: Project, chapter: Chapter, requirements: list[RequirementRevision], instruction: str):
    system = (
        "你是水利水电工程投标技术文件（技术标）目录规划专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：根据用户修改意见，只调整“这一章”的目录元数据（标题、目标、关联要求、目标字数）。\n"
        "硬约束：\n"
        "1. requirement_revision_ids 只能从给定要求白名单选择，禁止编造 ID；\n"
        "2. 不要输出正文；不要改变其他章节；\n"
        "3. title 不带“第X章/1.1”等自动编号；\n"
        "4. target_length 为 800-6000 的整数。\n"
        '输出结构：{"title":"...","objective":"...","target_length":2200,'
        '"requirement_revision_ids":["<uuid>"],"covers_scoring_ids":["<uuid>"]}'
    )
    lines = [
        f"项目：{project.name}；工程类型：{project.engineering_type}；阶段：{project.service_stage}",
        "",
        "【本章当前目录】",
        f"标题：{chapter.title}",
        f"目标：{chapter.objective or '（未填写）'}",
        f"目标字数：{chapter.target_length or 1800}",
        "关联要求：",
    ]
    mapped = set(str(x) for x in (chapter.requirement_revision_ids or []))
    for r in requirements:
        mark = " [当前关联]" if str(r.id) in mapped else ""
        lines.append(cg._requirement_line(r) + mark)
    lines.extend(
        [
            "",
            "【用户修改意见（必须落实）】",
            instruction,
            "",
            "请只输出调整后的本章 JSON。",
        ]
    )
    return system, "\n".join(lines)


def replan_chapter(db: Session, user: User, chapter: Chapter, instruction: str | None) -> dict:
    text = _require_instruction(instruction)
    if chapter.archived:
        raise err("CHAPTER_ARCHIVED", "该章节属于已归档的旧目录，不能重做", 409)
    if chapter.status == "frozen":
        raise err("CHAPTER_FROZEN", "章节已冻结，不能重做目录", 409)
    project = db.query(Project).filter(Project.id == chapter.project_id).first()
    if project is None:
        raise err("NOT_FOUND", "项目不存在", 404)

    requirements = cg.current_requirements(db, chapter.project_id)
    if not requirements:
        raise err("NO_REQUIREMENTS", "项目还没有可用的招标要求", 422)
    by_id = {str(r.id): r for r in requirements}
    scoring_ids = {str(r.id) for r in requirements if r.category == "scoring"}
    warnings: list[str] = []

    system, prompt = _replan_prompt(project, chapter, requirements, text)
    client = AnthropicCompatClient()
    data, usage = cg._call_json(client, system, prompt, _replan_validator, purpose="chapter-replan")

    title = str(data.get("title") or "").strip()[:200]
    if not title:
        raise LLMError("LLM_OUTPUT_INVALID", "模型未给出有效章节标题")
    objective = str(data.get("objective") or "").strip()[:2000] or None
    try:
        target_length = int(data.get("target_length") or chapter.target_length or 1800)
    except (TypeError, ValueError):
        target_length = chapter.target_length or 1800
    target_length = max(800, min(6000, target_length))

    raw_ids = data.get("requirement_revision_ids") or []
    if isinstance(raw_ids, str):
        raw_ids = [raw_ids]
    raw_scoring = data.get("covers_scoring_ids") or []
    if isinstance(raw_scoring, str):
        raw_scoring = [raw_scoring]
    valid_ids: list[str] = []
    invalid: list[str] = []
    for value in list(raw_ids if isinstance(raw_ids, list) else []) + list(
        raw_scoring if isinstance(raw_scoring, list) else []
    ):
        sid = str(value)
        if sid in by_id:
            if sid not in valid_ids:
                valid_ids.append(sid)
        else:
            invalid.append(sid)
    if invalid:
        warnings.append(f"模型返回 {len(invalid)} 个不在白名单内的要求 ID，已剔除。")
    if not valid_ids:
        warnings.append("模型未给出有效关联要求，已保留本章原有关联要求。")
        valid_ids = [str(x) for x in (chapter.requirement_revision_ids or []) if str(x) in by_id]

    old_values = {
        "title": chapter.title,
        "objective": chapter.objective,
        "target_length": chapter.target_length,
        "requirement_revision_ids": list(chapter.requirement_revision_ids or []),
    }
    new_values = {
        "title": title,
        "objective": objective,
        "target_length": target_length,
        "requirement_revision_ids": valid_ids,
    }
    chapter.title = title
    chapter.objective = objective
    chapter.target_length = target_length
    chapter.requirement_revision_ids = valid_ids
    db.flush()

    history = ChapterPlanHistory(
        tenant_id=user.tenant_id,
        chapter_id=chapter.id,
        old_values=old_values,
        new_values=new_values,
        instruction=text,
        actor_id=user.id,
        created_by=user.id,
    )
    db.add(history)
    db.flush()

    latest = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.revision.desc())
        .first()
    )
    if latest is not None:
        latest.needs_recheck = True
        db.flush()

    feedback_service.record_event(
        db,
        user,
        project_id=chapter.project_id,
        object_type="outline",
        object_id=chapter.id,
        action="replan",
        instruction=text,
        before=old_values,
        after=new_values,
        model=usage["model"],
    )
    audit.record(
        db,
        user,
        "chapter.replan",
        "chapter",
        chapter.id,
        {
            "history_id": str(history.id),
            "instruction": text,
            "old_values": old_values,
            "new_values": new_values,
            "body_needs_recheck": bool(latest),
            "latest_revision": latest.revision if latest else None,
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        },
    )
    db.commit()
    db.refresh(chapter)
    db.refresh(history)
    return {
        "chapter": cg.serialize_chapter(db, chapter),
        "history": serialize_plan_history(history),
        "body_needs_recheck": bool(latest),
        "warnings": warnings,
        "usage": _usage_dict(usage),
    }


# ---------------------------------------------------------------------------
# B4 按意见重写单个 block
# ---------------------------------------------------------------------------


def _remaining_requirement_ids(raw) -> list[str]:
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list):
        return []
    return [str(x) for x in raw if str(x)]


def _load_snapshot_inputs(
    db: Session, project_id: UUID, revision: ChapterRevision
) -> tuple[list[RequirementRevision], list[FactRevision], list[SourceBlock]]:
    snapshot = revision.input_snapshot or {}
    req_ids = [x for x in _remaining_requirement_ids(snapshot.get("requirement_revision_ids")) if cg._is_uuid(x)]
    fact_ids = [x for x in _remaining_requirement_ids(snapshot.get("fact_revision_ids")) if cg._is_uuid(x)]
    source_ids = [x for x in _remaining_requirement_ids(snapshot.get("source_block_ids")) if cg._is_uuid(x)]

    requirements: list[RequirementRevision] = []
    if req_ids:
        rows = (
            db.query(RequirementRevision)
            .filter(
                RequirementRevision.id.in_([UUID(x) for x in req_ids]),
                RequirementRevision.project_id == project_id,
            )
            .all()
        )
        by_id = {str(r.id): r for r in rows}
        requirements = [by_id[x] for x in req_ids if x in by_id]

    facts: list[FactRevision] = []
    if fact_ids:
        rows = (
            db.query(FactRevision)
            .filter(
                FactRevision.id.in_([UUID(x) for x in fact_ids]),
                FactRevision.project_id == project_id,
            )
            .all()
        )
        by_id = {str(r.id): r for r in rows}
        facts = [by_id[x] for x in fact_ids if x in by_id]

    evidence: list[SourceBlock] = []
    if source_ids:
        rows = (
            db.query(SourceBlock)
            .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .filter(
                SourceBlock.id.in_([UUID(x) for x in source_ids]),
                Document.project_id == project_id,
            )
            .all()
        )
        by_id = {str(b.id): b for b in rows}
        evidence = [by_id[x] for x in source_ids if x in by_id]
    return requirements, facts, evidence


def _block_json(block: dict) -> str:
    return json.dumps(block, ensure_ascii=False)


def _block_text(block: dict) -> str:
    t = block.get("type")
    if t in ("heading", "paragraph"):
        return block.get("text") or ""
    if t == "list":
        return "\n".join(str(x) for x in (block.get("items") or []))
    if t == "table":
        parts = [block.get("caption") or "", "\n".join(block.get("headers") or [])]
        for row in block.get("rows") or []:
            parts.append("\n".join(str(x) for x in (row or [])))
        return "\n".join(x for x in parts if x)
    return ""


def _skill_fragment_for(chapter: Chapter) -> str | None:
    """加载当前专业包中与该章匹配的写作纪律（总规则 + 章节指引）。

    单块重写会直接进入最终正文，必须与整章生成共用同一套文风约束；
    专业包不可用时返回 None，不阻断重写（与主生成路径的容错一致）。
    """
    try:
        from app.services import skills as skill_service
        skill, _err = skill_service.try_load_skill()
        if not skill:
            return None
        return skill_service.build_prompt_fragment(skill, chapter.title, section_key=chapter.section_key)
    except Exception:  # noqa: BLE001 - 专业包异常不应阻断单块重写
        return None


def _build_block_prompt(
    project: Project,
    chapter: Chapter,
    revision: ChapterRevision,
    target: dict,
    all_blocks: list[dict],
    instruction: str,
    requirements: list[RequirementRevision],
    facts: list[FactRevision],
    evidence: list[SourceBlock],
    doc_titles: dict[str, str],
    skill_fragment: str | None = None,
) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）撰写专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：只重写用户指定的那一个 block，其他内容一律不变。\n"
        "硬约束：\n"
        "1. block.id 与 block.type 必须与给定目标 block 完全一致；\n"
        "2. 事实、数值（日期、金额、工期、长度、比例、标准编号等）只能来自给定"
        "“项目事实”或“原文证据”，严禁编造；不确定的写入 open_questions；\n"
        "3. 每个含事实/数值的 block 必须在 claims 中声明 block_id、quote（必须原样出现在"
        "新 block 文本中）、claim_type、source_ids（只能取证据白名单）、fact_refs（只能取事实白名单）；\n"
        "4. 只输出目标 block 的 claims，不要输出其他 block 的 claims。\n"
        '输出结构：{"block":{...},"claims":[{"id":"c1","block_id":"<目标id>",'
        '"quote":"...","claim_type":"proposed_method","source_ids":[],"fact_refs":[]}],'
        '"open_questions":[{"question":"...","block_id":"<目标id>","category":"missing_fact"}]}'
    )
    if skill_fragment:
        # 重写正文块同样受专业包文风约束（否则单块重写会脱离全篇基调）
        system = system + "\n\n" + skill_fragment.strip()
    idx = next((i for i, b in enumerate(all_blocks) if b.get("id") == target.get("id")), 0)
    before = all_blocks[max(0, idx - 2) : idx]
    after = all_blocks[idx + 1 : idx + 2]
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        f"本章标题：{chapter.title}",
        f"本章目标：{chapter.objective or '（未填写）'}",
        "",
        "【用户修改意见（必须落实）】",
        instruction,
        "",
        "【要重写的目标 block（id/type 必须保持不变）】",
        _block_json(target),
        "",
        "【前后文（只用于保持上下文连贯，不要重写）】",
    ]
    for b in before:
        lines.append(f"- 前文 {b.get('id')}: {_block_text(b)[:800]}")
    for b in after:
        lines.append(f"- 后文 {b.get('id')}: {_block_text(b)[:800]}")
    if not before and not after:
        lines.append("- （本章只有这一个 block）")

    lines.extend(["", f"【本章要求白名单（共 {len(requirements)} 条，仅供理解任务）】"])
    for r in requirements:
        lines.append(cg._requirement_line(r))
    lines.extend(["", "【事实白名单（fact_refs 只能取以下 ID）】"])
    if facts:
        for f in facts:
            value = f.value if f.value is not None else ""
            unit = f" {f.unit}" if f.unit else ""
            lines.append(
                f"- {f.id} | {f.key} | {f.object_label} | {value}{unit} | {f.claim_type} | {f.status}"
            )
    else:
        lines.append("- 无。禁止写任何具体数值、日期、金额、工期。")
    lines.extend(["", "【原文证据白名单（source_ids 只能取以下 ID）】"])
    if evidence:
        for b in evidence:
            title = doc_titles.get(str(b.id), "")
            lines.append(
                f"- {b.id} | {title} | 第{b.page_no}页 | {cg._normalize_ws(b.text or '')[:2000]}"
            )
    else:
        lines.append("- 无。禁止写任何引用编号或具体数值。")
    lines.extend(["", "请只输出 JSON。"])
    return system, "\n".join(lines)


def _block_validator(data: dict) -> None:
    block = data.get("block")
    if not isinstance(block, dict):
        raise ValueError("缺少 block 对象")
    if not str(block.get("id") or "").strip():
        raise ValueError("block 缺少 id")
    if block.get("type") not in cg.BLOCK_TYPES:
        raise ValueError("block.type 不合法")


def _drop_claims_with_redacted_numbers(
    claims: list[dict], redacted_by_block: dict, issues: list
) -> list[dict]:
    kept = []
    for claim in claims:
        numbers = cg._numbers_in(claim.get("quote") or "")
        bad = [n for n in numbers if n in (redacted_by_block.get(claim["block_id"]) or {})]
        if bad:
            reasons = {redacted_by_block[claim["block_id"]][n] for n in bad}
            issues.append(
                {
                    "code": "CLAIM_FABRICATED_NUMBER"
                    if "fabricated" in reasons
                    else "CLAIM_UNSUPPORTED_NUMBER",
                    "severity": "blocker",
                    "block_id": claim["block_id"],
                    "message": f"claim 引用了不被所引来源支持的数值 {', '.join(bad)}，已丢弃该 claim",
                    "detail": {"numbers": bad, "reasons": sorted(reasons)},
                }
            )
            continue
        kept.append(claim)
    return kept


def regenerate_block(
    db: Session,
    user: User,
    revision: ChapterRevision,
    chapter: Chapter,
    block_id: str,
    instruction: str | None,
) -> dict:
    text = _require_instruction(instruction)
    latest_no = (
        db.query(func.max(ChapterRevision.revision))
        .filter(ChapterRevision.chapter_id == chapter.id)
        .scalar()
        or 0
    )
    if revision.revision != int(latest_no):
        raise err(
            "REVISION_CONFLICT",
            "只能重写最新版本中的段落；请刷新后基于最新版本操作",
            409,
            {"current_revision": int(latest_no), "base_revision": revision.revision},
        )
    if chapter.archived:
        raise err("CHAPTER_ARCHIVED", "该章节属于已归档的旧目录，不能重写正文", 409)
    project = db.query(Project).filter(Project.id == chapter.project_id).first()
    if project is None:
        raise err("NOT_FOUND", "项目不存在", 404)

    content = revision.content_json or {}
    blocks: list[dict] = list(content.get("blocks") or [])
    target = next((b for b in blocks if str(b.get("id")) == str(block_id)), None)
    if target is None:
        raise err("BLOCK_NOT_FOUND", "指定的正文块不存在", 404)
    if target.get('type') in ('equation', 'diagram'):
        raise err('METHOD_ASSET_REGEN_UNSUPPORTED', '方法图文使用冻结目录，请通过本章图文方案重新生成；当前不支持自由单块改写。', 422)

    requirements, facts, evidence = _load_snapshot_inputs(db, project.id, revision)
    doc_titles = cg._document_titles(db, evidence)
    source_whitelist = {str(b.id) for b in evidence}
    fact_whitelist = {str(f.id) for f in facts}

    warnings: list[str] = []
    if not evidence:
        warnings.append("本版本快照没有可用原文证据，重写内容禁止出现具体数值与引用编号。")
    if not facts:
        warnings.append("本版本快照没有可用项目事实。")

    system, prompt = _build_block_prompt(
        project,
        chapter,
        revision,
        target,
        blocks,
        text,
        requirements,
        facts,
        evidence,
        doc_titles,
        skill_fragment=_skill_fragment_for(chapter),
    )
    client = AnthropicCompatClient()
    data, usage = cg._call_json(client, system, prompt, _block_validator, purpose="block-regenerate")

    raw_block = dict(data.get("block") or {})
    if raw_block.get("type") != target.get("type"):
        raise LLMError(
            "LLM_OUTPUT_INVALID",
            f"模型改变了 block 类型（{target.get('type')} → {raw_block.get('type')}），已拒绝保存",
        )
    raw_block["id"] = str(target.get("id"))
    if raw_block.get("type") == "heading" and target.get("level"):
        raw_block["level"] = target.get("level")

    issues: list[dict] = []
    normalized_blocks = cg._normalize_blocks([raw_block], issues)
    if not normalized_blocks:
        raise LLMError("LLM_OUTPUT_INVALID", "模型没有产出有效 block，请重试")
    new_block = normalized_blocks[0]

    claims = cg._normalize_claims(
        data.get("claims") or [],
        [new_block],
        source_whitelist,
        fact_whitelist,
        issues,
        source_texts={
            str(block.id): cg._normalize_ws(block.text or "") for block in evidence
        },
        fact_texts={
            str(fact.id): cg._normalize_ws(fact.quote or fact.value or "") for fact in facts
        },
        fact_source_map={
            str(fact.id): [str(x) for x in (fact.source_ids or [])] for fact in facts
        },
    )
    open_questions = cg._normalize_open_questions(
        data.get("open_questions") or []
    )
    allowed = cg._allowed_number_corpus(requirements, facts, evidence, project, chapter)
    redacted = cg._sanitize_numbers(
        [new_block], claims, facts, evidence, allowed, issues, open_questions
    )
    claims = _drop_claims_with_redacted_numbers(claims, redacted, issues)

    old_content = json.loads(json.dumps(content, ensure_ascii=False))
    old_blocks = old_content.get("blocks") or []
    new_blocks: list[dict] = []
    for b in old_blocks:
        if str(b.get("id")) == str(block_id):
            new_blocks.append(new_block)
        else:
            new_blocks.append(b)
    old_claims = [
        c for c in (old_content.get("claims") or []) if str(c.get("block_id")) != str(block_id)
    ]
    new_claims = old_claims + claims
    block_order = {str(b.get("id")): i for i, b in enumerate(new_blocks)}
    new_claims.sort(key=lambda c: block_order.get(str(c.get("block_id")), 10**6))
    old_responses = old_content.get("requirement_responses") or []

    carried_issues = [
        {**item, "carried_from_revision": revision.revision}
        for item in (revision.issues or [])
        if isinstance(item, dict) and str(item.get("block_id")) != str(block_id)
    ]
    all_issues = carried_issues + issues
    carried_questions = [
        {**item, "carried_from_revision": revision.revision}
        for item in (revision.open_questions or [])
        if isinstance(item, dict) and str(item.get("block_id")) != str(block_id)
    ]
    all_questions = carried_questions + open_questions

    has_refs = any(c.get("source_ids") or c.get("fact_refs") for c in new_claims)
    if all_issues or all_questions:
        source_state = "needs_check"
    elif has_refs:
        source_state = "has_sources"
    else:
        source_state = "none"

    snapshot = dict(revision.input_snapshot or {})
    snapshot["model"] = usage["model"]
    snapshot["prompt_hash"] = cg._sha256(system + "\n" + prompt)
    snapshot["block_regenerate"] = {
        "block_id": str(block_id),
        "base_revision": revision.revision,
        "instruction": text,
    }

    new_revision = ChapterRevision(
        tenant_id=revision.tenant_id,
        chapter_id=chapter.id,
        revision=int(latest_no) + 1,
        base_revision=revision.revision,
        content_json={
            "blocks": new_blocks,
            "claims": new_claims,
            "requirement_responses": old_responses,
        },
        input_snapshot=snapshot,
        model=usage["model"],
        prompt_version=PROMPT_VERSION,
        status="draft",
        source_state=source_state,
        issues=all_issues,
        open_questions=all_questions,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        needs_recheck=False,
        created_by=user.id,
    )
    db.add(new_revision)
    db.flush()
    snapshot_skill_versions = (revision.input_snapshot or {}).get("skill_versions") or {}
    feedback_service.record_event(
        db,
        user,
        project_id=project.id,
        object_type="chapter_block",
        object_id=chapter.id,
        action="rewrite",
        instruction=text,
        before={
            "block_id": str(block_id),
            "block_type": target.get("type"),
            "base_revision": revision.revision,
            "old_chars": len(_block_text(target)),
        },
        after={
            "block_id": str(block_id),
            "new_revision": new_revision.revision,
            "new_chars": len(_block_text(new_block)),
            "issue_count": len(issues),
        },
        skill_version=snapshot_skill_versions.get("water_design_v1"),
        model=usage["model"],
    )
    audit.record(
        db,
        user,
        "chapter.block.regenerate",
        "chapter_revision",
        revision.id,
        {
            "chapter_id": str(chapter.id),
            "block_id": str(block_id),
            "block_type": target.get("type"),
            "instruction": text,
            "base_revision": revision.revision,
            "new_revision": new_revision.revision,
            "old_chars": len(_block_text(target)),
            "new_chars": len(_block_text(new_block)),
            "citation_count": len(
                {s for c in claims for s in (c.get("source_ids") or [])}
            ),
            "issues": len(issues),
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        },
    )
    db.commit()
    db.refresh(new_revision)
    return {
        "revision": cg.serialize_revision(new_revision),
        "block": new_block,
        "previous_block": target,
        # 返回整版 issue（含其他 block 带入的历史问题），避免界面误报“0 个”
        "issues": all_issues,
        "new_issues": issues,
        "open_questions": all_questions,
        "new_open_questions": open_questions,
        "warnings": warnings,
        "usage": _usage_dict(usage),
    }

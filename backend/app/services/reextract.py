"""D9 要求/事实“按意见重新识别”单条重抽。

- 只取该条 source_ids 对应的原文页块（最多 3 页）作为输入白名单；
- 要求 quote 必须逐字回链到来源页块，否则 422 QUOTE_NOT_GROUNDED；
- 事实数值必须能在来源页找到，否则 422 VALUE_NOT_GROUNDED；
- 成功一律新建 revision（同 logical_id，revision+1），旧版 status=superseded，
  新版本 status=candidate（绝不自动确认），写审计。
"""
from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.errors import err
from app.llm import AnthropicCompatClient, LLMError
from app.models import (
    Document,
    DocumentVersion,
    FactRevision,
    RequirementRevision,
    SourceBlock,
    User,
)
from app.services import audit
from app.services import chapter_generation as cg
from app.services import feedback as feedback_service

MAX_PAGES = 3
MAX_INSTRUCTION = 4000
CATEGORIES = (
    "eligibility",
    "rejection",
    "scoring",
    "service",
    "deliverable",
    "schedule",
    "format",
    "personnel",
    "other",
)
VALUE_TYPES = ("decimal", "integer", "text", "date", "duration")
FACT_CLAIM_TYPES = ("source_fact", "proposed_method", "approved_commitment", "calculation_result")


def _instruction(instruction: str | None) -> str:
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


def _normalize_bool(value) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value or "").strip().lower() in ("true", "1", "yes", "是", "有", "强制")


def _load_source_pages(
    db: Session, project_id: UUID, source_ids: list[str] | None
) -> list[SourceBlock]:
    ids: list[str] = []
    for value in source_ids or []:
        sid = str(value)
        if sid and sid not in ids:
            ids.append(sid)
    if not ids:
        return []
    uuids = [UUID(s) for s in ids if cg._is_uuid(s)]
    if not uuids:
        return []
    rows = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(SourceBlock.id.in_(uuids), Document.project_id == project_id)
        .order_by(SourceBlock.page_no)
        .all()
    )
    pages: list[SourceBlock] = []
    seen: set[tuple[str, int]] = set()
    for block in rows:
        key = (str(block.document_version_id), block.page_no)
        if key in seen:
            continue
        seen.add(key)
        pages.append(block)
        if len(pages) >= MAX_PAGES:
            break
    return pages


def _page_corpus(pages: list[SourceBlock]) -> str:
    return "\n".join(cg._normalize_ws(b.text or "") for b in pages)


def _next_revision(db: Session, model, logical_id: UUID, current: int) -> int:
    latest = (
        db.query(func.max(model.revision)).filter(model.logical_id == logical_id).scalar() or 0
    )
    return max(int(latest or 0), current) + 1


# ---------------------------------------------------------------------------
# 要求
# ---------------------------------------------------------------------------


def _requirement_validator(data: dict) -> None:
    if not str(data.get("quote") or "").strip():
        raise ValueError("缺少 quote")
    if str(data.get("category") or "") not in CATEGORIES:
        raise ValueError(f"category 必须是 {CATEGORIES} 之一")


def _requirement_prompt(req: RequirementRevision, instruction: str, pages: list[SourceBlock]):
    system = (
        "你是水利水电工程招标文件要求抽取专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：按用户修改意见，从给定原文页中重新识别“一条”招标要求。\n"
        "硬约束：\n"
        "1. quote 必须逐字来自给定原文页，不得改写、概括或拼接；\n"
        "2. category 只能是 eligibility/rejection/scoring/service/deliverable/schedule/"
        "format/personnel/other；\n"
        "3. mandatory/is_disqualifying 为布尔值；score 为字符串（如 \"5\"）或 null；\n"
        "4. interpretation 用 1-2 句说明这条要求对投标人的含义。\n"
        '输出结构：{"category":"...","quote":"...","mandatory":false,'
        '"is_disqualifying":false,"score":null,"interpretation":"..."}'
    )
    lines = [
        f"当前识别结果：",
        f"- category={req.category}；mandatory={req.mandatory}；"
        f"is_disqualifying={req.is_disqualifying}；score={req.score}",
        f"- quote={cg._normalize_ws(req.quote or '')}",
        "",
        "【用户修改意见（必须落实）】",
        instruction,
        "",
        "【原文页（quote 必须逐字来自以下文字，最多 3 页）】",
    ]
    for b in pages:
        lines.append(f"- 页 p{b.page_no}（block {b.id}）：{cg._normalize_ws(b.text or '')[:5000]}")
    lines.extend(["", "请只输出 JSON。"])
    return system, "\n".join(lines)


def reextract_requirement(
    db: Session, user: User, req: RequirementRevision, instruction: str | None
) -> tuple[RequirementRevision, RequirementRevision, dict]:
    text = _instruction(instruction)
    pages = _load_source_pages(db, req.project_id, req.source_ids)
    if not pages:
        raise err("NO_SOURCE_PAGES", "该要求没有可用的来源页块，无法重新识别", 422)

    corpus = _page_corpus(pages)
    system, base_prompt = _requirement_prompt(req, text, pages)
    client = AnthropicCompatClient()
    prompt = base_prompt
    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    data: dict = {}
    quote = ""
    grounded = False
    for attempt in range(2):
        data, usage = cg._call_json(
            client, system, prompt, _requirement_validator, purpose="requirement-reextract"
        )
        usage_total["model"] = usage.get("model") or usage_total["model"]
        usage_total["input_tokens"] += int(usage.get("input_tokens") or 0)
        usage_total["output_tokens"] += int(usage.get("output_tokens") or 0)
        usage_total["retries"] += int(usage.get("retries") or 0)
        quote = str(data.get("quote") or "").strip()
        grounded = cg._normalize_ws(quote) in corpus
        if grounded:
            break
        if attempt == 0:
            prompt = (
                base_prompt
                + "\n\n【上一次输出的 quote 无法在原文页中逐字找到，必须修正】\n"
                + f"上一次 quote：{quote[:300]}\n"
                + "请从原文页中完整复制一段连续文字作为 quote，不要改写。"
            )
    if not grounded:
        raise err(
            "QUOTE_NOT_GROUNDED",
            "模型给出的 quote 无法回链到来源页原文，已拒绝保存；请调整意见后重试",
            422,
            {
                "quote": quote[:500],
                "page_nos": [b.page_no for b in pages],
                "model": usage_total["model"],
            },
        )

    score = data.get("score")
    score = None if score is None or str(score).strip() == "" else str(score).strip()[:20]
    new_rev = RequirementRevision(
        logical_id=req.logical_id,
        revision=_next_revision(db, RequirementRevision, req.logical_id, req.revision),
        tenant_id=req.tenant_id,
        project_id=req.project_id,
        scope_type=req.scope_type,
        lot_id=req.lot_id,
        category=str(data.get("category")),
        quote=quote[:10000],
        interpretation=str(data.get("interpretation") or "").strip()[:2000] or None,
        mandatory=_normalize_bool(data.get("mandatory")),
        is_disqualifying=_normalize_bool(data.get("is_disqualifying")),
        score=score,
        source_ids=list(req.source_ids or []),
        status="candidate",
        confirmation_id=None,
        needs_recheck=False,
        created_by=user.id,
    )
    req.status = "superseded"
    db.add(new_rev)
    db.flush()
    feedback_service.record_event(
        db,
        user,
        project_id=req.project_id,
        object_type="requirement",
        object_id=new_rev.id,
        action="reextract",
        instruction=text,
        before={
            "revision": req.revision,
            "category": req.category,
            "mandatory": req.mandatory,
            "is_disqualifying": req.is_disqualifying,
            "score": req.score,
        },
        after={
            "revision": new_rev.revision,
            "category": new_rev.category,
            "mandatory": new_rev.mandatory,
            "is_disqualifying": new_rev.is_disqualifying,
            "score": new_rev.score,
        },
        model=usage_total["model"],
    )
    audit.record(
        db,
        user,
        "requirement.reextract",
        "requirement_revision",
        req.id,
        {
            "logical_id": str(req.logical_id),
            "instruction": text,
            "old_revision": req.revision,
            "new_revision": new_rev.revision,
            "old": {
                "category": req.category,
                "quote": req.quote,
                "mandatory": req.mandatory,
                "is_disqualifying": req.is_disqualifying,
                "score": req.score,
            },
            "new": {
                "category": new_rev.category,
                "quote": new_rev.quote,
                "mandatory": new_rev.mandatory,
                "is_disqualifying": new_rev.is_disqualifying,
                "score": new_rev.score,
            },
            "page_nos": [b.page_no for b in pages],
            "model": usage_total["model"],
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
        },
    )
    db.commit()
    db.refresh(new_rev)
    db.refresh(req)
    return new_rev, req, usage_total


# ---------------------------------------------------------------------------
# 事实
# ---------------------------------------------------------------------------


def _fact_validator(data: dict) -> None:
    if not str(data.get("key") or "").strip():
        raise ValueError("缺少 key")
    if not str(data.get("object_label") or "").strip():
        raise ValueError("缺少 object_label")
    if str(data.get("value_type") or "") not in VALUE_TYPES:
        raise ValueError(f"value_type 必须是 {VALUE_TYPES} 之一")
    if str(data.get("claim_type") or "") not in FACT_CLAIM_TYPES:
        raise ValueError(f"claim_type 必须是 {FACT_CLAIM_TYPES} 之一")
    conditions = data.get("conditions")
    if conditions is not None and not isinstance(conditions, dict):
        raise ValueError("conditions 必须是对象或 null")


def _fact_prompt(fact: FactRevision, instruction: str, pages: list[SourceBlock]):
    system = (
        "你是水利水电工程招标文件关键事实抽取专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：按用户修改意见，从给定原文页中重新识别“一条”项目事实。\n"
        "硬约束：\n"
        "1. value 中的任何数值必须能在给定原文页中找到，不得编造或换算；\n"
        "2. value_type 只能是 decimal/integer/text/date/duration；\n"
        "3. claim_type 只能是 source_fact/proposed_method/approved_commitment/calculation_result；\n"
        "4. conditions 为对象或 null（起算/阶段/条件/频率等）；\n"
        "5. quote 必须是原文页中逐字连续的一段，用来证明该事实；不得改写。\n"
        '输出结构：{"key":"...","object_label":"...","value_type":"text","value":"...",'
        '"unit":null,"conditions":null,"quote":"...","claim_type":"source_fact"}'
    )
    lines = [
        "当前识别结果：",
        f"- key={fact.key}；object_label={fact.object_label}；value_type={fact.value_type}",
        f"- value={fact.value}；unit={fact.unit}；conditions={fact.conditions}",
        f"- claim_type={fact.claim_type}",
        "",
        "【用户修改意见（必须落实）】",
        instruction,
        "",
        "【原文页（数值必须能在以下文字中找到，最多 3 页）】",
    ]
    for b in pages:
        lines.append(f"- 页 p{b.page_no}（block {b.id}）：{cg._normalize_ws(b.text or '')[:5000]}")
    lines.extend(["", "请只输出 JSON。"])
    return system, "\n".join(lines)


def _fact_value_grounded(value: str | None, corpus: str) -> tuple[bool, list[str]]:
    if value is None or str(value).strip() == "":
        return True, []
    numbers = cg._numbers_in(str(value))
    if not numbers:
        return True, []
    allowed = {cg._normalize_number(x) for x in cg._numbers_in(corpus)}
    missing = [n for n in numbers if cg._normalize_number(n) not in allowed]
    return not missing, missing


def reextract_fact(
    db: Session, user: User, fact: FactRevision, instruction: str | None
) -> tuple[FactRevision, FactRevision, dict]:
    text = _instruction(instruction)
    pages = _load_source_pages(db, fact.project_id, fact.source_ids)
    if not pages:
        raise err("NO_SOURCE_PAGES", "该事实没有可用的来源页块，无法重新识别", 422)

    corpus = _page_corpus(pages)
    system, base_prompt = _fact_prompt(fact, text, pages)
    client = AnthropicCompatClient()
    prompt = base_prompt
    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    data: dict = {}
    value = None
    quote = ""
    grounded = False
    quote_grounded = False
    missing: list[str] = []
    warnings: list[str] = []
    for attempt in range(2):
        data, usage = cg._call_json(
            client, system, prompt, _fact_validator, purpose="fact-reextract"
        )
        usage_total["model"] = usage.get("model") or usage_total["model"]
        usage_total["input_tokens"] += int(usage.get("input_tokens") or 0)
        usage_total["output_tokens"] += int(usage.get("output_tokens") or 0)
        usage_total["retries"] += int(usage.get("retries") or 0)
        value = data.get("value")
        quote = str(data.get("quote") or "").strip()
        quote_grounded = (not quote) or (cg._normalize_ws(quote) in corpus)
        value_ok, missing = _fact_value_grounded(value, corpus)
        grounded = quote_grounded and value_ok
        if grounded:
            break
        if attempt == 0:
            feedback = "\n\n【上一次输出无法在原文页中找到依据，必须修正】\n"
            if not quote_grounded:
                feedback += f"quote 未逐字出现在原文页：{quote[:200]}\n"
            if not value_ok:
                feedback += f"未找到的数值：{', '.join(missing)}\n"
            feedback += "quote 必须从原文页逐字复制；数值必须是原文明确出现的；找不到就留空。"
            prompt = base_prompt + feedback
    if not grounded:
        if not quote_grounded:
            raise err(
                "QUOTE_NOT_GROUNDED",
                "模型给出的 quote 无法回链到来源页原文，已拒绝保存；请调整意见后重试",
                422,
                {
                    "quote": quote[:500],
                    "page_nos": [b.page_no for b in pages],
                    "model": usage_total["model"],
                },
            )
        raise err(
            "VALUE_NOT_GROUNDED",
            "模型给出的数值无法在来源页原文中找到，已拒绝保存；请调整意见后重试",
            422,
            {
                "value": str(value)[:300],
                "missing_numbers": missing,
                "page_nos": [b.page_no for b in pages],
                "model": usage_total["model"],
            },
        )

    value_text = None if value is None else str(value).strip()
    if value_text == "":
        value_text = None
    unit = data.get("unit")
    unit = None if unit is None or str(unit).strip() == "" else str(unit).strip()[:50]
    conditions = data.get("conditions")
    if conditions is not None and not isinstance(conditions, dict):
        conditions = None
    if value_text and not cg._numbers_in(value_text):
        if cg._normalize_ws(value_text) not in corpus:
            warnings.append("识别出的文本值未能在来源页逐字找到，请人工核对。")

    new_rev = FactRevision(
        logical_id=fact.logical_id,
        revision=_next_revision(db, FactRevision, fact.logical_id, fact.revision),
        tenant_id=fact.tenant_id,
        project_id=fact.project_id,
        scope_type=fact.scope_type,
        lot_id=fact.lot_id,
        key=str(data.get("key")).strip()[:80],
        object_label=str(data.get("object_label")).strip()[:200],
        value_type=str(data.get("value_type")),
        value=value_text[:500] if value_text else None,
        unit=unit,
        conditions=conditions,
        quote=(quote[:4000] if quote else fact.quote),
        claim_type=str(data.get("claim_type")),
        source_ids=list(fact.source_ids or []),
        status="candidate",
        confirmation_id=None,
        needs_recheck=False,
        created_by=user.id,
    )
    fact.status = "superseded"
    db.add(new_rev)
    db.flush()
    feedback_service.record_event(
        db,
        user,
        project_id=fact.project_id,
        object_type="fact",
        object_id=new_rev.id,
        action="reextract",
        instruction=text,
        before={
            "revision": fact.revision,
            "key": fact.key,
            "value_type": fact.value_type,
            "claim_type": fact.claim_type,
        },
        after={
            "revision": new_rev.revision,
            "key": new_rev.key,
            "value_type": new_rev.value_type,
            "claim_type": new_rev.claim_type,
        },
        model=usage_total["model"],
    )
    audit.record(
        db,
        user,
        "fact.reextract",
        "fact_revision",
        fact.id,
        {
            "logical_id": str(fact.logical_id),
            "instruction": text,
            "old_revision": fact.revision,
            "new_revision": new_rev.revision,
            "old": {
                "key": fact.key,
                "value": fact.value,
                "unit": fact.unit,
                "quote": fact.quote,
                "claim_type": fact.claim_type,
            },
            "new": {
                "key": new_rev.key,
                "value": new_rev.value,
                "unit": new_rev.unit,
                "quote": new_rev.quote,
                "claim_type": new_rev.claim_type,
            },
            "page_nos": [b.page_no for b in pages],
            "model": usage_total["model"],
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
        },
    )
    db.commit()
    db.refresh(new_rev)
    db.refresh(fact)
    return new_rev, fact, {**usage_total, "warnings": warnings}

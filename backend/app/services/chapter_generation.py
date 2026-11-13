"""P04 目录生成 / P05 章节生成（D8）。

设计要点：
- 输入白名单由服务端从数据库装配，模型只能引用白名单内的 requirement/fact/source ID；
- 模型输出先过结构校验（失败自动重写一次），再过引用/事实/数值校验；
- 无依据数值先作内部标记；修复失败则移除受影响语句并保留重新生成阻断项；
- 每个版本都保存 InputSnapshot（要求/事实/来源块/模型/prompt_hash/scope_hash）；
- 模型调用失败重试 1 次并抛出真实错误，不返回假成功。
"""
from __future__ import annotations
from copy import deepcopy
from pathlib import Path

import hashlib
import json
import logging
import re
import time
from uuid import UUID

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.errors import err
from app.llm import AnthropicCompatClient, LLMError, quality_client
from app.models import (
    Chapter,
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
from app.services import generation_runtime
from app.services import blueprint as blueprint_service
from app.services import chapter_context
from app.services import chapter_plan
from app.services import chapter_research
from app.services import public_source_evidence
from app.services import personnel as personnel_service
from app.services import consistency_rules
from app.services import feedback as feedback_service
from app.services import foreign_entity
from app.services import issue_state
from app.services import regional_indicators
from app.services import scope_lock
from app.services import skills as skill_service
from app.services import style_lint
from app.services import topic_coverage
from app.services import document_policy
from app.services import proposal_requirements, proposed_schedule

logger = logging.getLogger(__name__)

PROMPT_VERSION = "d17-v1"
SCHEMA_VERSION = "1.0"
DEFAULT_CHAPTERS = 3
MAX_EVIDENCE_BLOCKS = 24

# D11：一级章节正文目标区间（中文字符，不含标题）
MIN_CHAPTER_WORDS = 2500
MAX_CHAPTER_WORDS = 4000
CHAPTER_MAX_TOKENS = 16000

BLOCK_TYPES = ("heading", "paragraph", "list", "table", "equation", "diagram")
CLAIM_TYPES = (
    "project_fact",
    "normative_requirement",
    "corporate_capability",
    "proposed_method",
    "approved_commitment",
    "calculation_result",
    "regional_background",
    "historical_reference",
)
SOURCE_REQUIRED_CLAIM_TYPES = {
    # project_fact 以事实白名单为主（fact_refs 必须有效），不再强制同时给 source_ids，
    # 避免“事实本身已有依据、但模型没重复写原文 ID”被误报为缺引用。
    "normative_requirement",
    "corporate_capability",
    "approved_commitment",
    "calculation_result",
    "regional_background",
    "historical_reference",
}
FACT_REQUIRED_CLAIM_TYPES = {
    "project_fact",
    "corporate_capability",
    "approved_commitment",
    "calculation_result",
}
COVERAGE_VALUES = ("addressed", "partial", "unaddressed")

FABRICATED_MARK = "【待核实】"
# D16：正文不允许出现占位符；最终落库前统一改写为可读表述（待确认清单保留原始数值与原因）
TEXT_REPLACEMENT = "按招标文件载明"
REGEN_REQUIRED_TEXT = "资料依据不足，本段需重新生成。"
_UNIT_AFTER_MARK_RE = re.compile(
    r"【待核实】\s*(?:人|名|台|套|个|项|天|日|月|年|km|m|mm|%|‰|m³|万元|元|份|次|处|座|孔)"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_LIST_PREFIX_RE = re.compile(r"^(\s*\d+[.、)）]\s*)(.*)$", re.S)
_SEQUENCE_HEADER_RE = re.compile(r"序号|编号|项次|No\.?|No\s", re.I)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _extract_json(text: str) -> dict:
    """从模型输出中提取 JSON 对象；容忍 ```json 围栏与前后说明。"""
    if not text or not text.strip():
        raise ValueError("模型返回空内容")
    t = text.strip()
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


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _normalize_number(token: str) -> str:
    t = token.strip()
    if "." in t:
        t = t.rstrip("0").rstrip(".")
    # 去前导零（保留 0.x）
    if t.startswith("0") and len(t) > 1 and t[1] != ".":
        t = t.lstrip("0") or "0"
    return t


from app.services.numeric_tokens import internal_label_number_spans as _internal_label_number_spans


def _numbers_in(text: str) -> list[str]:
    # Government HTML may wrap a fullwidth decimal point and its fractional
    # digits in separate spans/lines, e.g. "8．\n09". This is one written
    # decimal, not two unrelated quantities. Do not join ordinary line numbers.
    text = re.sub(r'(?<=\d)．\s*(?=\d)', '.', text or '')
    # An integer in a figure/table label is an editorial ordinal, not a
    # project value requiring a factual source. Keep quantities/decimals,
    # ratios and every other number in the same sentence subject to checks.
    labels = _internal_label_number_spans(text)
    return [m.group(0) for m in _NUMBER_RE.finditer(text)
            if not any(start <= m.start() and m.end() <= end for start, end in labels)]


def _critical(r: RequirementRevision) -> bool:
    return bool(
        r.is_disqualifying
        or r.category == "scoring"
        or (r.category == "eligibility" and r.mandatory)
    )


def _call_json(
    client,
    system: str,
    prompt: str,
    validator,
    *,
    max_tokens: int = 8192,
    purpose: str = "",
) -> tuple[dict, dict]:
    """调用模型并解析 JSON；传输错误重试 1 次，结构错误重写 1 次。"""
    messages = [{"role": "user", "content": prompt}]
    total_in = 0
    total_out = 0
    model = ""
    transport_retry = 0
    repair_retry = 0
    invalid_attempts = []
    from app.services import generation_runtime as runtime
    started = time.monotonic()
    runtime.progress('model_call', purpose=purpose, attempt=1)

    while True:
        try:
            result = client.chat(system, messages, max_tokens=max_tokens, thinking=False)
        except LLMError as exc:
            retryable = exc.code in ("LLM_NETWORK_ERROR", "LLM_API_ERROR") and (
                exc.status is None or exc.status in (429, 500, 502, 503, 504)
            )
            if retryable and transport_retry < 1:
                if getattr(client, 'handles_transport_retries', False):
                    raise  # the client owns the one transport retry, do not multiply it
                transport_retry += 1
                runtime.progress('model_retry', purpose=purpose, reason=exc.code, attempt=transport_retry + 1)
                logger.warning("LLM %s 调用失败，重试 1 次：%s", purpose, exc)
                time.sleep(2)
                continue
            raise

        total_in += result.input_tokens
        total_out += result.output_tokens
        model = result.model or model
        try:
            data = _extract_json(result.text)
            validator(data)
            runtime.progress('model_completed', purpose=purpose, elapsed_seconds=round(time.monotonic() - started, 1))
            return data, {
                "model": model,
                "requested_model": getattr(client, 'model', ''),
                "input_tokens": total_in,
                "output_tokens": total_out,
                "retries": transport_retry + repair_retry,
            }
        except (ValueError, json.JSONDecodeError) as exc:
            # 仅挂到异常供本地分节诊断保存，异常消息及 HTTP 响应不携带正文。
            invalid_attempts.append({
                'model_output': result.text, 'validation_error': str(exc),
                'model': result.model, 'input_tokens': result.input_tokens,
                'output_tokens': result.output_tokens,
            })
            if repair_retry < 1:
                if getattr(client, 'single_validation_attempt', False):
                    failure = LLMError('LLM_OUTPUT_INVALID', f'模型输出未通过校验：{exc}')
                    failure.invalid_attempts = invalid_attempts
                    raise failure from exc
                repair_retry += 1
                runtime.progress('model_rewrite', purpose=purpose, attempt=repair_retry + 1)
                logger.warning("LLM %s 输出结构不合格，要求重写 1 次：%s", purpose, exc)
                messages = [
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": (result.text or "")[:20000]},
                    {
                        "role": "user",
                        "content": (
                            "上一次输出未通过结构或字段检查。请只输出一个合法 JSON "
                            "对象，不要 Markdown 代码块、不要解释文字。必须严格遵守前面的字段要求。"
                            f"必须修正的问题：{str(exc)[:500]}。属性名和字符串必须用双引号，禁止注释及尾逗号。"
                        ),
                    },
                ]
                continue
            failure = LLMError(
                "LLM_OUTPUT_INVALID",
                f"模型输出不符合要求（已重试 1 次）：{exc}",
            )
            failure.invalid_attempts = invalid_attempts
            raise failure from exc


# ---------------------------------------------------------------------------
# 数据装配
# ---------------------------------------------------------------------------


def _latest_by_logical(rows: list, attr: str = "logical_id") -> list:
    latest: dict = {}
    for row in rows:
        key = getattr(row, attr)
        cur = latest.get(key)
        if cur is None or row.revision > cur.revision:
            latest[key] = row
    return list(latest.values())


def current_requirements(db: Session, project_id: UUID) -> list[RequirementRevision]:
    rows = (
        db.query(RequirementRevision)
        .filter(
            RequirementRevision.project_id == project_id,
            RequirementRevision.status.in_(("candidate", "confirmed")),
        )
        .order_by(RequirementRevision.created_at)
        .all()
    )
    return _latest_by_logical(rows)


def current_facts(db: Session, project_id: UUID) -> list[FactRevision]:
    rows = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            # D17：冲突事实必须继续进入生成提示词（双口径呈现），gap 只做缺口提示
            FactRevision.status.in_(("candidate", "confirmed", "conflict")),
        )
        .order_by(FactRevision.created_at)
        .all()
    )
    return _latest_by_logical(rows)


def _facts_for_prompt(facts: list[FactRevision]) -> list[FactRevision]:
    # 已确认优先，其次候选；POC 全量给（S1 仅 6 条）
    return sorted(facts, key=lambda f: (0 if f.status == "confirmed" else 1, f.key))


def _resolve_evidence(
    db: Session, project_id: UUID, source_ids: list[str], *, as_of: str | None = None,
    max_blocks: int | None = MAX_EVIDENCE_BLOCKS, include_design_basis: bool = False
) -> tuple[list[SourceBlock], list[str]]:
    """来源块必须属于当前项目；返回 (块列表, 被忽略的 ID)。"""
    if include_design_basis:
        from app.services.design_basis import supplemental_ids
        source_ids = list(source_ids) + supplemental_ids(db, project_id, as_of)
    wanted = []
    seen = set()
    for sid in source_ids:
        s = str(sid)
        if s and s not in seen:
            seen.add(s)
            wanted.append(s)
    if not wanted:
        return [], []
    try:
        uuids = [UUID(s) for s in wanted]
    except (ValueError, TypeError):
        return [], wanted
    rows = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(SourceBlock.id.in_(uuids), Document.project_id == project_id,
                Document.lifecycle_status == 'active',
                Document.classification.in_(('public', 'redacted_allowed')),
                public_source_evidence.usable_condition(as_of))
        .all()
    )
    found = {str(b.id) for b in rows}
    ignored = [s for s in wanted if s not in found]
    by_id = {str(b.id): b for b in rows}
    ordered = [by_id[s] for s in wanted if s in by_id]
    return (ordered[:max_blocks] if max_blocks is not None else ordered), ignored


def _overview_evidence_order(project_ids, research_ids, overview_rows):
    """Reserve the current research and authorized reference before optional old pages.

    All IDs still pass project, lifecycle, classification and date checks in
    _resolve_evidence; the budget cannot silently discard required source input.
    """
    references = [str(sid) for sid, title in overview_rows if str(title).startswith('授权参考：')]
    required = list(dict.fromkeys(references + list(research_ids) + list(project_ids)))
    optional = [str(sid) for sid, _ in overview_rows]
    return list(dict.fromkeys(required + optional)), max(MAX_EVIDENCE_BLOCKS, len(required))


def _filter_sourced_records(db, project_id, rows, as_of=None):
    """Fact/requirement text must not bypass the source lifecycle via its own prompt field.

    Manually authored records without source IDs retain the existing draft workflow;
    explicitly linked records are excluded if ANY linked source is unavailable.
    """
    ids = list(dict.fromkeys(str(s) for row in rows for s in row.source_ids or []))
    valid, _ = _resolve_evidence(db, project_id, ids, as_of=as_of, max_blocks=None)
    usable = {str(b.id) for b in valid}
    kept, excluded = [], []
    for row in rows:
        (kept if all(str(s) in usable for s in row.source_ids or []) else excluded).append(row)
    return kept, excluded


def _segment_reference_issues(blocks, facts):
    counts = {int(n) for f in facts if f.key == 'project_scale' and f.source_ids
              for n in re.findall(r'共(?:分为|分|有)?\s*([1-9]\d?)\s*(?:个)?(?:治理)?(?:河)?段', f.value or '')}
    if len(counts) != 1:
        return []
    count = next(iter(counts))
    return [issue_state.make_issue('INVALID_ENGINEERING_SEGMENT', 'blocker',
                f'工程仅有{count}段，正文出现第{number}段，须核对实际工程对象。', block_id=block['id'])
            for block in blocks for number in re.findall(r'第\s*([1-9]\d*)\s*段', _block_search_text(block))
            if int(number) > count]


def _document_titles(db: Session, blocks: list[SourceBlock]) -> dict[str, str]:
    if not blocks:
        return {}
    version_ids = {b.document_version_id for b in blocks}
    versions = db.query(DocumentVersion).filter(DocumentVersion.id.in_(version_ids)).all()
    doc_ids = {v.document_id for v in versions}
    docs = db.query(Document).filter(Document.id.in_(doc_ids)).all()
    title_by_doc = {d.id: d.title for d in docs}
    doc_by_version = {v.id: v.document_id for v in versions}
    return {
        str(b.id): title_by_doc.get(doc_by_version.get(b.document_version_id), "")
        for b in blocks
    }


# ---------------------------------------------------------------------------
# P04 目录生成
# ---------------------------------------------------------------------------


def _requirement_line(r: RequirementRevision) -> str:
    flags = []
    if r.mandatory:
        flags.append("强制")
    if r.is_disqualifying:
        flags.append("否决")
    if r.score:
        flags.append(f"分值{r.score}")
    quote = _normalize_ws(r.quote or "")[:220]
    return f"- {r.id} | {r.category} | {'/'.join(flags) or '一般'} | {quote}"


def _build_outline_prompt(project: Project, requirements: list[RequirementRevision]) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）编写专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要任何解释。\n"
        "任务：把招标要求组织成 3 个代表章节。\n"
        "硬约束：\n"
        "1. requirement_revision_ids 只能从给定要求列表中选择，禁止编造 ID；\n"
        "2. 每章至少关联 1 条要求，优先覆盖否决项、评分项与强制性资格条件；\n"
        "3. title 不带“第X章”等自动编号，简洁明确；\n"
        "4. objective 用 1-2 句说明本章要回答什么；target_length 为 1200-3000 的整数；\n"
        "5. 必须正好 3 章，order_no 依次为 1/2/3，level 固定为 1。\n"
        '输出结构：{"chapters":[{"title":"...","objective":"...","level":1,'
        '"order_no":1,"target_length":1800,"requirement_revision_ids":["<uuid>", "..."]}]}'
    )
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        "",
        f"可选择的招标要求（共 {len(requirements)} 条，ID 必须原样使用）：",
    ]
    ordered = sorted(requirements, key=lambda r: (0 if _critical(r) else 1, r.category))
    lines.extend(_requirement_line(r) for r in ordered)
    lines.extend(
        [
            "",
            "请生成 3 个代表章节：项目理解与技术路线、重点难点及对策、质量/进度与成果交付。"
            "标题可以微调，但必须正好 3 章。只输出 JSON。",
        ]
    )
    return system, "\n".join(lines)


def _outline_validator(data: dict) -> None:
    chapters = data.get("chapters")
    if not isinstance(chapters, list) or len(chapters) != DEFAULT_CHAPTERS:
        raise ValueError(f"chapters 必须正好 {DEFAULT_CHAPTERS} 章")
    for idx, ch in enumerate(chapters):
        if not isinstance(ch, dict):
            raise ValueError(f"第 {idx + 1} 章不是对象")
        if not str(ch.get("title") or "").strip():
            raise ValueError(f"第 {idx + 1} 章缺少 title")
        ids = ch.get("requirement_revision_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError(f"第 {idx + 1} 章缺少 requirement_revision_ids")


def generate_outline(
    db: Session, user: User, project: Project, chapter_count: int = DEFAULT_CHAPTERS
) -> dict:
    if chapter_count != DEFAULT_CHAPTERS:
        raise err("CHAPTER_COUNT_FIXED", "POC 目录固定生成 3 章", 422)

    existing = db.query(Chapter).filter(Chapter.project_id == project.id).all()
    if any(ch.status != "draft" for ch in existing):
        raise err("OUTLINE_CONFIRMED", "目录已确认，不能重新生成；如需调整请先人工修改章节", 409)

    all_reqs = current_requirements(db, project.id)
    confirmed = [r for r in all_reqs if r.status == "confirmed"]
    warnings: list[str] = []
    if len(confirmed) >= 10:
        whitelist = confirmed
        if len(all_reqs) > len(confirmed):
            warnings.append(
                f"本次只使用 {len(confirmed)} 条已确认要求生成目录；另有 "
                f"{len(all_reqs) - len(confirmed)} 条未确认要求未参与映射。"
            )
    else:
        whitelist = all_reqs
        candidates = [r for r in whitelist if r.status == "candidate"]
        if candidates:
            warnings.append(
                f"含未确认要求 {len(candidates)} 条，仅供 POC 草稿；确认后可重新生成。"
            )
    if not whitelist:
        raise err("NO_REQUIREMENTS", "项目还没有可用的招标要求，请先在 P03 抽取/确认要求", 422)

    by_id = {str(r.id): r for r in whitelist}
    system, prompt = _build_outline_prompt(project, whitelist)
    client = quality_client(AnthropicCompatClient)
    data, usage = _call_json(client, system, prompt, _outline_validator, purpose="outline")

    # 模型调用期间目录可能已被人工确认：返回前重新检查，绝不覆盖已确认目录
    existing = db.query(Chapter).filter(Chapter.project_id == project.id).all()
    if any(ch.status != "draft" for ch in existing):
        raise err(
            "OUTLINE_CONFIRMED",
            "目录在生成期间已被确认，本次生成结果未保存；请刷新后查看当前目录",
            409,
        )
    # 有草稿目录时先清空（只删 draft）
    if existing:
        chapter_ids = [ch.id for ch in existing]
        db.query(ChapterRevision).filter(ChapterRevision.chapter_id.in_(chapter_ids)).delete(
            synchronize_session=False
        )
        db.query(Chapter).filter(Chapter.id.in_(chapter_ids)).delete(synchronize_session=False)

    created: list[Chapter] = []
    default_titles = ["项目理解与技术路线", "重点难点及对策", "质量、进度与成果交付"]
    for idx, raw in enumerate(data["chapters"]):
        title = str(raw.get("title") or "").strip()[:200] or default_titles[idx]
        raw_ids = raw.get("requirement_revision_ids") or []
        valid_ids: list[str] = []
        invalid_ids: list[str] = []
        for value in raw_ids:
            sid = str(value)
            if sid in by_id:
                if sid not in valid_ids:
                    valid_ids.append(sid)
            else:
                invalid_ids.append(sid)
        if invalid_ids:
            warnings.append(
                f"第 {idx + 1} 章模型返回 {len(invalid_ids)} 个不在本次白名单内的要求 ID，已剔除。"
            )
        if not valid_ids:
            warnings.append(f"第 {idx + 1} 章没有映射到有效要求，生成正文时将回退使用项目要求。")
        try:
            target = int(raw.get("target_length") or 1800)
        except (TypeError, ValueError):
            target = 1800
        target = max(800, min(6000, target))
        chapter = Chapter(
            tenant_id=user.tenant_id,
            project_id=project.id,
            parent_id=None,
            title=title,
            level=1,
            order_no=idx + 1,
            objective=str(raw.get("objective") or "").strip()[:2000] or None,
            requirement_revision_ids=valid_ids,
            owner_id=user.id,
            target_length=target,
            status="draft",
            created_by=user.id,
        )
        db.add(chapter)
        created.append(chapter)

    if not any(ch.requirement_revision_ids for ch in created):
        db.rollback()
        raise LLMError("LLM_OUTPUT_INVALID", "模型未能把任何章节映射到白名单要求，请重试")

    db.flush()
    audit.record(
        db,
        user,
        "outline.generate",
        "project",
        project.id,
        {
            "chapter_count": len(created),
            "requirement_pool": len(whitelist),
            "chapter_ids": [str(ch.id) for ch in created],
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
        },
    )
    db.commit()
    for ch in created:
        db.refresh(ch)
    return {
        "chapters": [serialize_chapter(db, ch) for ch in created],
        "warnings": warnings,
        "usage": usage,
    }


def confirm_outline(
    db: Session, user: User, project: Project, chapter_ids: list[UUID]
) -> dict:
    chapters = active_chapters(db, project.id)
    if not chapters:
        raise err("NO_OUTLINE", "目录还不存在，请先生成目录", 409)
    all_ids = {ch.id for ch in chapters}
    given = set(chapter_ids or [])
    if not given or given != all_ids:
        raise err(
            "OUTLINE_INCOMPLETE",
            "必须逐一确认全部章节后才能确认目录",
            422,
            {
                "missing": [str(i) for i in sorted(all_ids - given, key=str)],
                "unknown": [str(i) for i in sorted(given - all_ids, key=str)],
            },
        )
    for ch in chapters:
        if ch.status == "draft":
            ch.status = "confirmed"
    audit.record(
        db,
        user,
        "outline.confirm",
        "project",
        project.id,
        {"chapter_ids": [str(ch.id) for ch in chapters], "confirmed": len(chapters)},
    )
    db.commit()
    return {
        "chapters": [serialize_chapter(db, ch) for ch in chapters],
        "confirmed": len(chapters),
    }


def active_siblings(db: Session, project_id: UUID, parent_id: UUID | None) -> list[Chapter]:
    q = db.query(Chapter).filter(
        Chapter.project_id == project_id, Chapter.archived.is_(False)
    )
    if parent_id is None:
        q = q.filter(Chapter.parent_id.is_(None))
    else:
        q = q.filter(Chapter.parent_id == parent_id)
    return q.order_by(Chapter.order_no, Chapter.created_at).all()


def resequence_siblings(db: Session, chapters: list[Chapter]) -> None:
    """先把同父章节全部改成互不冲突的负数，再写回 1..N（绕开唯一约束）。"""
    for idx, ch in enumerate(chapters):
        ch.order_no = -(idx + 1)
    db.flush()
    for idx, ch in enumerate(chapters):
        ch.order_no = idx + 1
    db.flush()


def update_chapter(db: Session, user: User, chapter: Chapter, body) -> Chapter:
    if chapter.archived:
        raise err("CHAPTER_ARCHIVED", "该章节属于已归档的旧目录，不能再修改", 409)
    if chapter.status == "frozen":
        raise err("CHAPTER_FROZEN", "章节已冻结，不能修改", 409)
    if body.title is not None:
        title = str(body.title).strip()
        if not title:
            raise err("TITLE_REQUIRED", "章节标题不能为空", 422)
        chapter.title = title[:200]
    if body.objective is not None:
        chapter.objective = str(body.objective).strip()[:2000] or None
    if body.target_length is not None:
        value = int(body.target_length)
        if value < 200 or value > 20000:
            raise err("TARGET_LENGTH_INVALID", "目标字数必须在 200-20000 之间", 422)
        chapter.target_length = value
    if body.requirement_revision_ids is not None:
        wanted = [str(x) for x in body.requirement_revision_ids]
        rows = (
            db.query(RequirementRevision)
            .filter(
                RequirementRevision.project_id == chapter.project_id,
                RequirementRevision.status.in_(("candidate", "confirmed")),
            )
            .all()
        )
        allowed = {str(r.id) for r in rows}
        bad = [x for x in wanted if x not in allowed]
        if bad:
            raise err(
                "REQUIREMENT_NOT_IN_PROJECT",
                "关联要求必须属于同一项目且为现行候选/已确认条目",
                422,
                {"invalid_ids": bad},
            )
        chapter.requirement_revision_ids = list(dict.fromkeys(wanted))
    if getattr(body, "order_no", None) is not None:
        siblings = active_siblings(db, chapter.project_id, chapter.parent_id)
        target = max(1, min(int(body.order_no), len(siblings)))
        siblings = [ch for ch in siblings if ch.id != chapter.id]
        siblings.insert(target - 1, chapter)
        resequence_siblings(db, siblings)
    db.commit()
    db.refresh(chapter)
    return chapter


# ---------------------------------------------------------------------------
# 列表 / 序列化
# ---------------------------------------------------------------------------


def _latest_revisions(db: Session, chapter_ids: list[UUID]) -> dict[UUID, ChapterRevision]:
    if not chapter_ids:
        return {}
    rows = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id.in_(chapter_ids))
        # D16 口径：一律取 revision 号最大的版本，绝不按 created_at 取“最新”
        .order_by(ChapterRevision.chapter_id, ChapterRevision.revision.desc())
        .all()
    )
    latest: dict[UUID, ChapterRevision] = {}
    for row in rows:
        latest.setdefault(row.chapter_id, row)
    return latest


def serialize_revision(rev: ChapterRevision, *, include_content: bool = True) -> dict:
    payload = {
        "id": str(rev.id),
        "chapter_id": str(rev.chapter_id),
        "revision": rev.revision,
        "base_revision": rev.base_revision,
        "model": rev.model,
        "prompt_version": rev.prompt_version,
        "status": rev.status,
        "source_state": rev.source_state,
        "input_snapshot": rev.input_snapshot or {},
        "input_tokens": rev.input_tokens,
        "output_tokens": rev.output_tokens,
        "created_by": str(rev.created_by) if rev.created_by else None,
        "created_at": rev.created_at.isoformat() if rev.created_at else None,
        "issues": rev.issues or [],
        "open_questions": rev.open_questions or [],
        "issue_count": len(rev.issues or []),
        "open_question_count": len(rev.open_questions or []),
        "needs_recheck": bool(rev.needs_recheck),
        "sub_outline": rev.sub_outline,
    }
    if include_content:
        content = rev.content_json or {}
        payload["content_json"] = content
        payload["blocks"] = content.get("blocks", [])
        payload["claims"] = content.get("claims", [])
        payload["requirement_responses"] = content.get("requirement_responses", [])
        payload["word_count"] = _word_count(content.get("blocks", []))
        source_ids: set[str] = set()
        fact_ids: set[str] = set()
        for claim in content.get("claims", []):
            source_ids.update(str(x) for x in claim.get("source_ids") or [])
            fact_ids.update(str(x) for x in claim.get("fact_refs") or [])
        payload["citation_count"] = len(source_ids)
        payload["fact_ref_count"] = len(fact_ids)
    return payload


def _word_count(blocks: list) -> int:
    text = []
    for block in blocks:
        t = block.get("type")
        if t in ("heading", "paragraph"):
            text.append(block.get("text") or "")
        elif t == "list":
            text.extend(block.get("items") or [])
        elif t == "table":
            text.extend(block.get("headers") or [])
            for row in block.get("rows") or []:
                text.extend(row or [])
    return len(re.sub(r"\s+", "", "".join(text)))


def serialize_chapter(db: Session, chapter: Chapter, latest: ChapterRevision | None = None) -> dict:
    if latest is None:
        latest = (
            db.query(ChapterRevision)
            .filter(ChapterRevision.chapter_id == chapter.id)
            .order_by(ChapterRevision.revision.desc())
            .first()
        )
    return {
        "id": str(chapter.id),
        "project_id": str(chapter.project_id),
        "parent_id": str(chapter.parent_id) if chapter.parent_id else None,
        "title": chapter.title,
        "level": chapter.level,
        "order_no": chapter.order_no,
        "objective": chapter.objective,
        "requirement_revision_ids": chapter.requirement_revision_ids or [],
        "requirement_count": len(chapter.requirement_revision_ids or []),
        "owner_id": str(chapter.owner_id) if chapter.owner_id else None,
        "target_length": chapter.target_length,
        "generation_kind": document_policy.kind(chapter.title, chapter.section_key),
        "status": chapter.status,
        "archived": bool(chapter.archived),
        # D11：目录来源（评标办法/投标文件格式/历史方案结构/标准章节库）
        "source": chapter.source,
        "section_key": chapter.section_key,
        "created_at": chapter.created_at.isoformat() if chapter.created_at else None,
        "latest_revision": {
            "id": str(latest.id),
            "revision": latest.revision,
            "status": latest.status,
            "source_state": latest.source_state,
            "issue_count": len(latest.issues or []),
            # D17：P06 需要展示问题单执行状态，列表直接带 issues（POC 数据量小）
            "issues": issue_state.normalize_issues(latest.issues or []),
            "open_question_count": len(latest.open_questions or []),
            "needs_recheck": bool(latest.needs_recheck),
            "created_at": latest.created_at.isoformat() if latest.created_at else None,
        }
        if latest
        else None,
    }


def active_chapters(db: Session, project_id: UUID) -> list[Chapter]:
    return (
        db.query(Chapter)
        .filter(Chapter.project_id == project_id, Chapter.archived.is_(False))
        .order_by(Chapter.level, Chapter.order_no, Chapter.created_at)
        .all()
    )


def list_chapters(db: Session, project_id: UUID) -> list[dict]:
    chapters = active_chapters(db, project_id)
    latest = _latest_revisions(db, [ch.id for ch in chapters])
    return [serialize_chapter(db, ch, latest.get(ch.id)) for ch in chapters]


# ---------------------------------------------------------------------------
# P05 章节生成
# ---------------------------------------------------------------------------


def _build_chapter_prompt(
    project: Project,
    chapter: Chapter,
    requirements: list[RequirementRevision],
    facts: list[FactRevision],
    blocks: list[SourceBlock],
    doc_titles: dict[str, str],
    instruction: str | None = None,
    subsections: list[Chapter] | None = None,
    skill_fragment: str | None = None,
    generation_brief: str | None = None,
    blueprint_fragment: str | None = None,
    prior_context: str | None = None,
    topic_requirement: str | None = None,
    sub_outline_text: str | None = None,
    consistency_section: str | None = None,
    scope_section: str | None = None,
    research_section: str | None = None,
    indicator_section: str | None = None,
    recommended_length: int | None = None,
) -> tuple[str, str]:
    length_min, length_max = document_policy.length_bounds(chapter, recommended_length)
    system = (
        "你是水利水电工程投标技术文件（技术标）撰写专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "硬约束：\n"
        "1. 正文中的事实、数值（日期、金额、工期、长度、比例、标准编号等）只能来自给定"
        "“项目事实”或“原文证据”，严禁编造；不确定的写入 open_questions。\n"
        "2. 每个含事实/数值的 block 必须在 claims 中声明：block_id、quote（必须原样出现在"
        "该 block 文本中）、claim_type、source_ids（只能取证据白名单）、fact_refs（只能取"
        "事实白名单）、quote_type（verbatim|paraphrase）。claim_type 用法：\n"
        "   - 投标人自主提出的组织机构、岗位职责、人员配置、工作方法、服务承诺 → "
        "proposed_method，可用“拟/建议/将”，不需要 source_ids/fact_refs；\n"
        "   - 招标文件原文要求/评分标准 → normative_requirement，填 source_ids；\n"
        "   - 项目既有条件/规模/工期/金额/日期 → project_fact，填 fact_refs；\n"
        "   - 公司能力/业绩 → corporate_capability，填 fact_refs。\n"
        "2.0 公开资料引用（工程概况或总体方案中的区域现状、仅区域背景）：凡段落中出现来自公开资料的具体数值"
        "（气温、降水、面积、海拔、人口、产值、年份等），必须在该段 claims 里写一条 "
        "claim_type=regional_background、quote_type=paraphrase、source_ids=[\"public:<来源ID>\"] 的 claim"
        "（来源ID 见【本章公开资料来源】）。统计指标注明统计年度，发布机构与网页信息保留在引用及出处附注中，"
        "正文不反复加“据某网站/按某文件载明”等来源前缀。"
        "没有有效来源的数值将导致该段被拦截并要求重新生成，不得用合同措辞代替具体依据。"
        "公开资料不得用于工程规模、工期、金额、合同范围等合同事实，也不得替代项目事实。\n"
        "2.1 quote_type 规则：quote 是原文逐字摘录（且能在该 block 文本中逐字找到）时标 "
        "verbatim；对外部原文的概括/改写才标 paraphrase；自主拟定的方法无需创建 claim，不能冒充来源概括。paraphrase 的 quote 不得加引号，"
        "且必须挂 source_ids。verbatim 的 quote 必须逐字，不得用同义词替换。\n"
        "2.2 服务范围锁定：本单位承接的工作阶段/任务必须属于给定“合同范围锁定”块，"
        "不得承诺编制可研、初步设计、招标设计、施工图设计等未购买阶段。"
        "收集核验既有已批准成果作为当前阶段输入，不等于新增承接该阶段；说明适用性和资料取得路径。"
        "本单位服务交付节点使用给定服务期限；作为设计对象的工程建设施工总进度与其分别组织。"
        "不得由服务天数推算工程施工工期或施工强度，无依据不填写建设工期。\n"
        "2.3 数值冲突：凡列入“已知冲突清单”的数值，正文必须同时给出总量与分段值，"
        "如实写明“两种口径相差X”，禁止写“一致/吻合/相符”，禁止自行改数或只写一种口径；"
        "采用办法有明确决定时简明写出，不反复解释资料口径或写免责套话。"
        "只有计算与精度依据充分时才判断舍入，不把小差异泛化为实质矛盾。\n"
        "2.4 授权参考稿中的区域或既有调查资料使用historical_reference，必须引用实际原文块；"
        "网上公开背景使用regional_background，必须有有效原文来源；合同规模仍用project_fact及fact_refs，不能混用资料类型。\n"
        "2.5 区域社会经济数据（政府统计公报、县情简介、政府工作报告中的GDP、财政、人口、收入、粮食、面积等）"
        "一律使用claim_type=regional_background并填source_ids（公开来源用public:<来源ID>），不得误标为project_fact；"
        "project_fact仅限本项目合同、规模、工期、招标范围等工程事实，且必须填fact_refs。"
        "把区域统计误标为project_fact会因缺少fact_refs被拦截并要求重新生成。\n"
        "3. source_ids / fact_refs 只能填给定的 UUID；找不到依据的事实列入open_questions，"
        "不得把既有事实改标proposed_method来绕过引用，也不得编造UUID。\n"
        "4. blocks 的 id 用 b1、b2…；基础type为heading/paragraph/list/table；仅提供方法图文目录时允许equation/diagram；"
        "heading 的 level 为 2 或 3。\n"
        "5. requirement_responses 必须覆盖本章每一条要求，coverage 为 "
        "addressed/partial/unaddressed。\n"
        "6. 如果给出“本章二级小节”，必须按顺序用小节标题（heading level=2）标出；"
        "小节篇幅与论述任务及证据相称，解释判断依据、适用条件和措施之间的关系；"
        "不固定段数，不以流程清单、重复内容或虚构现状填充小节。\n"
        f"7. 本章篇幅参考 {length_min}~{length_max} 个字符，随本章类型和材料深度安排；"
        "篇幅不能代替实质响应，证据不足时列清影响，不得为了字数编造或重复。\n"
        "8. 企业真实人员、证书、设备及业绩不得猜写；拟实施计划与采购事实分开，"
        "有合同总周期时可提出明确标为拟定的相对日进度表，不把投标建议冒充采购指定日期；"
        "说明岗位、设备功能或响应安排怎样服务于具体任务，"
        "缺少投标前必备证明时列入open_questions，不用“按项目需要配置”“按合同约定”填空。\n"
        "9. 若给出“前情摘要”，禁止重复其中出现过的表述与要点；确需呼应时只用一句话衔接并指出所在章。\n"
        "10. 禁止元叙述与自证句：不得以“本章…”“本节将…”“响应性说明”开头，不得写"
        "“不替代正式设计文件”“上述数据是编制的基本依据”等免责/自证句；首句直接进入实质内容。\n"
        "11. 占位符不入正文：【待核实】【待确认】只能出现在 open_questions 清单；正文需要该数值时"
        "删除没有依据的语句，并把资料缺口列入open_questions；不得用合同措辞机械替换数字。单段最多 3 个事实引用，"
        "禁止“工程名称：X；编号：Y；地址：Z”式清单罗列；段落长度服从论述需要，不机械限定句数或重复同一格式。\n"
        "12. 像正式方案一样直接叙述事实、问题和工作：去掉反复交代取数过程与资料状态的开场白；"
        "不输出“资料依据不足，本段需重新生成”等内部错误文字。无依据的料场、接口、现状结论不写，"
        "资料缺口列入open_questions。必要技术条件写成可执行的调查、计算、比较和确定路径，"
        "保持条件关系，不靠一句“须结合…确认/以…为准/本节不预设”收尾。"
        "有授权的本项目既有调查资料时据其写出具体问题，不把现状整节改成未来调查计划；"
        "没有现状资料时将待补事项放正文之外，不能用调查承诺或免责段落填满现状。\n"
        "输出结构：\n"
        '{"blocks":[{"id":"b1","type":"heading","level":2,"text":"..."},'
        '{"id":"b2","type":"paragraph","text":"..."},'
        '{"id":"b3","type":"list","ordered":false,"items":["..."]},'
        '{"id":"b4","type":"table","caption":"...","headers":["..."],"rows":[["..."]]}],'
        '"claims":[{"id":"c1","block_id":"b2","quote":"...","quote_type":"verbatim",'
        '"claim_type":"project_fact","source_ids":["<uuid>"],"fact_refs":["<uuid>"]}],'
        '"open_questions":[{"question":"...","block_id":"b2","category":"missing_fact"}],'
        '"requirement_responses":[{"requirement_id":"<uuid>","block_ids":["b2"],'
        '"coverage":"addressed","note":"..."}]}'
    )
    if skill_fragment:
        system = (
            system
            + "\n\n以下【专业能力包】规则与【本章专业指引】优先级高于通用写作偏好；"
            "与前面硬约束冲突时，以更严格的一条为准。\n"
            + skill_fragment
        )

    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        f"本章标题：{chapter.title}",
        f"本章目标：{chapter.objective or '（未填写）'}",
        f"目标字数：{document_policy.effective_target(chapter, recommended_length)} 字"
        f"（本章参考区间 {length_min}~{length_max} 字；资料不足不得靠空话凑字）",
    ]
    if blueprint_fragment:
        lines.extend(["", blueprint_fragment])
    if prior_context:
        lines.extend(["", prior_context])
        lines.extend(
            [
                "以上前情仅供衔接：禁止重复其中的表述与要点；确需引用时用一句话点明所在章。",
            ]
        )
    if topic_requirement:
        lines.extend(["", f"【多主题覆盖要求】{topic_requirement}"])
    if scope_section:
        lines.extend(["", scope_section])
    if consistency_section:
        lines.extend(["", consistency_section])
    if sub_outline_text:
        lines.extend(["", sub_outline_text])
    # D19：工程概况型章节的公开资料来源与使用约束
    if research_section:
        lines.extend(["", research_section])
    # D33/B1：生成前统一的区域背景指标选用卡（在模型写作前给出选定值与统计年度）
    if indicator_section:
        lines.extend(["", indicator_section])
    if subsections:
        lines.extend(["", "本章二级小节（必须按顺序写入正文，heading level=2）："])
        for index, child in enumerate(subsections, start=1):
            lines.append(f"- {index}. {child.title}")
    lines.extend(["", f"本章必须响应的招标要求（共 {len(requirements)} 条）："])
    for r in requirements:
        flags = []
        if r.mandatory:
            flags.append("强制")
        if r.is_disqualifying:
            flags.append("否决")
        if r.score:
            flags.append(f"分值{r.score}")
        lines.append(
            f"- {r.id} | {r.category} | {'/'.join(flags) or '一般'} | "
            f"状态:{r.status} | {_normalize_ws(r.quote or '')} | 来源页ID（source_ids）:{[str(x) for x in (r.source_ids or []) if str(x) in {str(b.id) for b in blocks}]}；要求ID不可用于引用"
        )

    if instruction:
        lines.extend(
            [
                "",
                "【本章修改意见（必须逐条落实；不得因此编造事实或数值）】",
                instruction.strip(),
            ]
        )

    lines.append("")
    if facts:
        lines.append(f"项目事实白名单（fact_refs 只能取以下 ID，共 {len(facts)} 条）：")
        for f in facts:
            value = f.value if f.value is not None else ""
            unit = f" {f.unit}" if f.unit else ""
            cond = json.dumps(f.conditions, ensure_ascii=False) if f.conditions else ""
            if f.key in ('historical_equipment_replay_adoption', 'numeric_basis_adoption'):
                lines.append('  【内部采用控制，不叙述录入/回放/确认过程，不把适用截止日当作真实确认日期】')
            lines.append(
                f"- {f.id} | {f.key} | {f.object_label} | {value}{unit} | "
                f"{f.claim_type} | 状态:{f.status} | {cond}"
            )
    else:
        lines.append("项目事实白名单：无。禁止写任何具体数值、日期、金额、工期。")

    lines.append("")
    if blocks:
        lines.append(f"原文证据白名单（source_ids 只能取以下 ID，共 {len(blocks)} 块）：")
        for b in blocks:
            text = _normalize_ws(b.text or "")[:12000]
            title = doc_titles.get(str(b.id), "")
            hint = ('引用类型historical_reference，source_ids填本行ID；本项目既有调查不冒充新FactRevision'
                    if title.startswith('授权参考：') else
                    '引用类型regional_background，source_ids填本行ID；仅作公开区域背景'
                    if title.startswith('公开检索：') else '')
            lines.append(f"- {b.id} | {title} | 第{b.page_no}页 | {hint} | {text}")
    else:
        lines.append("原文证据白名单：无。禁止写任何引用编号或具体数值。")

    lines.extend(
        [
            "",
            "再次强调：claims 的 source_ids / fact_refs 只能原样复制上面列出的 UUID；"
            "不确定就留空并改用 proposed_method，编造 ID 会被系统剔除并记为 issue。",
            "",
            "请按本章标题写可审阅的技术标正文（简洁响应型文风）。只输出 JSON。",
        ]
    )
    if generation_brief:
        # Keep the selected package's short writing requirements after long source
        # excerpts as well as in the system fragment. This is generation input,
        # not a programmatic deletion of unwanted prose after generation.
        lines.extend(['', '【成稿要求：以下用于生成正文，不抄成正文】', generation_brief.strip()])
    return system, "\n".join(lines)


def _chapter_validator(data: dict, *, asset_catalog=None) -> None:
    blocks = data.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("blocks 必须是非空数组")
    if len(blocks) > 300:
        raise ValueError("blocks 超过 300 个")
    # Export draws explicit org tables. Reject broken parents/cycles while the
    # model can still correct them, rather than discovering them at Word export.
    from app.services.org_diagram import validate_org_table
    for block in blocks:
        if asset_catalog is not None and isinstance(block, dict) and block.get('type') in ('equation', 'diagram'):
            from app.services.method_assets import resolve
            resolve(block, asset_catalog)
        if isinstance(block, dict) and block.get('type') == 'table':
            validate_org_table(block)
    if not any(
        isinstance(b, dict) and b.get("type") in ("paragraph", "list", "table") for b in blocks
    ):
        raise ValueError("blocks 至少需要一个 paragraph/list/table")


def _block_search_text(block: dict) -> str:
    t = block.get("type")
    if t in ('equation', 'diagram'):
        from app.services.method_assets import authored_text
        return authored_text(block)
    if t in ("heading", "paragraph"):
        return block.get("text") or ""
    if t == "list":
        return "\n".join(str(x) for x in (block.get("items") or []))
    if t == "table":
        parts = [block.get("caption") or ""]
        parts.extend(str(x) for x in (block.get("headers") or []))
        for row in block.get("rows") or []:
            parts.extend(str(x) for x in (row or []))
        return "\n".join(parts)
    return ""


def _normalize_blocks(raw_blocks: list, issues: list, *, asset_catalog=None) -> list[dict]:
    blocks: list[dict] = []
    used_ids: set[str] = set()
    for idx, raw in enumerate(raw_blocks):
        if not isinstance(raw, dict):
            issues.append(
                {"code": "INVALID_BLOCK", "severity": "major", "message": f"第 {idx + 1} 个 block 不是对象，已丢弃"}
            )
            continue
        btype = raw.get("type")
        if btype not in BLOCK_TYPES:
            issues.append(
                {
                    "code": "INVALID_BLOCK_TYPE",
                    "severity": "major",
                    "message": f"block 类型 {btype!r} 不受支持，已丢弃",
                }
            )
            continue
        bid = str(raw.get("id") or f"b{idx + 1}")
        if bid in used_ids:
            bid = f"b{idx + 1}"
            while bid in used_ids:
                bid += "_"
        used_ids.add(bid)

        if btype in ('equation', 'diagram'):
            from app.services.method_assets import resolve
            block = resolve({**raw, 'id': bid}, asset_catalog or {})
            blocks.append(block)
        elif btype == "heading":
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            level = raw.get("level", 2)
            try:
                level = max(2, min(3, int(level)))
            except (TypeError, ValueError):
                level = 2
            blocks.append({"id": bid, "type": "heading", "level": level, "text": text[:200]})
        elif btype == "paragraph":
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            blocks.append({"id": bid, "type": "paragraph", "text": text[:10000]})
        elif btype == "list":
            items = [str(x).strip() for x in (raw.get("items") or []) if str(x).strip()]
            if not items:
                continue
            blocks.append(
                {
                    "id": bid,
                    "type": "list",
                    "ordered": bool(raw.get("ordered", False)),
                    "items": items[:100],
                }
            )
        else:  # table
            headers = [str(x).strip() for x in (raw.get("headers") or []) if str(x).strip()]
            if not headers:
                issues.append(
                    {"code": "INVALID_TABLE", "severity": "major", "block_id": bid, "message": "表格缺少表头，已丢弃"}
                )
                continue
            rows = []
            for ridx, row in enumerate(raw.get("rows") or []):
                if not isinstance(row, list) or len(row) != len(headers):
                    issues.append(
                        {
                            "code": "INVALID_TABLE_ROW",
                            "severity": "minor",
                            "block_id": bid,
                            "message": f"表格第 {ridx + 1} 行列数与表头不一致，已丢弃该行",
                        }
                    )
                    continue
                rows.append([str(x) for x in row])
            blocks.append(
                {
                    "id": bid,
                    "type": "table",
                    "caption": str(raw.get("caption") or "").strip()[:300],
                    "headers": headers[:12],
                    "rows": rows[:200],
                }
            )
    return blocks


def _expand_public_aliases(
    data_json: dict, alias_map: dict[str, list[str]], block_whitelist: set[str] | None = None
) -> int:
    """D19：把 claims 里的 `public:<来源ID>` 展开成真实证据块 ID，原别名留在 public_source_ids。

    展开后所有既有校验（白名单/数值/verbatim 反查）无需改动即可生效；
    别名本身保留，供导出与页面展示"这条来自哪个公开页面"。
    `public:<证据块ID>` 是模型常见误写：块确属本次证据白名单时映射回该块本身，
    未知 UUID 仍被拒绝，不放松引用回链。
    """
    if not alias_map and not block_whitelist:
        return 0
    block_aliases = {}
    for alias, ids in alias_map.items():
        for bid in ids:
            block_aliases.setdefault(str(bid), []).append(alias)
    expanded = 0
    claims = data_json.get("claims")
    if not isinstance(claims, list):
        return 0
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        raw_ids = claim.get("source_ids")
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        if not isinstance(raw_ids, list):
            continue
        kept: list[str] = []
        aliases: list[str] = [str(x) for x in (claim.get("public_source_ids") or []) if str(x)]
        for value in raw_ids:
            sid = str(value)
            # 仅识别本次取证提供的确切来源ID；不猜测任何未知UUID。
            if not sid.startswith('public:') and f'public:{sid}' in alias_map:
                sid = f'public:{sid}'
            if sid.startswith("public:"):
                if sid in alias_map:
                    for bid in alias_map[sid]:
                        if bid not in kept:
                            kept.append(bid)
                    if sid not in aliases:
                        aliases.append(sid)
                    expanded += 1
                else:
                    block_id = sid[len("public:") :]
                    if block_whitelist and block_id in block_whitelist:
                        if block_id not in kept:
                            kept.append(block_id)
                        for alias in block_aliases.get(block_id, []):
                            if alias not in aliases:
                                aliases.append(alias)
                        expanded += 1
                continue
            if sid not in kept:
                kept.append(sid)
            for alias in block_aliases.get(sid, []):
                if alias not in aliases:
                    aliases.append(alias)
        claim["source_ids"] = kept
        if aliases:
            claim["public_source_ids"] = aliases
    return expanded


def _normalize_claims(
    raw_claims: list,
    blocks: list[dict],
    source_whitelist: set[str],
    fact_whitelist: set[str],
    issues: list,
    source_texts: dict[str, str] | None = None,
    fact_texts: dict[str, str] | None = None,
    fact_source_map: dict[str, list[str]] | None = None,
) -> list[dict]:
    block_map = {b["id"]: b for b in blocks}
    claims: list[dict] = []
    if not isinstance(raw_claims, list):
        raw_claims = [raw_claims] if isinstance(raw_claims, dict) else []
    for idx, raw in enumerate(raw_claims):
        if not isinstance(raw, dict):
            issues.append(
                {"code": "INVALID_CLAIM", "severity": "major", "message": f"第 {idx + 1} 条 claim 不是对象，已丢弃"}
            )
            continue
        block_id = str(raw.get("block_id") or "")
        block = block_map.get(block_id)
        quote = str(raw.get("quote") or "").strip()
        if block is None:
            issues.append(
                {
                    "code": "INVALID_BLOCK_REF",
                    "severity": "major",
                    "message": f"claim 引用了不存在的 block {block_id!r}，已丢弃",
                }
            )
            continue
        if raw.get('quote_scope') is not None:
            if raw['quote_scope'] != 'block' or raw.get('quote_type') != 'paraphrase':
                issues.append({'code': 'CLAIM_SCOPE_INVALID', 'severity': 'major', 'block_id': block_id,
                    'message': '整块引用必须显式使用quote_scope=block及quote_type=paraphrase，不能冒充原文摘录。'})
                continue
            # The model explicitly selects the block as its paraphrase scope;
            # the server supplies its exact text, not an invented quotation.
            quote = _block_search_text(block).strip()
        if not quote:
            issues.append(
                {
                    "code": "CLAIM_QUOTE_MISSING",
                    "severity": "major",
                    "block_id": block_id,
                    "message": "claim 缺少 quote，已丢弃",
                }
            )
            continue
        quote_type = str(raw.get("quote_type") or "verbatim").strip().lower()
        if quote_type not in ("verbatim", "paraphrase"):
            issues.append(
                {
                    "code": "CLAIM_QUOTE_TYPE_INVALID",
                    "severity": "major",
                    "block_id": block_id,
                    "message": f"quote_type {quote_type!r} 不受支持，已按 verbatim 校验",
                }
            )
            quote_type = "verbatim"
        if quote_type == "paraphrase":
            # Reject an entire paraphrase presented as a direct quotation.
            # Policy names and named programmes may legitimately contain
            # quotation marks inside an otherwise unquoted factual sentence.
            wrapped = any(quote.startswith(left) and quote.endswith(right)
                          for left, right in (("“", "”"), ('"', '"'), ("「", "」"), ("『", "』")))
            if wrapped:
                issues.append(
                    {
                        "code": "CLAIM_PARAPHRASE_QUOTED",
                        "severity": "major",
                        "block_id": block_id,
                        "message": "paraphrase（作者概括）不得使用引号冒充原文摘录，已丢弃该 claim",
                    }
                )
                continue
        elif _normalize_ws(quote) not in _normalize_ws(_block_search_text(block)):
            issues.append(
                {
                    "code": "CLAIM_QUOTE_MISMATCH",
                    "severity": "major",
                    "block_id": block_id,
                    "message": "verbatim claim 的 quote 未在对应 block 原文中逐字出现，已丢弃",
                }
            )
            continue

        claim_type = str(raw.get("claim_type") or "proposed_method")
        if claim_type not in CLAIM_TYPES:
            issues.append(
                {
                    "code": "INVALID_CLAIM_TYPE",
                    "severity": "major",
                    "block_id": block_id,
                    "message": f"claim_type {claim_type!r} 不受支持，已按 proposed_method 处理",
                }
            )
            claim_type = "proposed_method"

        raw_sources = raw.get("source_ids") or []
        if isinstance(raw_sources, str):
            raw_sources = [raw_sources]
        if not isinstance(raw_sources, list):
            raw_sources = []
        raw_facts = raw.get("fact_refs")
        if raw_facts is None:
            raw_facts = raw.get("fact_revision_ids")
        if raw_facts is None:
            raw_facts = raw.get("fact_ids")
        if isinstance(raw_facts, str):
            raw_facts = [raw_facts]
        if not isinstance(raw_facts, list):
            raw_facts = []

        source_ids = list(dict.fromkeys(str(x) for x in raw_sources if str(x)))
        fact_refs = list(dict.fromkeys(str(x) for x in raw_facts if str(x)))
        # Typed alias only when already named as a valid fact_ref with known provenance.
        # Unknown UUIDs and facts from other projects are never resolved here.
        typed_aliases = [sid for sid in source_ids if sid in fact_refs and sid in fact_whitelist
                         and (fact_source_map or {}).get(sid)]
        if typed_aliases:
            source_ids = [sid for sid in source_ids if sid not in typed_aliases]
            issues.append(issue_state.make_issue('CLAIM_SOURCE_FACT_ALIAS_RESOLVED', 'minor',
                '来源槽位中的已知事实ID已按同段有效fact_ref关联到其原文来源。', status='verified',
                block_id=block_id, detail={'fact_ids': typed_aliases}))
        bad_sources = [x for x in source_ids if x not in source_whitelist]
        bad_facts = [x for x in fact_refs if x not in fact_whitelist]
        if bad_sources:
            issues.append(
                {
                    "code": "INVALID_SOURCE_ID",
                    "severity": "major",
                    "block_id": block_id,
                    "message": f"{len(bad_sources)} 个 citation 不在本次输入白名单，已剔除",
                    "detail": {"invalid_ids": bad_sources},
                }
            )
        if bad_facts:
            issues.append(
                {
                    "code": "INVALID_FACT_REF",
                    "severity": "major",
                    "block_id": block_id,
                    "message": f"{len(bad_facts)} 个 fact_ref 不在本次输入白名单，已剔除",
                    "detail": {"invalid_ids": bad_facts},
                }
            )
        source_ids = [x for x in source_ids if x in source_whitelist]
        fact_refs = [x for x in fact_refs if x in fact_whitelist]
        if (claim_type == 'proposed_method' and not source_ids and not fact_refs
                and not _numbers_in(_block_search_text(block))):
            # 仅省略无数值的纯方法引文；含数字的声明继续保留，供后续审计定位。
            continue

        # 事实引用可反查其来源块：用于给 paraphrase 补 source_ids / 降级后仍有来源
        if fact_refs and fact_source_map:
            derived = []
            for fid in fact_refs:
                derived.extend(str(x) for x in (fact_source_map.get(fid) or []))
            for sid in derived:
                if sid not in source_ids:
                    source_ids.append(sid)
        if claim_type in SOURCE_REQUIRED_CLAIM_TYPES and not source_ids:
            issues.append({'code': 'CLAIM_MISSING_SOURCE', 'severity': 'major', 'block_id': block_id,
                           'message': f'{claim_type} 类 claim 缺少有效引用来源'})
        if quote_type == "paraphrase" and not source_ids and not (
                raw.get('quote_scope') == 'block' and claim_type == 'proposed_method'):
            issues.append(
                {
                    "code": "CLAIM_PARAPHRASE_NO_SOURCE",
                    "severity": "major",
                    "block_id": block_id,
                    "message": "paraphrase（作者概括）必须挂 source_ids 指出来源页，已丢弃该 claim",
                }
            )
            continue
        # D17：verbatim 不仅要出现在正文 block 中，还必须逐字出现在所引来源块/事实原文中。
        # 只引用事实、但 quote 是概括时，降级为 paraphrase（保留事实引用与来源），不丢弃。
        if quote_type == "verbatim" and (source_ids or fact_refs):
            quote_norm = _normalize_ws(quote)
            source_norm = [(source_texts or {}).get(sid, "") for sid in source_ids]
            fact_norm = [(fact_texts or {}).get(fid, "") for fid in fact_refs]
            corpus = source_norm + fact_norm
            if corpus and not any(quote_norm and quote_norm in text for text in corpus):
                if source_ids:
                    quote_type = "paraphrase"
                    issues.append(
                        {
                            "code": "CLAIM_VERBATIM_DOWNGRADED",
                            "severity": "major",
                            "block_id": block_id,
                            "message": "verbatim claim 的 quote 未逐字出现在来源原文中，已降级为 paraphrase（作者概括，保留 source_ids）",
                            "detail": {"source_ids": source_ids, "fact_refs": fact_refs},
                        }
                    )
                else:
                    issues.append(
                        {
                            "code": "CLAIM_QUOTE_NOT_IN_SOURCE",
                            "severity": "major",
                            "block_id": block_id,
                            "message": "verbatim claim 的 quote 未逐字出现在所引来源块/事实原文中，已丢弃",
                            "detail": {"source_ids": source_ids, "fact_refs": fact_refs},
                        }
                    )
                    continue
        public_ids = [str(x) for x in (raw.get("public_source_ids") or []) if str(x)]
        if claim_type in FACT_REQUIRED_CLAIM_TYPES and not fact_refs and not public_ids:
            issues.append(
                {
                    "code": "CLAIM_MISSING_FACT",
                    "severity": "major",
                    "block_id": block_id,
                    "message": f"{claim_type} 类 claim 缺少有效事实引用",
                }
            )

        claims.append(
            {
                "id": str(raw.get("id") or f"c{idx + 1}"),
                "block_id": block_id,
                "quote": quote[:10000],
                "quote_type": quote_type,
                "claim_type": claim_type,
                "source_ids": source_ids,
                "fact_refs": fact_refs,
                # D19：公开资料引用（已展开成证据块 ID，这里留原始 public:<ID> 供展示/追溯）
                **(
                    {"public_source_ids": public_ids} if public_ids else {}
                ),
            }
        )
    return claims


def _normalize_responses(
    raw_responses: list,
    requirement_whitelist: set[str],
    block_map: dict[str, dict],
    issues: list,
) -> list[dict]:
    responses: list[dict] = []
    seen: set[str] = set()
    if not isinstance(raw_responses, list):
        raw_responses = [raw_responses] if isinstance(raw_responses, dict) else []
    for idx, raw in enumerate(raw_responses):
        if not isinstance(raw, dict):
            issues.append(
                {"code": "INVALID_REQUIREMENT_RESPONSE", "severity": "major", "message": f"第 {idx + 1} 条要求响应不是对象"}
            )
            continue
        rid = str(raw.get("requirement_id") or raw.get("requirement_revision_id") or "")
        if rid not in requirement_whitelist:
            issues.append(
                {
                    "code": "INVALID_REQUIREMENT_ID",
                    "severity": "major",
                    "message": "requirement_responses 引用了不在本章白名单的要求 ID，已丢弃",
                    "detail": {"requirement_id": rid},
                }
            )
            continue
        coverage = str(raw.get("coverage") or "")
        if coverage not in COVERAGE_VALUES:
            issues.append(
                {
                    "code": "INVALID_COVERAGE",
                    "severity": "minor",
                    "message": f"要求 {rid} 的 coverage {coverage!r} 不合法，已按 partial 处理",
                }
            )
            coverage = "partial"
        raw_block_ids = raw.get("block_ids") or []
        if isinstance(raw_block_ids, str):
            raw_block_ids = [raw_block_ids]
        if not isinstance(raw_block_ids, list):
            raw_block_ids = []
        block_ids = []
        for bid in raw_block_ids:
            sid = str(bid)
            if sid in block_map and sid not in block_ids:
                block_ids.append(sid)
            else:
                issues.append(
                    {
                        "code": "INVALID_RESPONSE_BLOCK",
                        "severity": "minor",
                        "message": f"要求响应引用了不存在的 block {sid!r}，已剔除",
                    }
                )
        if coverage in ("addressed", "partial") and not block_ids:
            issues.append(
                {
                    "code": "RESPONSE_WITHOUT_BLOCK",
                    "severity": "major",
                    "message": f"要求 {rid} 标记为 {coverage} 但没有有效 block，已丢弃该响应",
                }
            )
            continue
        if rid in seen:
            continue
        seen.add(rid)
        responses.append(
            {
                "requirement_id": rid,
                "block_ids": block_ids,
                "coverage": coverage,
                "note": str(raw.get("note") or "")[:2000],
            }
        )
    for rid in requirement_whitelist - seen:
        issues.append(
            {
                "code": "REQUIREMENT_UNRESPONDED",
                "severity": "minor",
                "message": f"本章要求 {rid} 没有给出覆盖说明",
                "detail": {"requirement_id": rid},
            }
        )
    return responses


def _adopted_table_quote(block: dict, normalized_source: str) -> str:
    """Pick a verbatim fragment present in both the model table block and source text."""
    block_text = _normalize_ws(_block_search_text(block))
    candidates = [str(block.get("caption") or "")]
    candidates.extend(str(x) for x in (block.get("headers") or []))
    for row in block.get("rows") or []:
        candidates.extend(str(cell) for cell in (row or []))
    for value in sorted(candidates, key=len, reverse=True):
        quote = _normalize_ws(value)
        if len(quote) >= 2 and quote in block_text and quote in normalized_source:
            return quote
    return ""


def _bind_adopted_table_sources(
    claims: list[dict],
    blocks: list[dict],
    resource: dict | None,
    source_text: str,
) -> list[dict]:
    """Programmatically bind an adopted, hash-verified source to an exact-match table.

    Only table blocks whose adopted projection equals the adopted original are
    eligible. A claim is bound only when its quote exists verbatim in that source
    text; when the model supplied no usable claim for the block, one verbatim
    claim is synthesized from a cell that exists in both the block and source.
    No global number whitelist is relaxed and non-matching tables are untouched.
    """
    if not resource:
        return []
    from app.services.section_generation import exact_resource_table_blocks

    matched = exact_resource_table_blocks({"blocks": blocks}, resource)
    source_id = str(resource.get("source_id") or "")
    normalized_source = _normalize_ws(source_text or "")
    if not matched or not source_id or not normalized_source:
        return []
    matched_ids = {block["id"] for block in matched}
    bindings: list[dict] = []
    for claim in claims:
        block_id = claim.get("block_id")
        if block_id not in matched_ids:
            continue
        if source_id in (claim.get("source_ids") or []):
            bindings.append({"claim_id": claim.get("id"), "block_id": block_id,
                             "mode": "already_bound"})
            continue
        quote = _normalize_ws(claim.get("quote") or "")
        if quote and quote in normalized_source:
            claim.setdefault("source_ids", []).append(source_id)
            claim["adopted_source_binding"] = True
            bindings.append({"claim_id": claim.get("id"), "block_id": block_id,
                             "mode": "bound_existing_quote"})
    for block in matched:
        if any(source_id in (claim.get("source_ids") or [])
               and claim.get("block_id") == block["id"] for claim in claims):
            continue
        quote = _adopted_table_quote(block, normalized_source)
        if not quote:
            continue
        existing = {str(claim.get("id")) for claim in claims}
        claim_id = f"adopted_{block['id']}"
        suffix = 1
        while claim_id in existing:
            suffix += 1
            claim_id = f"adopted_{block['id']}_{suffix}"
        claims.append({
            "id": claim_id,
            "block_id": block["id"],
            "quote": quote,
            "quote_type": "verbatim",
            "claim_type": "historical_reference",
            "source_ids": [source_id],
            "fact_refs": [],
            "adopted_source_binding": True,
        })
        bindings.append({"claim_id": claim_id, "block_id": block["id"],
                         "mode": "synthesized_verbatim_claim", "quote": quote})
    return bindings


def _allowed_number_corpus(
    requirements: list[RequirementRevision],
    facts: list[FactRevision],
    blocks: list[SourceBlock],
    project: Project,
    chapter: Chapter,
) -> set[str]:
    texts = [project.name or "", project.summary or "", chapter.title or "", chapter.objective or ""]
    for r in requirements:
        texts.append(r.quote or "")
        texts.append(r.interpretation or "")
    for f in facts:
        texts.append(f.value or "")
        texts.append(f.object_label or "")
    for b in blocks:
        texts.append(b.text or "")
    allowed: set[str] = set()
    for text in texts:
        for tok in _numbers_in(text):
            allowed.add(_normalize_number(tok))
    return allowed


def _sanitize_numbers(
    blocks: list[dict],
    claims: list[dict],
    facts: list[FactRevision],
    evidence_blocks: list[SourceBlock],
    global_allowed: set[str],
    issues: list,
    open_questions: list,
    consistency_numbers_by_fact: dict[str, set[str]] | None = None,
    extra_source_numbers: dict[str, set[str]] | None = None,
    diagnostic: list | None = None,
    adopted_resources: list[dict] | None = None,
    proposed_plan_blocks: list[dict] | None = None,
) -> dict[str, dict[str, str]]:
    """数值校验：必须由“该段引用的”事实/原文支撑。

    - 不在任何事实/证据中的数值 → FABRICATED_NUMBER（编造）；
    - 在项目资料中出现、但不在该段引用的来源/事实中 → UNSUPPORTED_BY_CITED_SOURCE；
    - 该段有数值但没有任何有效 citation/fact_ref → NUMERIC_BLOCK_UNSOURCED。
    以上数值先替换为内部标记；修复失败时隔离整句，保留重生成阻断项。
    返回 block_id -> {原始数值: 原因}。
    """
    fact_numbers = {
        str(f.id): {_normalize_number(x) for x in _numbers_in(f.value or "")} for f in facts
    }
    source_numbers = {
        str(b.id): {_normalize_number(x) for x in _numbers_in(b.text or "")}
        for b in evidence_blocks
    }
    fact_texts = {str(f.id): (f.value or '') for f in facts if getattr(f, 'key', '') == 'project_scale'}
    fact_segments = {str(f.id): str((getattr(f, 'conditions', None) or {}).get('segment', '')) for f in facts}
    source_texts = {str(b.id): (b.text or '') for b in evidence_blocks}
    # D19：`public:<来源ID>` 这类非 UUID 引用（公开资料别名）在此补上其数值集合
    for alias, numbers in (extra_source_numbers or {}).items():
        source_numbers.setdefault(str(alias), set()).update(numbers)
    refs_by_block: dict[str, dict[str, set[str]]] = {}
    for claim in claims:
        entry = refs_by_block.setdefault(claim["block_id"], {"sources": set(), "facts": set()})
        entry["sources"].update(str(x) for x in (claim.get("source_ids") or []))
        entry["facts"].update(str(x) for x in (claim.get("fact_refs") or []))

    consistency_numbers_by_fact = consistency_numbers_by_fact or {}
    local_allowed: dict[str, set[str]] = {}
    for block_id, refs in refs_by_block.items():
        nums: set[str] = set()
        for fid in refs["facts"]:
            nums |= fact_numbers.get(fid, set())
            # D17：引用冲突组内任一事实时，允许写服务端算出的合计/差值/双口径
            nums |= consistency_numbers_by_fact.get(fid, set())
        for sid in refs["sources"]:
            nums |= source_numbers.get(sid, set())
        local_allowed[block_id] = nums

    redacted_by_block: dict[str, dict[str, str]] = {}
    adopted_columns = {}
    if adopted_resources:
        from app.services.section_generation import exact_resource_table_blocks, DISPLAY_COLUMNS
        for resource in adopted_resources:
            if not resource:
                continue
            for table in exact_resource_table_blocks({'blocks':blocks}, resource):
                names=[str(x).strip() for x in table.get('headers',[])]
                columns={names.index(DISPLAY_COLUMNS.get(col,col)) for col in resource['columns']}
                adopted_columns[table['id']]=(str(resource['source_id']),columns)
    plan_context = proposed_plan_blocks if proposed_plan_blocks is not None else blocks
    proposed_limit = proposed_schedule.duration(evidence_blocks) if any(
        proposed_schedule.validated(b,evidence_blocks) for b in plan_context) else None
    for block in blocks:
        btype = block.get("type")
        if btype == "heading":
            continue
        if proposed_schedule.validated(block, evidence_blocks):
            continue
        refs = refs_by_block.get(block["id"])
        has_refs = bool(refs and (refs["sources"] or refs["facts"]))
        allowed = local_allowed.get(block["id"], set())
        original_text = _block_search_text(block)
        redacted: dict[str, str] = {}
        cited_texts = ([fact_texts.get(fid, '') for fid in (refs or {}).get('facts', [])]
                       + [source_texts.get(sid, '') for sid in (refs or {}).get('sources', [])])
        counts = {int(n) for text in cited_texts
                  for n in re.findall(r'共(?:分为|分|有)?\s*([1-9]\d?)\s*(?:个)?(?:治理)?(?:河)?段', text)}
        segment_count = next(iter(counts)) if len(counts) == 1 else 0
        local_segments = {int(fact_segments[fid]) for fid in (refs or {}).get('facts', [])
                          if fact_segments.get(fid, '').isdigit() and int(fact_segments[fid]) > 0}

        def substitute(text):
            spans = {(m.start(1), m.end(1)) for m in re.finditer(r'第\s*([1-9]\d*)\s*段', text)
                     if 1 <= int(m.group(1)) <= segment_count or int(m.group(1)) in local_segments}
            labels = _internal_label_number_spans(text)
            labels += proposed_schedule.reference_spans(text,proposed_limit)
            return _NUMBER_RE.sub(lambda match: match.group(0)
                if match.span() in spans or any(start <= match.start() and match.end() <= end for start, end in labels)
                else repl(match), text)

        def repl(match):
            tok = match.group(0)
            normalized = _normalize_number(tok)
            if normalized in allowed:
                return tok
            if normalized not in global_allowed:
                reason = "fabricated"
            elif has_refs:
                reason = "unsupported"
            else:
                reason = "unclaimed"
            redacted.setdefault(tok, reason)
            return FABRICATED_MARK

        if btype == "paragraph":
            block["text"] = substitute(block.get("text") or "")
        elif btype in ('equation', 'diagram'):
            # Constants in the frozen mathematical AST are not project quantities.
            # Every model-authored caption, condition and node label remains checked.
            for field in ('caption', 'applicability'):
                block[field] = substitute(block.get(field) or '')
            for node in block.get('nodes', []):
                node['label'] = substitute(node.get('label') or '')
        elif btype == "list":
            new_items = []
            for item in block.get("items") or []:
                match = _LIST_PREFIX_RE.match(item)
                prefix, body = (match.group(1), match.group(2)) if match else ("", item)
                new_items.append(prefix + substitute(body))
            block["items"] = new_items
        elif btype == "table":
            headers = block.get("headers") or []
            # “序号/编号”列是行号，不是事实数值，跳过扫描（否则 4/6/7 会被误判为编造）
            sequence_cols = {
                i for i, h in enumerate(headers) if _SEQUENCE_HEADER_RE.search(str(h or ""))
            }
            original_allowed=allowed
            adopted=adopted_columns.get(block['id'])
            extra_allowed=set()
            if adopted:
                for fid in (refs or {}).get('facts',[]):
                    # The adoption fact records a decision/count, not added attributes.
                    if fid not in {str(r.get('adoption_fact_id')) for r in adopted_resources or []}:
                        extra_allowed |= fact_numbers.get(fid,set()) | consistency_numbers_by_fact.get(fid,set())
                for sid in (refs or {}).get('sources',[]):
                    if sid!=adopted[0]:extra_allowed |= source_numbers.get(sid,set())
            allowed=extra_allowed if adopted else original_allowed
            block["headers"] = [_NUMBER_RE.sub(repl, h) for h in headers]
            new_rows=[]
            for row in block.get('rows')or[]:
                new_row=[]
                for i,cell in enumerate(row):
                    allowed=original_allowed if not adopted or i in adopted[1] else extra_allowed
                    new_row.append(cell if i in sequence_cols else substitute(cell))
                new_rows.append(new_row)
            block['rows']=new_rows
            allowed=original_allowed
        if not redacted:
            continue
        redacted_by_block[block["id"]] = redacted
        if diagnostic is not None:
            diagnostic.append({
                "block_id": block["id"],
                "block_type": btype,
                "block_text": original_text,
                "redacted": dict(redacted),
                "cited_fact_ids": sorted(refs["facts"]) if refs else [],
                "cited_source_ids": sorted(refs["sources"]) if refs else [],
                "allowed_numbers": sorted(allowed),
                "global_allowed_numbers": sorted(global_allowed),
                "cited_fact_numbers": {
                    fid: sorted(fact_numbers.get(fid, set()))
                    for fid in (refs["facts"] if refs else [])
                },
                "cited_source_numbers": {
                    sid: sorted(source_numbers.get(sid, set()))
                    for sid in (refs["sources"] if refs else [])
                },
            })
        by_reason: dict[str, list[str]] = {}
        for tok, reason in redacted.items():
            by_reason.setdefault(reason, []).append(tok)
        code_by_reason = {
            "fabricated": "FABRICATED_NUMBER",
            "unsupported": "UNSUPPORTED_BY_CITED_SOURCE",
            "unclaimed": "NUMERIC_BLOCK_UNSOURCED",
        }
        message_by_reason = {
            "fabricated": "正文数值 {nums} 未在项目事实或原文证据中找到依据，无依据语句已隔离，须重新生成。",
            "unsupported": "正文数值 {nums} 在项目资料中出现，但不在该段引用的来源/事实中，无依据语句已隔离，须重新生成。",
            "unclaimed": "该段含数值 {nums} 但未声明任何有效 citation/fact_ref，无依据语句已隔离，须重新生成。",
        }
        for reason, tokens in by_reason.items():
            unique = list(dict.fromkeys(tokens))
            issues.append(
                {
                    "code": code_by_reason[reason],
                    "severity": "blocker",
                    "block_id": block["id"],
                    "message": message_by_reason[reason].format(nums=", ".join(unique)),
                    "detail": {"numbers": unique, "reason": reason},
                }
            )
            for num in unique:
                open_questions.append(
                    {
                        "question": f"正文中的数值“{num}”缺少所引来源/事实支撑，已移除；请补充依据或改写。",
                        "block_id": block["id"],
                        "category": "missing_fact",
                        "severity": "major",
                    }
                )
    return redacted_by_block


def _normalize_terminal_punctuation(blocks):
    for block in blocks:
        if block.get('type') == 'paragraph':
            block['text'] = re.sub(r'([。！？；])\1+', r'\1', block.get('text') or '')


def _clean_replacement_text(text: str) -> str:
    """清理数值替换后的重复短语，保证句子完整通顺（D17 / T07）。

    典型：``按招标文件载明的服务期限按招标文件载明`` → ``按招标文件载明的服务期限``；
    ``按招标文件载明按招标文件载明`` → ``按招标文件载明``；``的的`` → ``的``。
    """
    value = _UNIT_AFTER_MARK_RE.sub(TEXT_REPLACEMENT, text)
    value = value.replace(FABRICATED_MARK, TEXT_REPLACEMENT)
    # 重复的“按招标文件载明”（中间夹着名词时保留名词）
    value = re.sub(
        rf"{TEXT_REPLACEMENT}的([一-龥]{{1,12}}){TEXT_REPLACEMENT}",
        rf"{TEXT_REPLACEMENT}的\1",
        value,
    )
    value = re.sub(rf"(?:{TEXT_REPLACEMENT}){{2,}}", TEXT_REPLACEMENT, value)
    value = value.replace("的的", "的")
    # 粘连标点（“，按招标文件载明。” 前后多余顿号）
    value = re.sub(r"([，、；])\s*(?:，|、|；)", r"\1", value)
    return value


def _finalize_placeholders(blocks: list[dict]) -> int:
    """Remove whole unsupported sentences, never splice a contract phrase into a numeric slot.

    Empty blocks/cells carry an explicit draft-only failure note. Caller retains a blocking issue.
    """
    changed = 0

    def _fix(text: str) -> str:
        nonlocal changed
        if FABRICATED_MARK not in text:
            return text
        changed += text.count(FABRICATED_MARK)
        sentences = re.split(r'(?<=[。！？；\n])', text)
        kept = ''.join(s for s in sentences if FABRICATED_MARK not in s).strip()
        return kept or REGEN_REQUIRED_TEXT

    for block in blocks:
        btype = block.get("type")
        if btype in ("heading", "paragraph"):
            block["text"] = _fix(str(block.get("text") or ""))
        elif btype in ("equation", "diagram"):
            # 方法资产的公式/图示本体不可改写；模型写的图题、适用条件和流程节点文字
            # 同样可能含无依据数值，清洗后若清空即成为失败块（B2 统一处理）。
            for field in ("caption", "applicability"):
                if block.get(field):
                    block[field] = _fix(str(block.get(field)))
            for node in block.get("nodes") or []:
                if isinstance(node, dict) and node.get("label"):
                    node["label"] = _fix(str(node["label"]))
        elif btype == "list":
            block["items"] = [_fix(str(item)) for item in (block.get("items") or [])]
        elif btype == "table":
            if block.get("caption"):
                block["caption"] = _fix(str(block.get("caption")))
            block["headers"] = [_fix(str(item)) for item in (block.get("headers") or [])]
            block["rows"] = [
                [_fix(str(cell)) for cell in (row or [])] for row in (block.get("rows") or [])
            ]
    return changed


def _section_position_index(blocks: list[dict]) -> dict[str, tuple[tuple[int, str], int]]:
    """Map block id -> ((heading occurrence, normalized heading), ordinal in section).

    B2 锚定算法：先取“最近前置标题文本”，再取该标题在全文中的出现序号（避免同名标题
    串位），最后取该节内非标题块序号（从 1 起）。标题块本身不参与失效块处理，
    因此必须保留的标题不会被删除或替换。
    """
    positions: dict[str, tuple[tuple[int, str], int]] = {}
    occurrence = 0
    heading = ""
    ordinal = 0
    for block in blocks:
        if not isinstance(block, dict):
            continue
        block_id = str(block.get("id") or "")
        if not block_id:
            continue
        if block.get("type") == "heading":
            occurrence += 1
            heading = _normalize_ws(block.get("text") or "")
            ordinal = 0
            continue
        ordinal += 1
        positions[block_id] = ((occurrence, heading), ordinal)
    return positions


def _is_failed_block(block: dict) -> bool:
    """finalize 后仍含 REGEN 占位文本的块即失败块（paragraph/list/table/equation/diagram）。"""
    return REGEN_REQUIRED_TEXT in _block_search_text(block)


def _valid_prior_block(block) -> bool:
    if not isinstance(block, dict):
        return False
    text = _block_search_text(block)
    return bool(text.strip()) and REGEN_REQUIRED_TEXT not in text and FABRICATED_MARK not in text


def _prior_block_index(content: dict) -> dict[tuple[tuple[int, str], int], dict]:
    blocks = [b for b in (content.get("blocks") or []) if isinstance(b, dict)]
    positions = _section_position_index(blocks)
    index: dict[tuple[tuple[int, str], int], dict] = {}
    for block in blocks:
        block_id = str(block.get("id") or "")
        position = positions.get(block_id)
        if position and _valid_prior_block(block):
            index[position] = block
    return index


_SUPERSEDABLE_ISSUE_CODES = (
    "FABRICATED_NUMBER",
    "UNSUPPORTED_BY_CITED_SOURCE",
    "NUMERIC_BLOCK_UNSOURCED",
    "CLAIM_FABRICATED_NUMBER",
    "CLAIM_UNSUPPORTED_NUMBER",
    "EVIDENCE_REGEN_REQUIRED",
)


def _supersede_block_issues(issues: list, block_id: str, revision: int,
                            source_block_id: str | None) -> None:
    """D34/B3：块被旧稿沿用时，把针对新稿尝试的未决 issue 标注 superseded。

    不把问题标成 verified：块现值已换成旧稿，但旧稿沿用时未重新验证；
    “问题针对未采纳新稿”和“当前块来自第 N 版旧稿”两个事实都要保留。
    """
    note = (
        f"该问题针对未采纳的新稿尝试；块现值已替换为第{revision}版同位置旧稿，"
        "旧稿沿用时未重新验证，处理时以当前块内容为准。"
    )
    for issue in issues:
        if not isinstance(issue, dict):
            continue
        if str(issue.get("block_id") or "") != block_id:
            continue
        if str(issue.get("code") or "") not in _SUPERSEDABLE_ISSUE_CODES:
            continue
        detail = issue.setdefault("detail", {})
        detail["superseded_by_fallback"] = True
        detail["fallback_source_revision"] = revision
        detail["fallback_source_block_id"] = source_block_id
        detail["status_note"] = note
        if not issue.get("status"):
            issue["status"] = "found"


def _ensure_unique_claim_ids(claims: list[dict], issues: list) -> int:
    """P2（GPT R5-1）：生成/修复合并后 claim id 必须唯一。

    重复 id 会让按 id 建字典的地方静默覆盖。最小侵入方案：保留首次出现的原 id，
    后续重复项按出现顺序确定性重编号，并记一条 applied issue 留痕；不改历史产物。
    """
    seen: set[str] = set()
    duplicates: list[dict] = []
    for index, claim in enumerate(claims or []):
        if not isinstance(claim, dict):
            continue
        claim_id = str(claim.get("id") or "")
        if not claim_id:
            claim_id = f"claim-{index}"
            claim["id"] = claim_id
        if claim_id not in seen:
            seen.add(claim_id)
            continue
        base = claim_id
        suffix = 2
        new_id = f"{base}__dup{suffix}"
        while new_id in seen:
            suffix += 1
            new_id = f"{base}__dup{suffix}"
        claim["id"] = new_id
        seen.add(new_id)
        duplicates.append(
            {
                "original_id": base,
                "new_id": new_id,
                "block_id": str(claim.get("block_id") or ""),
            }
        )
    if duplicates:
        issues.append(
            issue_state.make_issue(
                "CLAIM_ID_DUPLICATED",
                "major",
                f"{len(duplicates)} 条 claim 的 id 重复，已按出现顺序重编号（首条保留原 id）；"
                "重复 id 会导致按 id 建字典时覆盖，须核对本段引用。",
                status="applied",
                detail={"duplicates": duplicates},
            )
        )
    return len(duplicates)


def _prior_claims_within_whitelist(
    prior_claims: list[dict], source_whitelist: set[str], fact_whitelist: set[str]
) -> bool:
    """R3：旧稿 claim 的来源/事实必须仍在本轮白名单内，否则不得沿用。"""
    for claim in prior_claims:
        if not isinstance(claim, dict):
            continue
        for source_id in claim.get("source_ids") or []:
            if str(source_id) not in source_whitelist:
                return False
        for fact_id in claim.get("fact_refs") or []:
            if str(fact_id) not in fact_whitelist:
                return False
    return True


def _fallback_numbers_valid(
    prior_block: dict,
    prior_claims: list[dict],
    block_id: str,
    *,
    facts,
    evidence_blocks,
    allowed_numbers: set[str] | None,
    extra_source_numbers: dict | None,
    consistency_numbers_by_fact: dict | None,
) -> bool:
    """R3：对拟沿用的块+claims 执行当前数值校验（与生成链同一套 _sanitize_numbers）。

    没有本轮校验上下文（allow list/事实/来源）时视为不安全，不沿用。
    """
    if allowed_numbers is None:
        return False
    probe_block = deepcopy(prior_block)
    probe_block["id"] = block_id
    probe_claims = []
    for claim in prior_claims:
        if isinstance(claim, dict):
            item = deepcopy(claim)
            item["block_id"] = block_id
            probe_claims.append(item)
    redacted = _sanitize_numbers(
        [probe_block],
        probe_claims,
        list(facts or []),
        list(evidence_blocks or []),
        set(allowed_numbers),
        [],
        [],
        consistency_numbers_by_fact=consistency_numbers_by_fact,
        extra_source_numbers=extra_source_numbers,
    )
    return not redacted.get(block_id)


def _recover_failed_blocks(
    db: Session,
    chapter: Chapter,
    blocks: list[dict],
    claims: list[dict],
    responses: list[dict],
    issues: list,
    open_questions: list,
    warnings: list[str],
    *,
    facts=None,
    evidence_blocks=None,
    allowed_numbers: set[str] | None = None,
    extra_source_numbers: dict | None = None,
    consistency_numbers_by_fact: dict | None = None,
    indicator_groups: list[dict] | None = None,
) -> int:
    """D33/B2：占位文本不进入最终正文。

    失败块按序处理：
    a) 同章旧版本中按“标题+节内序号”锚定到非占位块 → 整块及 claims 沿用，记 major issue；
    b) 锚定不到或旧稿不满足有效性条件 → 从正文移除该块（标题保留），记 blocker issue +
       open_question，不允许静默删除。

    R3（GPT 复核退回）安全化：
    - 位置映射在处理任何失败块之前**一次性按原始 blocks 固定**，删除/替换后不重算，
      避免前一块被移除后后续块序号前移、错拿旧稿其他位置的段落；
    - 旧 revision 必须 ``needs_recheck=False``；
    - 沿用块的 claims 的 source_ids/fact_refs 必须仍在本轮白名单内；
    - 沿用块+claims 必须通过当前 ``_sanitize_numbers`` 数值校验；
    - 任一条件不满足 → 走移除路径，绝不拼接未验证内容。
    """
    failed = [
        block
        for block in blocks
        if block.get("type") != "heading" and _is_failed_block(block)
    ]
    if not failed:
        return 0

    def _index_of(block_id: str) -> int:
        return next(
            index
            for index, block in enumerate(blocks)
            if str(block.get("id") or "") == block_id
        )

    # R3：在处理失败块之前固定位置映射；后续移除块不再重算。
    positions = _section_position_index(blocks)
    source_whitelist = {
        str(getattr(block, "id", "") or "") for block in (evidence_blocks or [])
    }
    source_whitelist |= {str(key) for key in (extra_source_numbers or {})}
    fact_whitelist = {str(getattr(fact, "id", "") or "") for fact in (facts or [])}

    prior_rows = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.revision.desc())
        .all()
    )
    prior_indexes = [
        (row, _prior_block_index(row.content_json or {}))
        for row in prior_rows
        # R3：待重核旧版不得自动沿用。
        if not bool(getattr(row, "needs_recheck", True))
    ]
    recovery: list[tuple[dict, int | None, str | None]] = []
    for block in failed:
        block_id = str(block.get("id") or "")
        position = positions.get(block_id)
        matched = None
        rejected: list[dict] = []
        for row, prior_index in prior_indexes:
            candidate = prior_index.get(position) if position else None
            if candidate is None:
                continue
            if candidate.get("type") != block.get("type"):
                rejected.append({
                    "revision": int(getattr(row, "revision", 0) or 0),
                    "block_id": str(candidate.get("id") or ""),
                    "reason": "type_mismatch",
                })
                continue
            prior_claims = [
                claim
                for claim in ((row.content_json or {}).get("claims") or [])
                if isinstance(claim, dict)
                and str(claim.get("block_id")) == str(candidate.get("id"))
            ]
            if not _prior_claims_within_whitelist(
                prior_claims, source_whitelist, fact_whitelist
            ):
                rejected.append({
                    "revision": int(getattr(row, "revision", 0) or 0),
                    "block_id": str(candidate.get("id") or ""),
                    "reason": "source_or_fact_not_in_current_whitelist",
                })
                continue
            if not _fallback_numbers_valid(
                candidate,
                prior_claims,
                block_id,
                facts=facts,
                evidence_blocks=evidence_blocks,
                allowed_numbers=allowed_numbers,
                extra_source_numbers=extra_source_numbers,
                consistency_numbers_by_fact=consistency_numbers_by_fact,
            ):
                rejected.append({
                    "revision": int(getattr(row, "revision", 0) or 0),
                    "block_id": str(candidate.get("id") or ""),
                    "reason": "numbers_not_supported_by_current_check",
                })
                continue
            if indicator_groups and regional_indicators.detect_card_violations([candidate],indicator_groups):
                rejected.append({'revision':int(getattr(row,'revision',0)or 0),
                    'block_id':str(candidate.get('id')or ''),'reason':'indicator_not_in_current_selection'})
                continue
            matched = (row, candidate, prior_claims)
            break
        if matched:
            row, prior_block, prior_claims = matched
            replacement = deepcopy(prior_block)
            replacement["id"] = block_id
            blocks[_index_of(block_id)] = replacement
            claims[:] = [
                claim for claim in claims if str(claim.get("block_id")) != block_id
            ]
            existing_claim_ids = {str(claim.get("id")) for claim in claims}
            for prior_claim in prior_claims:
                item = deepcopy(prior_claim)
                item["block_id"] = block_id
                base = str(item.get("id") or f"c-{block_id}")
                new_id = f"{base}@{row.revision}"
                while new_id in existing_claim_ids:
                    new_id += "_"
                item["id"] = new_id
                existing_claim_ids.add(new_id)
                claims.append(item)
            section, ordinal = position
            issues.append(
                issue_state.make_issue(
                    "GENERATION_FALLBACK_TO_PRIOR",
                    "major",
                    f"第{ordinal}块（{section[1] or '章首'}）清洗后无可保留正文，"
                    f"已沿用第{row.revision}版同位置正文（来源块 {prior_block.get('id')}）；"
                    "沿用内容按本轮来源/事实与数值规则重新核对，仍须人工复核。",
                    status="applied",
                    block_id=block_id,
                    detail={
                        "source_revision_id": str(row.id),
                        "source_revision": int(row.revision),
                        "source_block_id": str(prior_block.get("id")),
                        "section": section[1],
                        "ordinal": ordinal,
                        "review_required": True,
                    },
                )
            )
            recovery.append((block, int(row.revision), str(prior_block.get("id"))))
            _supersede_block_issues(
                issues, block_id, int(row.revision), str(prior_block.get("id"))
            )
            continue
        section, ordinal = positions.get(block_id, ((0, ""), 0))
        del blocks[_index_of(block_id)]
        claims[:] = [claim for claim in claims if str(claim.get("block_id")) != block_id]
        for response in responses:
            if not isinstance(response, dict):
                continue
            block_ids = response.get("block_ids") or []
            if block_id in block_ids:
                response["block_ids"] = [value for value in block_ids if value != block_id]
        issues.append(
            issue_state.make_issue(
                "GENERATION_FAILED_BLOCK_REMOVED",
                "blocker",
                f"第{ordinal}块（{section[1] or '章首'}）清洗后无可保留正文，"
                "已从正文移除，标题保留；请补充来源后重新生成该段。",
                status="applied",
                block_id=block_id,
                detail={
                    "section": section[1],
                    "ordinal": ordinal,
                    "fallback_rejected": rejected,
                },
            )
        )
        open_questions.append(
            {
                "question": "本段资料依据不足，已从正文移除；请补充来源后重新生成该段。",
                "block_id": block_id,
                "category": "generation_failed",
                "severity": "major",
            }
        )
        recovery.append((block, None, None))
    fallback_count = sum(1 for _, revision, _ in recovery if revision is not None)
    removed_count = len(recovery) - fallback_count
    if fallback_count:
        warnings.append(
            f"{fallback_count} 个正文块清洗后为空，已沿用同章上一有效稿的对应块（含 claims），"
            "须复核沿用内容与本章新资料是否一致。"
        )
    if removed_count:
        warnings.append(
            f"{removed_count} 个正文块清洗后为空且无上一有效稿可沿用，已从正文移除，"
            "标题保留；对应问题已进入待确认清单，须补充来源后重新生成。"
        )
    return len(recovery)


def _normalize_open_questions(raw) -> list[dict]:
    out: list[dict] = []
    if not isinstance(raw, list):
        raw = [raw] if raw else []
    for item in raw:
        if isinstance(item, str):
            text = item.strip()
            if text:
                out.append({"question": text[:2000], "category": "other", "severity": "minor"})
            continue
        if not isinstance(item, dict):
            continue
        text = str(item.get("question") or item.get("message") or "").strip()
        if not text:
            continue
        out.append(
            {
                "question": text[:2000],
                "block_id": str(item.get("block_id")) if item.get("block_id") else None,
                "category": str(item.get("category") or "other"),
                "severity": str(item.get("severity") or "minor"),
            }
        )
    return out


SENTENCE_REWRITE_SYSTEM = (
    "你是中文技术标校对员。只输出一个合法 JSON 对象，不要 Markdown 代码块，不要解释。\n"
    "任务：对给定的病句逐句重写，使其通顺、专业、保留原意；不得新增事实、数值、单位、日期，"
    "不得扩写内容。输出结构："
    '{"rewrites":[{"block_id":"...","original":"原句","rewritten":"改写后的句子"}]}。'
)

_MAX_REWRITE_SENTENCES = 6


def _rewrite_anomalous_sentences(
    client,
    blocks: list[dict],
    anomalies: list[dict],
    allowed_numbers: set[str],
    issues: list[dict],
    warnings: list[str],
) -> int:
    """病句 lint 命中后触发一次单句重写；失败只保留问题，不阻断生成。"""
    if not anomalies:
        return 0
    unique: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for item in anomalies:
        key = (str(item["block_id"]), str(item["sentence"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(item)
        if len(unique) >= _MAX_REWRITE_SENTENCES:
            break
    payload = [
        {"block_id": item["block_id"], "original": item["sentence"], "type": item["type"]}
        for item in unique
    ]
    prompt = (
        "以下句子存在重复短语/叠句等病句，请逐句重写。只改病句，不要改其他内容。\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
    try:
        result = client.chat(
            SENTENCE_REWRITE_SYSTEM,
            [{"role": "user", "content": prompt}],
            max_tokens=2048,
            thinking=False,
        )
        data = _extract_json(result.text)
        rewrites = data.get("rewrites") if isinstance(data.get("rewrites"), list) else []
    except Exception as exc:  # noqa: BLE001 - 重写失败不阻断
        warnings.append(f"病句自动重写失败（{type(exc).__name__}）：{str(exc)[:120]}")
        for item in unique:
            issues.append(
                issue_state.make_issue(
                    "SENTENCE_ANOMALY",
                    "minor",
                    f"病句（{item['type']}）：“{item['snippet'][:60]}”；建议人工改写。",
                    status="suggested",
                    block_id=item["block_id"],
                    detail={"snippet": item["snippet"], "original": item["sentence"][:200]},
                )
            )
        return 0

    # 改写不得引入新的无来源数值
    filtered = []
    for item in rewrites:
        if not isinstance(item, dict):
            continue
        rewritten = str(item.get("rewritten") or "")
        bad = [n for n in _numbers_in(rewritten) if _normalize_number(n) not in allowed_numbers]
        if bad:
            warnings.append(
                f"病句改写引入白名单外数值 {', '.join(bad)}，已拒绝该句改写。"
            )
            continue
        filtered.append(item)
    applied, rejected = style_lint.apply_sentence_rewrites(blocks, filtered)
    rejected_blocks = {str(item.get("block_id")) for item in rejected}
    rewritten_blocks = {
        str(item.get("block_id")) for item in filtered
    } - rejected_blocks
    for item in unique:
        block_id = str(item["block_id"])
        if block_id in rewritten_blocks:
            issues.append(
                issue_state.make_issue(
                    "SENTENCE_ANOMALY",
                    "minor",
                    f"病句（{item['type']}）已重写并通过复核。",
                    status="verified",
                    block_id=block_id,
                    detail={"snippet": item["snippet"], "original": item["sentence"][:200]},
                )
            )
        else:
            issues.append(
                issue_state.make_issue(
                    "SENTENCE_ANOMALY",
                    "minor",
                    f"病句（{item['type']}）：“{item['snippet'][:60]}”；建议人工改写。",
                    status="suggested",
                    block_id=block_id,
                    detail={"snippet": item["snippet"], "original": item["sentence"][:200]},
                )
            )
    if applied:
        warnings.append(f"病句自动重写 {applied} 句，已回写正文并通过复核。")
    return applied


DEFENSIVE_REWRITE_SYSTEM = (
    "你是中文技术标编辑。只输出一个合法 JSON 对象，不要 Markdown 代码块，不要解释。\n"
    "任务：删除或改写给定句子中的防御性/免责性表述（如“按招标文件载明”“须结合…确认”"
    "“以…为准”“不在本节预设”“系末位精度舍入所致”“以澄清为准”“不以任一…替代”"
    "“尚缺乏”“现阶段不…判定”“资料依据不足”“需以…为依据”）。\n"
    "规则：\n"
    "1. 整句只是防御性声明、没有实质事实时，rewritten 输出空字符串，表示删除该句；\n"
    "2. 句中还有事实、数据或工程内容时，只删去防御性前缀/从句，保留全部数值、单位、"
    "日期、机构名和主语，改成直接陈述；\n"
    "3. 不得新增任何事实、数值、单位、日期、机构名，不得扩写，不得改写其他句子；\n"
    "4. 删除或改写后必须仍是完整通顺的句子，不能留下残句或空段落。\n"
    "输出结构：{\"rewrites\":[{\"block_id\":\"...\",\"path\":[\"text\"],"
    "\"original\":\"原句\",\"rewritten\":\"改写后的句子或空字符串\"}]}"
)

_MAX_DEFENSIVE_REWRITES = 20


def _rewrite_defensive_statements(
    client,
    blocks: list[dict],
    claims: list[dict],
    allowed_numbers: set[str],
    issues: list[dict],
    warnings: list[str],
) -> set[str]:
    """D28：检测防御性表述 → 模型重写一次 → 仍不通过记 issue。

    程序只做两类确定性兜底：整段“资料依据不足，本段需重新生成。”直接删除；
    表格/列表单元中可安全删掉的说明性括注。段落正文一律先交模型，避免子代理代写。
    """
    initial_hits = style_lint.detect_defensive_statements(blocks)
    if not initial_hits:
        return set()

    hit_blocks = {str(hit["block_id"]) for hit in initial_hits}
    fixed_blocks: set[str] = set()

    # 1) 占位符段与表格/列表单元：确定性删除，不调用模型。
    for hit in initial_hits:
        block_id = str(hit["block_id"])
        path = [*(hit.get("path") or [])]
        block = next(
            (b for b in blocks if isinstance(b, dict) and str(b.get("id") or "") == block_id),
            None,
        )
        if block is None or not path:
            continue
        unit = str(block.get("type") or "")
        sentence = str(hit.get("sentence") or "")
        deterministic = "资料依据不足" in sentence
        if unit == "paragraph" and not deterministic:
            continue
        if style_lint.strip_defensive_unit(
            blocks, hit, allow_fragment=(unit != "paragraph")
        ):
            fixed_blocks.add(block_id)

    # 2) 段落：模型重写一次（只处理仍命中的段落句）。
    paragraph_hits = [
        hit
        for hit in style_lint.detect_defensive_statements(blocks)
        if str(hit.get("unit")) == "paragraph"
    ]
    unique: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    for hit in paragraph_hits:
        key = (
            str(hit["block_id"]),
            "/".join(str(x) for x in hit.get("path") or []),
            str(hit["sentence"]),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(hit)
        if len(unique) >= _MAX_DEFENSIVE_REWRITES:
            break

    if unique:
        block_map = {
            str(b.get("id") or ""): b for b in blocks if isinstance(b, dict)
        }
        payload = []
        for hit in unique:
            block = block_map.get(str(hit["block_id"])) or {}
            context = style_lint.get_text_unit(block, [*(hit.get("path") or [])])[:1500]
            payload.append(
                {
                    "block_id": str(hit["block_id"]),
                    "path": list(hit.get("path") or []),
                    "original": hit["sentence"],
                    "context": context,
                    "patterns": hit["patterns"],
                }
            )
        prompt = (
            "以下句子含防御性/免责性表述。逐句处理：整句只是防御性声明就输出空字符串删除；"
            "句中还有事实或数据就删去防御性部分、保留全部数值并改成直接陈述。\n"
            + json.dumps(payload, ensure_ascii=False, indent=2)
        )
        try:
            result = client.chat(
                DEFENSIVE_REWRITE_SYSTEM,
                [{"role": "user", "content": prompt}],
                max_tokens=4096,
                thinking=False,
            )
            data = _extract_json(result.text)
            rewrites = data.get("rewrites") if isinstance(data.get("rewrites"), list) else []
        except Exception as exc:  # noqa: BLE001 - 重写失败不阻断生成
            warnings.append(
                f"防御性表述自动重写失败（{type(exc).__name__}）：{str(exc)[:120]}"
            )
            rewrites = []

        # 改写不得引入新的无来源数值。
        filtered = []
        def _sentence_key(value: str) -> str:
            return str(value or "").strip().rstrip("。！？；")

        hit_lookup = {
            (str(hit["block_id"]), _sentence_key(hit["sentence"])): hit for hit in unique
        }
        for item in rewrites:
            if not isinstance(item, dict):
                continue
            block_id = str(item.get("block_id") or "")
            original = str(item.get("original") or "").strip()
            rewritten = str(item.get("rewritten") or "").strip()
            hit = hit_lookup.get((block_id, _sentence_key(original)))
            if hit is None:
                # 模型可能省略 path；按原句找回。
                continue
            if not item.get("path"):
                item = {**item, "path": list(hit.get("path") or [])}
            bad = [
                number
                for number in _numbers_in(rewritten)
                if _normalize_number(number) not in allowed_numbers
            ]
            if bad:
                warnings.append(
                    f"防御性表述改写引入白名单外数值 {', '.join(bad)}，已拒绝该句改写。"
                )
                continue
            filtered.append(item)
        if filtered:
            applied, rejected = style_lint.apply_defensive_rewrites(blocks, filtered)
            if applied:
                fixed_blocks.update(str(item.get("block_id")) for item in filtered)
                warnings.append(f"防御性表述自动改写 {applied} 句，已回写正文并通过复核。")
            for item in rejected:
                warnings.append(
                    f"防御性表述改写未通过（{item.get('reason')}）："
                    f"{str(item.get('block_id'))} {item.get('path')}"
                )

    # 3) 段落仍有命中：只在能保证句子完整时做确定性删除，否则保留 issue。
    for hit in list(style_lint.detect_defensive_statements(blocks)):
        if str(hit.get("unit")) != "paragraph":
            continue
        if style_lint.strip_defensive_unit(blocks, hit, allow_fragment=False):
            fixed_blocks.add(str(hit["block_id"]))

    # 4) 删除变空的段落；同步丢弃其 claim。
    removed_blocks: set[str] = set()
    kept_blocks: list[dict] = []
    for block in blocks:
        if (
            isinstance(block, dict)
            and block.get("type") == "paragraph"
            and not str(block.get("text") or "").strip()
        ):
            removed_blocks.add(str(block.get("id") or ""))
            continue
        kept_blocks.append(block)
    if removed_blocks:
        blocks[:] = kept_blocks
        claims[:] = [
            claim for claim in claims if str(claim.get("block_id")) not in removed_blocks
        ]

    # 5) issue：有残留的块记 suggested；已清零的块记 verified。
    remaining = style_lint.detect_defensive_statements(blocks)
    remaining_by_block: dict[str, list[str]] = {}
    for hit in remaining:
        bucket = remaining_by_block.setdefault(str(hit["block_id"]), [])
        for name in hit["patterns"]:
            if name not in bucket:
                bucket.append(name)
    for block_id, patterns in remaining_by_block.items():
        issues.append(
            issue_state.make_issue(
                "STYLE_DEFENSIVE",
                "minor",
                f"正文仍存在防御性/免责性表述：{'、'.join(patterns)}；"
                "应直接陈述或删除该句，不能保留“以…为准”“按招标文件载明”等套话。",
                status="suggested",
                block_id=block_id,
                detail={"patterns": patterns, "rule_source": "style_lint"},
            )
        )
    for block_id in sorted((hit_blocks & fixed_blocks) - set(remaining_by_block)):
        issues.append(
            issue_state.make_issue(
                "STYLE_DEFENSIVE",
                "minor",
                "防御性表述已删除/改写并通过复核。",
                status="verified",
                block_id=block_id,
                detail={"rule_source": "style_lint"},
            )
        )
    if remaining_by_block:
        warnings.append(
            f"防御性表述仍有 {len(remaining_by_block)} 个正文块未清零，已记 issue 供人工复核。"
        )
    return removed_blocks


def _configured_research(db, project, chapter, as_of):
    from app.services import research_tools
    if not research_tools.load_allowlist():
        return chapter_research.ResearchOutcome(triggered=True, cutoff=as_of,
            stop_reason='configuration_unavailable', error='公开资料取证白名单未配置，已停止无效检索，待运维完成配置。')
    return chapter_research.run_research(db, project, chapter, as_of=as_of)


@generation_runtime.chapter_scope
def generate_chapter(
    db: Session,
    user: User,
    chapter: Chapter,
    instruction: str | None = None,
    *,
    enforce_length: bool | None = None,
    as_of: str | None = None,
    evaluation_skill_root: Path | None = None,
    diagnostic_dir: Path | None = None,
) -> dict:
    project = db.query(Project).filter(Project.id == chapter.project_id).first()
    if project is None:
        raise err("NOT_FOUND", "项目不存在", 404)

    if document_policy.kind(chapter.title, chapter.section_key) == 'form':
        raise err('FORM_TEMPLATE_REQUIRED',
                  '本条目属于格式文书，请使用本次采购原始模板填写企业、人员或报价数据；不能生成说明性正文。',
                  422, {'generation_kind': 'form', 'chapter_id': str(chapter.id)})

    as_of = chapter_research.effective_cutoff(project, as_of)
    instruction = (instruction or "").strip() or None
    if instruction and len(instruction) > 4000:
        raise err("INSTRUCTION_TOO_LONG", "修改意见不能超过 4000 字", 422)
    warnings: list[str] = []
    if enforce_length is None:
        # 招标结构生成的一级章节必须达到 2500~4000 字；旧目录章节不做长度拦截
        enforce_length = bool(chapter.section_key and chapter.level == 1)
    subsections = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == chapter.project_id,
            Chapter.parent_id == chapter.id,
            Chapter.archived.is_(False),
        )
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )
    skill, skill_error = skill_service.try_load_skill(root=evaluation_skill_root, engineering_type=project.engineering_type)
    # ---- 要求白名单（精确到修订 ID；必须属于同项目） ----
    mapped_ids = [str(x) for x in (chapter.requirement_revision_ids or [])]
    for child in subsections:
        for rid in child.requirement_revision_ids or []:
            value = str(rid)
            if value not in mapped_ids:
                mapped_ids.append(value)
    requirements: list[RequirementRevision] = []
    if mapped_ids:
        rows = (
            db.query(RequirementRevision)
            .filter(
                RequirementRevision.id.in_([UUID(x) for x in mapped_ids if _is_uuid(x)]),
                RequirementRevision.project_id == project.id,
            )
            .all()
        )
        by_id = {str(r.id): r for r in rows}
        missing = []
        for rid in mapped_ids:
            row = by_id.get(rid)
            if row is None or row.status not in ("candidate", "confirmed"):
                missing.append(rid)
                continue
            requirements.append(row)
        if missing:
            warnings.append(f"{len(missing)} 条章节关联要求已失效或不属于本项目，已忽略。")
    elif proposal_requirements.enabled(skill):
        requirements = proposal_requirements.select(chapter.title,
            [r for r in current_requirements(db, project.id) if r.status in ('candidate', 'confirmed')], skill=skill)
    else:
        fallback = [
            r for r in current_requirements(db, project.id) if r.status == "confirmed"
        ][:40]
        requirements = fallback
        if fallback:
            warnings.append(
                f"本章未映射要求，已回退使用项目已确认要求 {len(fallback)} 条生成草稿。"
            )
    routing_added = []
    if proposal_requirements.enabled(skill):
        effective = proposal_requirements.select(chapter.title,
            [r for r in current_requirements(db, project.id) if r.status in ('candidate', 'confirmed')], skill=skill)
        existing = {str(r.id) for r in requirements}
        routing_added = [str(r.id) for r in effective if str(r.id) not in existing]
        requirements.extend(r for r in effective if str(r.id) not in existing)
        if routing_added:
            warnings.append(f'按本章用途补齐{len(routing_added)}条采购要求；原人工关联保留。')
    requirements, excluded_requirements = _filter_sourced_records(db, project.id, requirements, as_of)
    if excluded_requirements:
        warnings.append(f'{len(excluded_requirements)}条要求引用了失效或不允许使用的来源，未传入模型。')
    if not requirements:
        raise err("NO_CHAPTER_REQUIREMENTS", "本章没有可用的招标要求，请先在 P04 映射要求", 422)
    # 已确认优先：提示词/快照里先列 confirmed，再列 candidate（不改变白名单集合）
    requirements = sorted(requirements, key=lambda r: 0 if r.status == "confirmed" else 1)
    candidates = [r for r in requirements if r.status == "candidate"]
    if candidates:
        warnings.append(f"本章含 {len(candidates)} 条未确认要求，生成内容仅供草稿复核。")

    # ---- 事实白名单 ----
    all_facts = current_facts(db, project.id)
    all_facts, excluded_facts = _filter_sourced_records(db, project.id, all_facts, as_of)
    if excluded_facts:
        warnings.append(f'{len(excluded_facts)}条事实引用了失效或不允许使用的来源，未传入模型。')
    facts = _facts_for_prompt(all_facts)
    candidate_facts = [f for f in facts if f.status == "candidate"]
    conflict_facts = [f for f in facts if f.status == "conflict"]
    if candidate_facts:
        warnings.append(f"本次使用了 {len(candidate_facts)} 条未确认事实，生成内容仅供草稿复核。")
    if conflict_facts:
        warnings.append(
            f"本次有 {len(conflict_facts)} 条冲突事实（保留双值双来源），正文须按冲突口径呈现。"
        )

    # ---- D17：数值一致性 / 合同范围锁定（服务端确定性计算，注入提示词） ----
    numeric_results = consistency_rules.check_numeric_consistency(all_facts)
    numeric_results = consistency_rules.attach_adopted_bases(numeric_results, all_facts, as_of=as_of)
    consistency_section = consistency_rules.prompt_section(numeric_results) or None
    scope_fact_list = scope_lock.scope_facts(all_facts)
    scope_section = scope_lock.prompt_section(scope_fact_list, project.service_stage) or None
    foreign_whitelist = foreign_entity.build_whitelist(db, project)

    # Load the professional package; only an explicitly pinned type fallback is allowed.
    if evaluation_skill_root is not None and skill_error:
        raise err('SKILL_EVALUATION_INVALID', '指定的评测Skill无效，已中止；不能用缺失规则的结果代替候选评测。', 422)
    if skill_error:
        raise err('SKILL_UNAVAILABLE', '专业包不可用，已停止生成；不能以通用正文代替专业方案。', 422)
    else:
        if skill.get('fallback_from'):
            warnings.append(f"当前工程类型沿用已核验的专业包{skill['version']}；未套用河道候选方法。")
        allowed_types = skill['manifest'].get('engineering_types')
        if allowed_types and project.engineering_type not in allowed_types:
            raise err('SKILL_SCOPE_MISMATCH', '当前专业包候选尚未覆盖该工程类型，已停止生成。', 422)
        guidance = skill_service.select_chapter_guidance(chapter.title, skill=skill, section_key=chapter.section_key)
        if not guidance and skill['manifest'].get('require_chapter_guidance'):
            raise err('SKILL_GUIDANCE_UNRESOLVED',
                      '本章尚未匹配到专业指引，已停止生成；请先核对章节用途和专业包绑定。',
                      422, {'chapter_title': chapter.title, 'section_key': chapter.section_key,
                            'skill_version': skill['version'], 'skill_hash': skill['content_hash'],
                            'engineering_type': project.engineering_type})
        skill = skill_service.generation_for_chapter(skill, chapter.title, section_key=chapter.section_key)
        skill_fragment = skill_service.build_prompt_fragment(
            skill, chapter.title, section_key=chapter.section_key
        )
        skill_versions = {skill["name"]: skill["version"]}
        skill_name = skill["name"]
        warnings.append(
            f"本次使用专业包 {skill['name']} {skill['version']}（{skill['status']}）。"
        )

    # ---- D19：工程概况型章节的公开资料取证（命中 overview 指引才触发） ----
    # 取证在证据白名单装配之前完成，取得的新来源块本次即进入白名单（数值校验因此可追溯）。
    research = chapter_research.ResearchOutcome()
    research_section = None
    if skill is not None and chapter_research.should_research(chapter, skill):
        research = _configured_research(db, project, chapter, as_of)
        research_section = research.prompt_section or chapter_research.unavailable_section()
        if research.ok:
            warnings.append(
                f"本章{'复用近期已取证' if research.cache_reused else '已联网取证'}公开资料 {len(research.sources)} 条（候选 candidate，未自动确认），"
                f"仅用于区域背景；工具调用 {len(research.tool_calls)} 次，用时 {research.elapsed_ms} ms。"
            )
        else:
            warnings.append(
                "公开资料取证失败或未取得可用来源，已降级为无工具生成；区域背景不全处将标注资料缺口。"
                + (f"（{research.error}）" if research.error else "")
            )

    # ---- 证据白名单（要求/事实的 source_ids，最多24块；完整资源另传结构化表） ----
    source_ids: list[str] = []
    needs_personnel_roster = personnel_service.requires_personnel_roster(chapter, skill=skill)
    selected_guidance = skill_service.select_chapter_guidance(
        chapter.title, skill=skill, section_key=chapter.section_key) if skill else None
    needs_organization_roles = bool(selected_guidance and selected_guidance['key'] == 'org')
    personnel_candidates = personnel_service.chapter_candidates(db, user, project, chapter, skill=skill)
    source_ids.extend(personnel_candidates['block_ids'])
    for r in requirements:
        source_ids.extend(str(x) for x in (r.source_ids or []))
    for f in facts:
        source_ids.extend(str(x) for x in (f.source_ids or []))
    if proposal_requirements.enabled(skill):
        source_ids.extend(proposal_requirements.supplementary_tender_ids(db, project.id))
    project_evidence_ids = list(source_ids)
    if needs_personnel_roster or needs_organization_roles:
        for f in all_facts:
            if f.key=='historical_personnel_replay_adoption' and (f.conditions or {}).get('valid_replay_as_of')==as_of:
                source_ids[:0]=[str(x)for x in (f.source_ids or [])]
    # D19：本次取证新增的来源块优先进入白名单（不受 MAX_EVIDENCE_BLOCKS 截断影响）
    research_block_ids = [bid for item in research.sources for bid in item.get("block_ids") or []]
    for bid in research_block_ids:
        if bid not in source_ids:
            source_ids.insert(0, bid)
    evidence_limit = MAX_EVIDENCE_BLOCKS
    if proposal_requirements.enabled(skill):
        evidence_limit = max(evidence_limit, len(set(source_ids)))
    if chapter.title.strip() in ("工程概况", "项目概况"):
        overview_sources = (db.query(SourceBlock.id, Document.title).join(DocumentVersion, SourceBlock.document_version_id == DocumentVersion.id)
            .join(Document, DocumentVersion.document_id == Document.id)
            .filter(Document.project_id == project.id, Document.lifecycle_status == "active",
                    Document.classification.in_(("public", "redacted_allowed")),
                    Document.role.in_(("base", "reference")),
                    public_source_evidence.usable_condition(as_of),
                    (Document.title.like("公开检索：%") | Document.title.like("授权参考：%")))
            .order_by(Document.created_at.desc(), SourceBlock.page_no).all())
        source_ids, evidence_limit = _overview_evidence_order(project_evidence_ids, research_block_ids, overview_sources)
    evidence_blocks, ignored_sources = _resolve_evidence(
        db, project.id, source_ids, as_of=as_of, max_blocks=evidence_limit,
        include_design_basis=bool(skill and skill['manifest'].get('verified_design_basis')))
    if ignored_sources:
        warnings.append(f"{len(ignored_sources)} 个来源块不存在或不属于本项目，已忽略。")
    # D17：越界实体拦截（历史库/其他项目片段）——从证据包剔除并记 blocker
    evidence_blocks, foreign_evidence_issues = foreign_entity.filter_evidence_blocks(
        db, project, evidence_blocks, whitelist=foreign_whitelist
    )
    if foreign_evidence_issues:
        warnings.append(
            f"证据包中 {len(foreign_evidence_issues)} 块含其他项目/地区/分区实体，已剔除。"
        )
    if not evidence_blocks:
        warnings.append("本章没有可用的原文证据块，正文禁止出现具体数值与引用编号。")
    doc_titles = _document_titles(db, evidence_blocks)
    chapter_role = proposal_requirements.role(chapter.title, skill)
    from app.services import standards_lookup
    standards_result = (standards_lookup.for_generation(chapter_role) if proposal_requirements.enabled(skill)
                        else {'attempted': False, 'extracts': []})
    skill_fragment += '\n' + standards_lookup.prompt_fragment(standards_result)
    obligations = proposal_requirements.contract_obligations(requirements, evidence_blocks, chapter_role) if proposal_requirements.enabled(skill) else []
    skill_fragment += '\n' + proposal_requirements.contract_fragment(obligations)
    if proposal_requirements.enabled(skill) and chapter_role == 'schedule' and proposed_schedule.duration(evidence_blocks):
        skill_fragment += '\n' + proposed_schedule.PROMPT
    personnel_table = None
    organization_roles = None
    if needs_personnel_roster:
        from app.services.resource_context import adopted_personnel_table
        personnel_table=adopted_personnel_table(db,project,all_facts,evidence_blocks,as_of=as_of)
    elif needs_organization_roles:
        from app.services.resource_context import organization_role_context
        organization_roles = organization_role_context(db, project, all_facts, evidence_blocks, as_of=as_of)
    # 仅当采用原表已通过 hash/项目/时点核验并进入证据范围时，才取其原文用于精确匹配绑定。
    adopted_source_text = ""
    if personnel_table:
        adopted_source_id = str(personnel_table.get("source_id") or "")
        adopted_source_text = next(
            (str(block.text or "") for block in evidence_blocks
             if str(block.id) == adopted_source_id), "")

    requirement_whitelist = {str(r.id) for r in requirements}
    fact_whitelist = {str(f.id) for f in facts}
    source_whitelist = {str(b.id) for b in evidence_blocks}
    if research.triggered:
        chapter_research.restrict_to_evidence(research, source_whitelist)
        research_section = research.prompt_section

    # ---- D33/B1：区域背景指标选用卡（生成前确定性选定，仅概况章） ----
    indicator_card = None
    is_overview_chapter = chapter.title.strip() in ("工程概况", "项目概况")
    if not is_overview_chapter and skill is not None:
        overview_guidance = skill_service.select_chapter_guidance(
            chapter.title, skill=skill, section_key=chapter.section_key
        )
        is_overview_chapter = bool(overview_guidance and overview_guidance.get("key") == "overview")
    if is_overview_chapter:
        indicator_card = regional_indicators.build_indicator_card(
            evidence_blocks, doc_titles, research.sources, research.block_to_public
        )
        if indicator_card["prompt_section"]:
            pending = sum(1 for group in indicator_card["groups"] if group["status"] == "pending")
            warnings.append(
                f"已生成区域背景指标选用卡：{len(indicator_card['groups'])} 个指标"
                + (f"，其中 {pending} 个因同年同优先级来源冲突标记待定（不自动择值）" if pending else "")
                + "；完整决策记录见诊断目录 indicator-card.json。"
            )

    # ---- D16：全篇蓝图 / 前情摘要 / 子大纲 / 多主题覆盖 ----
    blueprint_row = blueprint_service.active_blueprint(db, project.id)
    blueprint_json = blueprint_row.blueprint_json if blueprint_row else None
    blueprint_overrides = []
    if blueprint_json and proposal_requirements.enabled(skill) and chapter_role == 'schedule':
        blueprint_json = deepcopy(blueprint_json)
        entry = blueprint_service.blueprint_chapter_entry(blueprint_json, chapter)
        if entry:
            before = entry.get('key_points') or []
            entry['key_points'] = [point for point in before if not re.search(
                r'不虚构具体天数|外部审查时长|外部审查批准', str(point))]
            blueprint_overrides = [point for point in before if point not in entry['key_points']]
            entry['key_points'].append('提出总周期内拟定相对日计划及前置条件；外部审批不能自行统一排除，顺延按合同约定事由确认。')
    if blueprint_row is None:
        warnings.append("未生成全篇蓝图，章节间一致性可能下降；建议先在 P04 生成并启用全篇蓝图。")
    blueprint_fragment = (
        blueprint_service.build_blueprint_fragment(blueprint_json, chapter)
        if blueprint_json
        else None
    )
    prior = chapter_context.build_prior_context(
        db, project, chapter, blueprint_json=blueprint_json
    )
    topics = topic_coverage.expand_topics(chapter.title)
    topic_requirement = topic_coverage.topic_prompt_requirements(chapter.title)

    material_gaps = (proposal_requirements.missing_materials(chapter_role, facts, personnel_candidates, personnel_table)
                     if proposal_requirements.enabled(skill) else [])
    if material_gaps:
        sub_outline = {'sections': [], 'source': 'materials_required', 'topics': [], 'warnings': [], 'usage': {}}
        sub_outline_text = None
    elif subsections:
        # 已有目录子章节时，目录本身即骨架，不再另生成子大纲
        sub_outline = {
            "sections": [{"title": child.title, "point": ""} for child in subsections],
            "source": "chapter_children",
            "topics": topics,
            "warnings": [],
            "usage": {"model": "", "input_tokens": 0, "output_tokens": 0},
        }
        sub_outline_text = None
    else:
        sub_outline = chapter_plan.build_sub_outline(
            db, project, chapter, blueprint_json=blueprint_json, skill=skill
        )
        sub_outline_text = chapter_plan.plan_prompt_section(sub_outline)
        warnings.extend(sub_outline.get("warnings") or [])

    from app.services.section_generation import professional_sections
    professional = professional_sections(skill, project, chapter)
    use_professional = bool(professional and settings.professional_sectional_generation)
    if use_professional or (instruction and "按专业小节生成" in instruction):
        if professional:
            from app.services.resource_context import adopted_equipment_table
            for part in professional:
                if part.get('resource_kind') == 'equipment':
                    part['resource_table'] = adopted_equipment_table(db, project, all_facts, evidence_blocks, as_of=as_of)
                if part.get('include_adopted_numeric_bases'):
                    part['numeric_bases'] = [{
                        'metric': n['metric'], 'total': n['total']['value'], 'unit': n['unit'],
                        'components': [c['value'] for c in n['components']], 'sum': n['sum'], 'difference': n['diff'],
                        'adopted_total': n['adopted_basis']['adopted_total'],
                        'adoption_fact_id': n['adopted_basis']['fact_id'],
                    } for n in numeric_results if n.get('adopted_basis')]
            sub_outline["sections"] = professional
            sub_outline["source"] = "skill_professional_profile"
            sub_outline_text = chapter_plan.plan_prompt_section(sub_outline)
            subsections = []

    system, prompt = _build_chapter_prompt(
        project,
        chapter,
        requirements,
        facts,
        evidence_blocks,
        doc_titles,
        instruction,
        subsections=subsections,
        skill_fragment=skill_fragment,
        generation_brief=skill.get('generation_brief') if skill else None,
        recommended_length=selected_guidance.get('recommended_length') if selected_guidance else None,
        blueprint_fragment=blueprint_fragment,
        prior_context=prior.get("text") or None,
        topic_requirement=topic_requirement,
        sub_outline_text=sub_outline_text,
        consistency_section=consistency_section,
        scope_section=scope_section,
        research_section=research_section,
        indicator_section=indicator_card["prompt_section"] if indicator_card else None,
    )
    if personnel_candidates['prompt']:
        prompt += '\n' + personnel_candidates['prompt']
    if organization_roles:
        prompt += '\n' + organization_roles['prompt']
    if personnel_table:
        prompt += ('\n【本项目拟投入人员完整原表（内部输入，不叙述来源或确认过程）】按下表逐人输出完整正式人员表，'
                   '所有列和值逐项保留，可另加分工列；不按人员库当前candidate/disputed状态把姓名省略或推迟到中标后。'
                   '此采用不证明今日可投入或资格有效，不改变库内状态；当前核验事项留内部待确认。'
                   '正文直接写本次拟投入人员及使用措施，严禁出现“历史回放”“回放”“原正式方案”“原稿”“采用口径”'
                   '“事实白名单”“内部审阅”等编写过程用语，也不要说明表格来自何处或经谁确认。'
                   '专业分工不得漏掉设计负责人、水文及原独立水保/环境岗位，设计提交期与后续施工配合期限按合同分别组织。\n'
                   + json.dumps(personnel_table,ensure_ascii=False))

    from app.services import method_assets
    asset_catalog = method_assets.load_catalog(skill)
    system += method_assets.prompt_fragment(asset_catalog)
    if proposal_requirements.enabled(skill):
        system += ('\n【引用定位协议】作者概括一律优先使用quote_scope="block"、quote_type="paraphrase"，'
                   '选block_id并填真实source_ids/fact_refs，不重抄quote字段；服务端从该块原文定位。'
                   '这只是整块作者概括的来源声明，不代表事实已经核准。'
                   '只有同时逐字出现在正文与所引原文的摘录才能使用verbatim；纯工作方法不必创建claim。'
                   '例：{"id":"c1","block_id":"b2","quote_scope":"block","quote_type":"paraphrase",'
                   '"claim_type":"normative_requirement","source_ids":["实际来源UUID"],"fact_refs":[]}。')

    def _prepare(data_json: dict) -> dict:
        local_issues: list[dict] = []
        original_candidate = deepcopy(data_json)
        # D19：public:<来源ID> → 证据块 ID（展开后才能过既有白名单/数值/verbatim 校验）
        _expand_public_aliases(data_json, research.public_alias, source_whitelist)
        prepared_blocks = _normalize_blocks(data_json.get("blocks") or [], local_issues, asset_catalog=asset_catalog)
        if not prepared_blocks:
            raise LLMError("LLM_OUTPUT_INVALID", "模型没有产出任何有效正文块，请重试")
        if personnel_table:
            from app.services.section_generation import validate_business_tables_and_bases
            validate_business_tables_and_bases({'blocks':prepared_blocks},{'resource_table':personnel_table})
        prepared_claims = _normalize_claims(
            data_json.get("claims") or [],
            prepared_blocks,
            source_whitelist,
            fact_whitelist,
            local_issues,
            source_texts={
                str(block.id): _normalize_ws(block.text or "") for block in evidence_blocks
            },
            fact_texts={
                str(fact.id): _normalize_ws(fact.quote or fact.value or "") for fact in facts
            },
            fact_source_map={
                str(fact.id): [str(x) for x in (fact.source_ids or [])] for fact in facts
            },
        )
        block_map = {b["id"]: b for b in prepared_blocks}
        prepared_responses = _normalize_responses(
            data_json.get("requirement_responses") or [],
            requirement_whitelist,
            block_map,
            local_issues,
        )
        prepared_questions = _normalize_open_questions(
            data_json.get("open_questions") or data_json.get("unresolved_items") or []
        )
        adopted_bindings = []
        if personnel_table:
            adopted_bindings = _bind_adopted_table_sources(
                prepared_claims, prepared_blocks, personnel_table, adopted_source_text)
        return {
            'model_candidate': original_candidate,
            "blocks": prepared_blocks,
            "claims": prepared_claims,
            "responses": prepared_responses,
            "open_questions": prepared_questions,
            "issues": local_issues,
            "coverage": topic_coverage.check_coverage(prepared_blocks, chapter.title),
            "adopted_source_bindings": adopted_bindings,
        }

    client = quality_client(AnthropicCompatClient)
    # Asset structure is part of model-output validation, so a malformed flow
    # is rewritten before sections are cached or assembled into a whole chapter.
    from functools import partial
    validate_output = partial(_chapter_validator, asset_catalog=asset_catalog)
    # 显式按节生成仍经过下面完整的来源、数值、范围与文风检查。
    sectional = bool((use_professional or (instruction and "按专业小节生成" in instruction)) and sub_outline.get("sections"))
    if (proposal_requirements.enabled(skill) and chapter_role == 'schedule' and not sectional
            and proposed_schedule.duration(evidence_blocks)):
        base_validator = validate_output
        def validate_output(data):
            base_validator(data)
            if not any(proposed_schedule.validated(block, evidence_blocks) for block in data.get('blocks', [])):
                raise ValueError(proposed_schedule.validation_message(evidence_blocks))
    if material_gaps:
        data = proposal_requirements.pending_draft(material_gaps, requirements)
        usage = {'model': 'not_called:materials_required', 'input_tokens': 0, 'output_tokens': 0, 'retries': 0}
        enforce_length = False
    elif sectional:
        from app.services.section_generation import generate_sections, SECTION_PROTOCOL_VERSION
        data, usage = generate_sections(_call_json, client, system, prompt,
                                       sub_outline["sections"], validate_output,
                                       checkpoint_dir=Path(__file__).resolve().parents[2] / "var" / "section_runs" / str(project.id) / str(chapter.id))
        enforce_length = False
        sub_outline["generation_mode"] = "sectional"
        sub_outline["generation_protocol_version"] = SECTION_PROTOCOL_VERSION
        sub_outline['structure_normalizations'] = usage.get('structure_normalizations', [])
    else:
        data, usage = _call_json(
            client, system, prompt, validate_output,
            max_tokens=CHAPTER_MAX_TOKENS, purpose="chapter",
        )
    # 子大纲是独立的一次 LLM 调用，token 一并计入本章消耗
    sub_usage = sub_outline.get("usage") or {}
    # D19：公开资料取证也是独立的多轮调用，token 同样计入本章
    research_usage = research.usage or {}
    usage["input_tokens"] = (
        int(usage.get("input_tokens") or 0)
        + int(sub_usage.get("input_tokens") or 0)
        + int(research_usage.get("input_tokens") or 0)
    )
    usage["output_tokens"] = (
        int(usage.get("output_tokens") or 0)
        + int(sub_usage.get("output_tokens") or 0)
        + int(research_usage.get("output_tokens") or 0)
    )
    def save_diagnostic(stage, payload):
        if diagnostic_dir is None:
            return
        directory = Path(diagnostic_dir)
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (stage + '.json')
        if path.exists():
            raise ValueError('诊断文件已存在，不能覆盖上次生成证据')
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding='utf-8')

    if indicator_card is not None:
        save_diagnostic('indicator-card', indicator_card['diagnostics'])
    save_diagnostic('model-output', data)
    save_diagnostic('generation-brief', {'text': skill.get('generation_brief', '') if skill else '',
        'skill_hash': skill['content_hash'] if skill else None,
        'present_in_user_prompt': bool(skill and skill.get('generation_brief') and skill['generation_brief'].strip() in prompt)})
    prepared = _prepare(data)
    save_diagnostic('normalized-output', prepared)
    if sectional and sub_outline.get("source") == "skill_professional_profile":
        # 专业目录逐项检查，避免把具体专业标题误判为缺少泛称“说明/方案”。
        headings = {_normalize_ws(b.get("text", "")) for b in prepared["blocks"] if b.get("type") == "heading"}
        expected = [part["title"] for part in sub_outline["sections"]]
        prepared["coverage"] = {"multi": True, "topics": expected,
                                "missing": [title for title in expected if _normalize_ws(title) not in headings],
                                "headings": sorted(headings)}

    # 多主题缺失 → 自动重生成一次（带缺失主题提示）；仍缺则保留 blocker issue
    topic_regenerated = False
    if not material_gaps and not sectional and prepared["coverage"]["multi"] and prepared["coverage"]["missing"]:
        missing_instruction = topic_coverage.missing_topic_instruction(
            chapter.title, prepared["coverage"]["missing"]
        )
        try:
            retry_prompt = prompt + "\n\n【缺失主题重生成要求】\n" + missing_instruction
            data2, usage2 = _call_json(
                client,
                system,
                retry_prompt,
                validate_output,
                max_tokens=CHAPTER_MAX_TOKENS,
                purpose="chapter-topic-retry",
            )
            usage = {
                "model": usage2.get("model") or usage.get("model") or "",
                "input_tokens": int(usage.get("input_tokens") or 0)
                + int(usage2.get("input_tokens") or 0),
                "output_tokens": int(usage.get("output_tokens") or 0)
                + int(usage2.get("output_tokens") or 0),
                "retries": int(usage.get("retries") or 0) + int(usage2.get("retries") or 0),
            }
            prepared2 = _prepare(data2)
            topic_regenerated = True
            warnings.append("首次生成缺少主题小节，已自动重生成一次（旧候选未落库）。")
            if len(prepared2["coverage"]["missing"]) <= len(prepared["coverage"]["missing"]):
                prepared = prepared2
            else:
                warnings.append("重生成结果的主题覆盖未改善，保留首次结果。")
        except Exception as exc:  # noqa: BLE001 - 重生成失败不阻断，保留首次结果
            logger.warning("章节 %s 缺失主题重生成失败：%s", chapter.id, exc)
            warnings.append(
                f"缺失主题自动重生成失败（{type(exc).__name__}），保留首次结果：{str(exc)[:120]}"
            )

    issues = prepared["issues"]
    if excluded_requirements or excluded_facts:
        issues.append(issue_state.make_issue('INPUT_SOURCE_UNUSABLE', 'blocker',
            '本章输入存在失效来源关联，相关要求/事实已排除，须修复资料关系并重新生成。',
            detail={'requirement_ids': [str(r.id) for r in excluded_requirements],
                    'fact_ids': [str(f.id) for f in excluded_facts]}))
    blocks = prepared["blocks"]
    claims = prepared["claims"]
    issues.extend(_segment_reference_issues(blocks, facts))
    responses = prepared["responses"]
    open_questions = prepared["open_questions"]
    topic_check = prepared["coverage"]
    topic_issue = topic_coverage.missing_topic_issue(chapter.title, topic_check)
    if topic_issue:
        issues.append(topic_issue)
        warnings.append(
            f"多主题章节仍缺少小节：{'、'.join(topic_check['missing'])}（请人工补充；分节稿保留已有专业内容）。"
        )

    # ---- 数值校验：数值必须由“该段引用的”事实/原文支撑 ----
    allowed = _allowed_number_corpus(requirements, facts, evidence_blocks, project, chapter)
    # D17：冲突/舍入清单里的“合计”“差值”是服务端确定性算出来的，
    # 允许正文引用（否则模型按要求写 24.29/1.01 反而会被当成编造）。
    consistency_numbers_by_fact: dict[str, set[str]] = {}
    for item in numeric_results:
        tokens = (
            [item.get("sum"), item.get("diff"), (item.get("total") or {}).get("value")]
            + [comp.get("value") for comp in item.get("components") or []]
            + [
                f"{float(item.get('relative_diff') or 0) * 100:.2f}",
                f"{float(item.get('relative_diff') or 0) * 100:.1f}",
            ]
        )
        nums: set[str] = set()
        for token in tokens:
            if token not in (None, ""):
                for number in _numbers_in(str(token)):
                    nums.add(_normalize_number(number))
        allowed |= nums
        fact_ids = [(item.get("total") or {}).get("fact_id")] + [
            comp.get("fact_id") for comp in item.get("components") or []
        ]
        for fact_id in fact_ids:
            if fact_id:
                consistency_numbers_by_fact.setdefault(str(fact_id), set()).update(nums)
    numeric_repair = {'attempted': False, 'applied': False}
    # D34/B1：指标真阳性在修复循环之前先检测，命中块纳入定向修复目标；
    # 修复后（本函数后部 safety net）复跑，仍命中的照旧落 issue。
    indicator_precheck = {'issues': [], 'targets': [], 'directives': []}
    if indicator_card is not None:
        indicator_current_values = regional_indicators.selected_value_map(indicator_card['groups'])
        indicator_precheck['issues'] = regional_indicators.detect_inconsistent_values(
            blocks, current_values=indicator_current_values,
            groups=indicator_card['groups'])
        indicator_precheck['issues'].extend(regional_indicators.detect_card_violations(blocks,indicator_card['groups']))
        indicator_precheck['targets'] = sorted({
            str(occurrence.get('block_id'))
            for issue in indicator_precheck['issues']
            for occurrence in ((issue.get('detail') or {}).get('occurrences') or [])
            if occurrence.get('block_id')
        })
        indicator_precheck['directives'] = regional_indicators.repair_directives(indicator_card['groups'])
    if not material_gaps and (sectional or proposal_requirements.enabled(skill)):
        from app.services.chapter_repair import repair_overview
        issue_targets = [i.get('block_id') for i in issues if i.get('code') in (
            'CLAIM_MISSING_FACT', 'CLAIM_MISSING_SOURCE', 'INVALID_SOURCE_ID',
            'INVALID_FACT_REF', 'CLAIM_QUOTE_TYPE_INVALID', 'CLAIM_PARAPHRASE_NO_SOURCE',
            'CLAIM_QUOTE_MISMATCH', 'CLAIM_QUOTE_MISSING', 'CLAIM_PARAPHRASE_QUOTED')]
        issue_targets = list(dict.fromkeys(issue_targets + indicator_precheck['targets']))
        numeric_repair, repair_usage = repair_overview(client, blocks, claims, facts, evidence_blocks,
            allowed, consistency_numbers_by_fact, research, doc_titles,
            writing_context=skill_fragment,
            issue_targets=issue_targets,
            indicator_directives=indicator_precheck['directives'] or None)
        for key in ('input_tokens', 'output_tokens', 'retries'):
            usage[key] = int(usage.get(key) or 0) + int(repair_usage.get(key) or 0)
        if numeric_repair.get('applied'):
            for issue in issues:
                if issue.get('block_id') in numeric_repair['block_ids'] and issue.get('code') in (
                    'CLAIM_MISSING_FACT', 'CLAIM_MISSING_SOURCE', 'INVALID_SOURCE_ID', 'INVALID_FACT_REF',
                    'CLAIM_QUOTE_TYPE_INVALID', 'CLAIM_PARAPHRASE_NO_SOURCE',
                    'CLAIM_QUOTE_MISMATCH', 'CLAIM_QUOTE_MISSING', 'CLAIM_PARAPHRASE_QUOTED'):
                    issue_state.transition(issue, 'verified', note='模型已定向修复本段引用，并重新通过来源及数值校验')
        elif numeric_repair.get('attempted'):
            warnings.append('定向引用修复未通过，已保留原候选并继续严格校验：' + numeric_repair.get('error', ''))
    from app.services import generation_style_review
    style_review = {'attempted': False, 'changed': [], 'remaining': {}}
    if not material_gaps and skill and (skill.get('generation_review_phrases') or
                  (settings.generation_evidence_review and skill.get('generation_evidence_review'))):
        contract_issues=scope_lock.detect_scope_inflation(
            blocks,scope_fact_list,project_stage=project.service_stage)
        contract_issues+=consistency_rules.detect_unmarked_conflicts(
            [(b['id'],_block_search_text(b))for b in blocks],numeric_results)
        review_skill = skill if settings.generation_evidence_review else {**skill, 'generation_evidence_review': False}
        style_review, style_usage = generation_style_review.revise(
            client, blocks, claims, facts, evidence_blocks, allowed, consistency_numbers_by_fact,
            research, doc_titles, skill=review_skill, chapter=chapter,
            contract_issues=contract_issues,project_stage=project.service_stage,numeric_results=numeric_results,
            checkpoint_dir=Path(diagnostic_dir)/'style-checkpoints' if diagnostic_dir else None)
        for key in ('input_tokens', 'output_tokens', 'retries'):
            usage[key] = int(usage.get(key) or 0) + int(style_usage.get(key) or 0)
        if style_review['changed']:
            from app.services.review_sidecars import invalidate
            sidecars, open_questions, issues, _ = invalidate(
                {'requirement_responses': responses}, open_questions, issues,
                style_review['changed'], 'initial-model-output')
            responses = sidecars['requirement_responses']
        save_diagnostic('generation-style-review', style_review)
    acceptance = {'attempted': False, 'changed': [], 'compiled_controls': [], 'remaining_issues': []}
    if proposal_requirements.enabled(skill) and not material_gaps:
        from app.services import proposal_acceptance
        acceptance, acceptance_usage = proposal_acceptance.apply(client, blocks, claims, facts,
            evidence_blocks, allowed, consistency_numbers_by_fact, research, doc_titles,
            obligations=obligations, skill_fragment=skill_fragment)
        for key in ('input_tokens','output_tokens','retries'):
            usage[key]=int(usage.get(key) or 0)+int(acceptance_usage.get(key) or 0)
        _ensure_unique_claim_ids(claims, issues)
    save_diagnostic('before-number-sanitization', {'blocks': blocks, 'claims': claims, 'issues': issues,
                                                 'numeric_repair': numeric_repair,
                                                 'indicator_precheck': indicator_precheck})
    sanitize_diagnostic: list[dict] = []
    extra_source_numbers = (
        {
            f"{chapter_research.PUBLIC_ID_PREFIX}{item['id']}": {
                _normalize_number(x) for x in _numbers_in(item.get("excerpt") or "")
            }
            for item in research.sources
        }
        if research.sources
        else None
    )
    redacted_by_block = _sanitize_numbers(
        blocks,
        claims,
        facts,
        evidence_blocks,
        allowed,
        issues,
        open_questions,
        consistency_numbers_by_fact=consistency_numbers_by_fact,
        extra_source_numbers=extra_source_numbers,
        diagnostic=sanitize_diagnostic,
        adopted_resources=[personnel_table] if personnel_table else None,
    )

    save_diagnostic('sanitize-diagnostic', {'entries': sanitize_diagnostic,
                                            'redacted_by_block': redacted_by_block})
    save_diagnostic('after-number-sanitization', {'blocks': blocks, 'claims': claims, 'issues': issues,
                                                'redacted_by_block': redacted_by_block})
    # 含被移除数值的 claim 一并丢弃（否则 quote 与已清洗正文不一致）
    kept_claims = []
    for claim in claims:
        nums = _numbers_in(claim.get("quote") or "")
        bad = [n for n in nums if n in (redacted_by_block.get(claim["block_id"]) or {})]
        if bad:
            reasons = {redacted_by_block[claim["block_id"]][n] for n in bad}
            code = (
                "CLAIM_FABRICATED_NUMBER"
                if "fabricated" in reasons
                else "CLAIM_UNSUPPORTED_NUMBER"
            )
            issues.append(
                {
                    "code": code,
                    "severity": "blocker",
                    "block_id": claim["block_id"],
                    "message": f"claim 引用了不被所引来源支持的数值 {', '.join(bad)}，已丢弃该 claim",
                    "detail": {"numbers": bad, "reasons": sorted(reasons)},
                }
            )
            continue
        kept_claims.append(claim)
    claims = kept_claims

    # D16：正文不留占位符；被拦下的数值仍保留在 open_questions 供人工补来源
    replaced_placeholders = _finalize_placeholders(blocks)
    if replaced_placeholders:
        warnings.append(
            f"已移除{replaced_placeholders}处无依据数值所在语句；"
            "原始数值与原因见待确认问题，不能据此认定内容已修复。"
        )
    # D33/B2：清洗后清空的块不得以 REGEN 占位留在正文。
    # 先沿用同章上一有效稿的对应块（含 claims），否则移除该块并登记 blocker + 待确认。
    recovered_blocks = _recover_failed_blocks(
        db, chapter, blocks, claims, responses, issues, open_questions, warnings,
        facts=facts,
        evidence_blocks=evidence_blocks,
        allowed_numbers=allowed,
        extra_source_numbers=extra_source_numbers,
        consistency_numbers_by_fact=consistency_numbers_by_fact,
        indicator_groups=indicator_card['groups'] if indicator_card is not None else None,
    )
    # P2：合并/沿用后 claim id 必须唯一；重复会导致按 id 建字典时静默覆盖。
    _ensure_unique_claim_ids(claims, issues)
    if recovered_blocks:
        warnings.append(
            f"本节共 {recovered_blocks} 个正文块清洗后为空，已按旧稿沿用或移出正文；"
            "内容完整性仍须人工复核。"
        )

    # ---- D28：防御性/免责性表述检测 → 模型重写一次 → 仍不通过记 issue ----
    if getattr(settings, "style_defensive_rewrite", False):
        removed_defensive_blocks = _rewrite_defensive_statements(
            client, blocks, claims, allowed, issues, warnings
        )
        if removed_defensive_blocks:
            responses = [
                {
                    **response,
                    "block_ids": [
                        block_id
                        for block_id in (response.get("block_ids") or [])
                        if str(block_id) not in removed_defensive_blocks
                    ],
                }
                for response in responses
            ]
            warnings.append(
                f"{len(removed_defensive_blocks)} 个正文块因只含防御性表述/占位符被整段删除，"
                "对应要求的覆盖度须由重新生成补足。"
            )

    # ---- D17：问题单状态机 + 病句重写 + 冲突/范围/越界后置检查 ----
    issues.extend(foreign_evidence_issues)
    numeric_codes = {
        "FABRICATED_NUMBER",
        "UNSUPPORTED_BY_CITED_SOURCE",
        "NUMERIC_BLOCK_UNSOURCED",
        "CLAIM_FABRICATED_NUMBER",
        "CLAIM_UNSUPPORTED_NUMBER",
    }
    for issue in issues:
        if issue.get("code") in numeric_codes:
            # 数值替换已在 _sanitize_numbers + _finalize_placeholders 中真实执行
            if (issue.get("detail") or {}).get("superseded_by_fallback"):
                # D34/B3：块已被旧稿沿用，问题指向的是未采纳的新稿尝试；保留注记，不改写语义。
                issue.setdefault("status", "found")
                continue
            issue_state.transition(issue, "applied", note="无依据语句已移除；内容完整性仍需重新生成确认")
        elif not issue.get("status"):
            issue["status"] = "found"

    anomalies = style_lint.detect_sentence_anomalies(blocks)
    if anomalies:
        _rewrite_anomalous_sentences(
            client, blocks, anomalies, allowed, issues, warnings
        )
    _normalize_terminal_punctuation(blocks)

    # D33/B1 safety net：同指标同单位多值（不满足“变动指标+各自标明不同原年”豁免）
    # 只检测不改写，追加 major issue 供人工核对。
    if indicator_card is not None:
        indicator_issues = regional_indicators.detect_inconsistent_values(
            blocks, current_values=regional_indicators.selected_value_map(indicator_card['groups']),
            groups=indicator_card['groups']
        )
        indicator_issues.extend(regional_indicators.detect_card_violations(blocks,indicator_card['groups']))
        if indicator_issues:
            issues.extend(indicator_issues)
            warnings.append(
                f"概况正文有 {len(indicator_issues)} 组区域指标同单位多值且未分别标明不同年度，"
                "已记 major issue，须人工核对统一来源。"
            )

    # 冲突数值未标注（T02）：正文出现冲突组数值但无“冲突/以澄清为准”说明
    block_texts = [
        (str(block.get("id") or ""), _block_search_text(block))
        for block in blocks
        if isinstance(block, dict)
    ]
    conflict_issues = consistency_rules.detect_unmarked_conflicts(block_texts, numeric_results)
    if conflict_issues:
        issues.extend(conflict_issues)
        warnings.append(
            f"正文有 {len(conflict_issues)} 处冲突数值未按双口径标注，已记 blocker。"
        )

    # 合同范围外阶段（T04）
    scope_issues = scope_lock.detect_scope_inflation(
        blocks, scope_fact_list, project_stage=project.service_stage
    )
    if scope_issues:
        issues.extend(scope_issues)
        warnings.append(
            f"正文出现 {len(scope_issues)} 处合同范围外阶段，已记 blocker。"
        )

    # 生成正文中的越界实体（T11）
    foreign_body_issues = foreign_entity.detect_foreign_entities(blocks, foreign_whitelist)
    if foreign_body_issues:
        issues.extend(foreign_body_issues)
        warnings.append(
            f"正文出现 {len(foreign_body_issues)} 处其他项目/地区/分区实体，已记 blocker。"
        )

    # Removing a number cannot prove required content has become complete and correct.
    fallback_by_block = {
        str(issue.get("block_id")): issue.get("detail") or {}
        for issue in issues
        if issue.get("code") == "GENERATION_FALLBACK_TO_PRIOR" and issue.get("block_id")
    }
    for block_id in redacted_by_block:
        fallback = fallback_by_block.get(block_id)
        if fallback:
            # D34/B3：新稿尝试的 blocker 仍保留，但注明块现值已换成旧稿，避免误导复核。
            revision = fallback.get("source_revision")
            issues.append(issue_state.make_issue(
                'EVIDENCE_REGEN_REQUIRED', 'blocker',
                f'本块新稿无依据语句已移除；当前块已改用第{revision}版同位置旧稿，'
                '原问题针对未采纳的新稿尝试，须人工复核沿用内容与本章资料是否一致。',
                status='found', block_id=block_id,
                detail={
                    'superseded_by_fallback': True,
                    'fallback_source_revision': revision,
                    'fallback_source_block_id': fallback.get('source_block_id'),
                    'status_note': (
                        f'该问题针对未采纳的新稿尝试；块现值已替换为第{revision}版同位置旧稿，'
                        '旧稿沿用时未重新验证，处理时以当前块内容为准。'
                    ),
                },
            ))
        else:
            issues.append(issue_state.make_issue('EVIDENCE_REGEN_REQUIRED', 'blocker',
                '本块无依据语句已移除，须由配置模型补正资料关联或重新生成并复核内容完整性。',
                status='found', block_id=block_id))
    for block_id, text in block_texts:
        if re.search(r'第\s*按招标文件载明\s*段|按招标文件载明\s*(?:摄氏度|毫米|公里|米|km|mm)', text):
            issues.append(issue_state.make_issue('BROKEN_NUMERIC_REPLACEMENT', 'blocker',
                '正文残留数值替换病句，须重新生成该块。', block_id=block_id))

    word_count = _word_count(blocks)
    length_min, length_max = document_policy.length_bounds(chapter, selected_guidance.get('recommended_length') if selected_guidance else None)
    if enforce_length and not (length_min <= word_count <= length_max):
        issues.append(
            {
                "code": "CHAPTER_LENGTH_OUT_OF_RANGE",
                "severity": "minor",
                "message": (
                    f"本章正文 {word_count} 字，不在目标区间 "
                    f"{length_min}~{length_max} 字内，请按实质内容复核。"
                ),
                "detail": {
                    "word_count": word_count,
                    "min": length_min,
                    "max": length_max,
                },
            }
        )
        warnings.append(
            f"本章正文 {word_count} 字，低于/超出目标区间 "
            f"{length_min}~{length_max} 字。"
        )

    # ---- D14：专业包确定性审查规则（只提示，不改写正文） ----
    if skill is not None:
        from app.services import professional_checks
        issues.extend(professional_checks.standards_issues(chapter, blocks, claims, evidence_blocks, skill=skill, as_of=as_of))
        skill_issues = skill_service.review_generated_content(skill, blocks, claims)
        if skill_issues:
            issues.extend(skill_issues)
            warnings.append(
                f"专业包审查发现 {len(skill_issues)} 条规则提示，已写入 issue 供人工复核。"
            )

    # ---- D16/D17：文风 lint（元叙述/占位符/清单罗列/超长句；病句已单独处理） ----
    lint_issues = [
        issue
        for issue in (style_lint.lint_blocks(blocks) if not material_gaps else [])
        if issue.get("code") != "SENTENCE_ANOMALY"
        and not (
            issue.get("code") == "STYLE_DEFENSIVE"
            and getattr(settings, "style_defensive_rewrite", False)
        )
    ]
    if lint_issues:
        issues.extend(lint_issues)
        warnings.append(
            f"文风校核发现 {len(lint_issues)} 条提示（元叙述/占位符/清单罗列/超长句），已写入 issue。"
        )

    # ---- D19：公开资料取证结果（触发但不可用 → 提示级 RESEARCH_UNAVAILABLE） ----
    research_missing_topics: list[str] = []
    if research.triggered:
        if research.ok:
            covered_text = "\n".join(block.get("text") or "" for block in blocks if isinstance(block, dict))
            expected_topics = ('位置', '地形', '水文') if '总体方案' in chapter.title else ("位置", "地形", "气候", "水文", "资源", "社会经济")
            for topic in expected_topics:
                if topic not in covered_text:
                    research_missing_topics.append(topic)
            if research_missing_topics:
                issues.append(
                    issue_state.make_issue(
                        "RESEARCH_COVERAGE_GAP",
                        "minor",
                        f"公开资料未覆盖以下区域背景主题：{'、'.join(research_missing_topics)}；"
                        "对应小节需人工补充来源后复核。",
                        detail={"missing_topics": research_missing_topics},
                    )
                )
                warnings.append(
                    f"公开资料未覆盖 {'、'.join(research_missing_topics)}，已记提示供人工补资料。"
                )
        else:
            issues.append(
                issue_state.make_issue(
                    "RESEARCH_UNAVAILABLE",
                    "minor",
                    "本章为工程概况型章节，但本次联网公开资料取证未取得可用来源"
                    + (f"（{research.error}）" if research.error else "（工具预算用尽或全部请求被拒绝）")
                    + "；区域背景按现有资料撰写，未覆盖的小节不写入正文，需人工补充的资料项列入待确认清单。",
                    detail={
                        "tool_calls": len(research.tool_calls),
                        "stop_reason": research.stop_reason,
                        "error": research.error,
                    },
                )
            )

    quality_review = {'attempted': False, 'automatic_approval': False}
    if not material_gaps and skill and selected_guidance and selected_guidance['key'] in skill.get('quality_review_chapters', []):
        from app.services import proposal_quality
        quality_review['attempted'] = True
        try:
            quality_data, quality_usage = proposal_quality.audit(
                client, chapter, blocks, facts, requirements, evidence_blocks, skill=skill)
            quality_review.update(findings=quality_data['findings'], usage=quality_usage)
            issues.extend(proposal_quality.issues_from_findings(quality_data))
            for key in ('input_tokens', 'output_tokens', 'retries'):
                usage[key] = int(usage.get(key) or 0) + int(quality_usage.get(key) or 0)
        except (LLMError, ValueError, json.JSONDecodeError) as exc:
            quality_review['error_code'] = getattr(exc, 'code', type(exc).__name__)
            issues.append(issue_state.make_issue('PROPOSAL_QUALITY_REVIEW_FAILED', 'blocker',
                '专业成稿审读未完成，须重新审读；不能以生成成功替代成稿合格。'))
        save_diagnostic('proposal-quality-review', quality_review)

    contract_issues = proposal_requirements.contract_findings(obligations, blocks)
    if proposal_requirements.enabled(skill):
        from app.services.proposal_acceptance import method_findings
        contract_issues += method_findings(blocks)
    issues.extend(contract_issues)
    if material_gaps:
        issues.append(issue_state.make_issue('BUSINESS_MATERIALS_REQUIRED', 'blocker',
            '缺少本项目真实人员或业绩证明，已保留简短待补清单；未调用模型生成说明性正文。',
            detail={'materials': material_gaps, 'automatic_approval': False}))
    if proposal_requirements.enabled(skill) and chapter_role == 'schedule' and not any(proposed_schedule.validated(b, evidence_blocks) for b in blocks):
        issues.append(issue_state.make_issue('PROPOSED_SCHEDULE_REQUIRED', 'blocker',
            '缺少总周期内可执行的拟定阶段进度表，不能以进度原则替代计划。'))
    final_style_hits = generation_style_review.hits(blocks, skill.get('generation_review_phrases') or []) if skill else {}
    for bid, reasons in style_review.get('remaining',{}).items():
        final_style_hits.setdefault(bid,[]).extend(reasons)
    for bid, phrases in final_style_hits.items():
        issues.append(issue_state.make_issue('GENERATION_STYLE_REVIEW_REQUIRED', 'blocker',
            '生成复核仍有未解决问题，须按明细完成模型修订和证据复核。',
            block_id=bid if bid in {b['id'] for b in blocks} else None, detail={'phrases':phrases}))
    has_refs = any(claim.get("source_ids") or claim.get("fact_refs") for claim in claims)
    if issues or open_questions:
        source_state = "needs_check"
    elif has_refs:
        source_state = "has_sources"
    else:
        source_state = "none"

    issues = issue_state.normalize_issues(issues)

    content = {
        "blocks": blocks,
        "claims": claims,
        "requirement_responses": responses,
        # D19：本次取证到的公开资料（含未引用项，页面可标记"已取证未引用"；不含抓取正文全文）
        "public_sources": [
            {
                "id": item["id"],
                "url": item["url"],
                "title": item["title"],
                "org": item["org"],
                "stat_year": item["stat_year"],
                "published_date": item["published_date"],
                "domain": item["domain"],
                "excerpt": item["excerpt"],
                "status": item["status"],
                "content_sha256": item.get('content_sha256'),
                "fetched_at": item["fetched_at"],
                "cited": any(
                    f"{chapter_research.PUBLIC_ID_PREFIX}{item['id']}" in (claim.get("public_source_ids") or [])
                    for claim in claims
                ),
            }
            for item in research.sources
        ],
    }
    adopted_bindings = prepared.get("adopted_source_bindings") or []
    if personnel_table:
        from app.services.section_generation import validate_business_tables_and_bases
        try:
            validate_business_tables_and_bases(content, {'resource_table':personnel_table})
        except ValueError as exc:
            # 保留最终失败时的正文/引用/绑定证据，避免只能重新生成才能追溯。
            save_diagnostic('final-resource-validation-error', {
                'error': str(exc), 'blocks': blocks, 'claims': claims,
                'adopted_source_bindings': adopted_bindings,
            })
            raise
    snapshot = {
        "adopted_personnel_table": ({k:personnel_table[k] for k in ('source_id','adoption_fact_id','content_sha256','as_of')}
                                    if personnel_table else None),
        "organization_role_context": ({k: organization_roles[k] for k in
            ('source_id', 'adoption_fact_id', 'content_sha256', 'as_of', 'historical_replay_only', 'person_count', 'roles')}
            if organization_roles else None),
        "adopted_source_bindings": adopted_bindings,
        "numeric_repair": numeric_repair,
        "model_candidate": prepared.get('model_candidate'),
        "generation_style_review": style_review,
        "proposal_quality_review": quality_review,
        "requirement_routing": {'version': 'semantic-v1' if proposal_requirements.enabled(skill) else 'legacy',
                                'added_ids': routing_added, 'retained_mapped_ids': mapped_ids},
        "contract_response": {'obligations': obligations, 'issues': contract_issues},
        "acceptance_controls": acceptance,
        "business_materials": {'status': 'needs_materials' if material_gaps else 'requires_review', 'missing': material_gaps},
        "standards_lookup": standards_result,
        "as_of": as_of,
        "personnel_query": {"person_ids": personnel_candidates['person_ids'],
                            "candidate_count": len(personnel_candidates['items']),
                            "availability_is_not_project_assignment": True},
        "requirement_revision_ids": [str(r.id) for r in requirements],
        "fact_revision_ids": [str(f.id) for f in facts],
        "source_block_ids": [str(b.id) for b in evidence_blocks],
        "model": usage["model"],
        "requested_model": usage.get('requested_model') or getattr(client, 'model', ''),
        "prompt_hash": _sha256(system + "\n" + prompt),
        "schema_version": SCHEMA_VERSION,
        "scope_hash": _sha256(
            "|".join(
                sorted(
                    [str(r.id) for r in requirements]
                    + [str(f.id) for f in facts]
                    + [str(b.id) for b in evidence_blocks]
                )
            )
        ),
        "skill_versions": skill_versions,
        "skill_content_hash": skill['content_hash'] if skill else None,
        "generation_job_id": generation_runtime.job_id(),
        "skill_fallback_from": skill.get('fallback_from') if skill else None,
        "skill_evaluation_mode": evaluation_skill_root is not None,
        "skill_name": skill_name,
        "skill_guidance": {'key': selected_guidance['key'] if selected_guidance else None,
                           'title': chapter.title, 'section_key': chapter.section_key,
                           'method_topics': selected_guidance.get('method_topics', []) if selected_guidance else [],
                           'generation_brief_injected': bool(skill and skill.get('generation_brief'))},
        "document_policy": {'kind': document_policy.kind(chapter.title, chapter.section_key),
                            'target_length': document_policy.effective_target(chapter, selected_guidance.get('recommended_length') if selected_guidance else None),
                            'requested_target_length': chapter.target_length, 'length_bounds': [length_min, length_max]},
        "method_assets": [{'block_id': b['id'], 'asset_key': b['asset_key'], 'asset_hash': b['asset_hash']}
                          for b in blocks if b.get('type') in ('equation', 'diagram')],
        "instruction": instruction,
        # D11：一级章节正文包含的二级小节（标题与章节 ID 快照）
        "subsection_chapter_ids": [str(child.id) for child in subsections],
        "subsection_titles": [child.title for child in subsections],
        # D16：全篇蓝图层 / 前情摘要 / 子大纲 / 多主题覆盖
        "blueprint_id": str(blueprint_row.id) if blueprint_row else None,
        "blueprint_version": blueprint_row.version if blueprint_row else None,
        "blueprint_projection_overrides": blueprint_overrides,
        "prior_context": {
            "chapters": prior.get("chapters") or [],
            "terminology_count": prior.get("terminology_count", 0),
            "truncated": bool(prior.get("truncated")),
        },
        "sub_outline": sub_outline,
        "topic_coverage": topic_check,
        "topic_regenerated": topic_regenerated,
        # D17：本次生成消费的数值一致性 / 合同范围锁定快照
        "numeric_consistency": numeric_results,
        # D33/B1：生成前区域背景指标选用卡的完整决策记录（同时写入 diagnostics）
        "regional_indicator_card": (
            {"groups": indicator_card["groups"]} if indicator_card else None
        ),
        "scope_lock": scope_lock.scope_summary(scope_fact_list),
        "foreign_entity_blocks": [
            issue.get("block_id") for issue in foreign_evidence_issues
        ],
        # D19：公开资料取证快照（触发/来源/工具调用/预算/降级原因）
        "research": {
            "cache_reused": research.cache_reused,
            "cutoff": research.cutoff,
            "coverage": research.coverage,
            "gaps": research.gaps,
            "triggered": research.triggered,
            "ok": research.ok,
            "sources": [
                {
                    "id": item["id"],
                    "url": item["url"],
                    "title": item["title"],
                    "org": item["org"],
                    "stat_year": item["stat_year"],
                    "status": item["status"],
                }
                for item in research.sources
            ],
            "tool_calls": len(research.tool_calls),
            "tool_errors": sum(1 for item in research.tool_calls if item.get("status") == "error"),
            "stop_reason": research.stop_reason,
            "rounds": research.rounds,
            "elapsed_ms": research.elapsed_ms,
            "error": research.error,
            "usage": {
                "input_tokens": int((research.usage or {}).get("input_tokens") or 0),
                "output_tokens": int((research.usage or {}).get("output_tokens") or 0),
            },
        },
    }

    latest_no = (
        db.query(func.max(ChapterRevision.revision))
        .filter(ChapterRevision.chapter_id == chapter.id)
        .scalar()
        or 0
    )
    revision = ChapterRevision(
        tenant_id=user.tenant_id,
        chapter_id=chapter.id,
        revision=int(latest_no) + 1,
        base_revision=None,
        content_json=content,
        input_snapshot=snapshot,
        model=usage["model"],
        prompt_version=PROMPT_VERSION,
        status="draft",
        source_state=source_state,
        issues=issues,
        open_questions=open_questions,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        sub_outline=sub_outline,
        created_by=user.id,
    )
    db.add(revision)
    db.flush()
    if proposal_requirements.enabled(skill):
        refreshed = list(dict.fromkeys([str(r.id) for r in requirements]))
        if refreshed != list(chapter.requirement_revision_ids or []):
            before_mapping = list(chapter.requirement_revision_ids or [])
            chapter.requirement_revision_ids = refreshed
            audit.record(db, user, 'chapter.requirements_refresh', 'chapter', chapter.id,
                         {'before': before_mapping, 'after': refreshed, 'added_by_semantics': routing_added})
    if instruction:
        # D14：整章按意见重写属于用户反馈；首次生成不计入反馈
        feedback_service.record_event(
            db,
            user,
            project_id=project.id,
            object_type="chapter_block",
            object_id=chapter.id,
            action="rewrite",
            instruction=instruction,
            before={
                "chapter_title": chapter.title,
                "previous_revision": int(latest_no),
            },
            after={
                "revision": revision.revision,
                "word_count": word_count,
                "citation_count": len({s for c in claims for s in (c.get("source_ids") or [])}),
                "fact_ref_count": len({f for c in claims for f in (c.get("fact_refs") or [])}),
                "issue_count": len(issues),
                "open_question_count": len(open_questions),
            },
            skill_version=skill_versions.get(skill_service.DEFAULT_SKILL_NAME),
            model=usage["model"],
        )
    audit.record(
        db,
        user,
        "chapter.generate",
        "chapter",
        chapter.id,
        {
            "revision": revision.revision,
            "source_state": source_state,
            "issues": len(issues),
            "open_questions": len(open_questions),
            "model": usage["model"],
            "input_tokens": usage["input_tokens"],
            "output_tokens": usage["output_tokens"],
            "instruction": instruction,
            "skill_versions": skill_versions,
            "blueprint_version": blueprint_row.version if blueprint_row else None,
            "topic_regenerated": topic_regenerated,
            "topic_missing": topic_check.get("missing") or [],
            # D19：公开资料取证（来源数/工具调用/降级）
            "research_triggered": research.triggered,
            "research_sources": len(research.sources),
            "research_tool_calls": len(research.tool_calls),
            "research_error": research.error,
        },
    )
    db.commit()
    db.refresh(revision)
    return {
        "revision": serialize_revision(revision),
        "issues": issues,
        "open_questions": open_questions,
        "warnings": warnings,
        "usage": usage,
        "skill_versions": skill_versions,
        "skill_name": skill_name,
    }


def generate_all_chapters(
    db: Session,
    user: User,
    project: Project,
    *,
    chapter_ids: list | None = None,
    instruction: str | None = None,
) -> dict:
    """按 order_no 顺序生成全部一级章节正文（含二级小节）。

    - 每章调用一次 `generate_chapter`，成功即落一个新 ChapterRevision；
    - 单章失败不阻断其他章节，真实错误原样记录在返回结果与审计里；
    - 不自动确认任何章节/版本，旧版本全部保留。
    """
    instruction = (instruction or "").strip() or None
    if instruction and len(instruction) > 4000:
        raise err("INSTRUCTION_TOO_LONG", "修改意见不能超过 4000 字", 422)

    roots = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project.id,
            Chapter.parent_id.is_(None),
            Chapter.level == 1,
            Chapter.archived.is_(False),
        )
        .order_by(Chapter.order_no, Chapter.created_at)
        .all()
    )
    if not roots:
        raise err("NO_OUTLINE", "项目还没有一级章节，请先在 P04 生成目录", 409)

    if chapter_ids is not None:
        if not chapter_ids:
            raise err("CHAPTER_IDS_EMPTY", "chapter_ids 不能为空数组；不传表示生成全部一级章节", 422)
        wanted = [str(value) for value in chapter_ids]
        by_id = {str(chapter.id): chapter for chapter in roots}
        invalid = [value for value in wanted if value not in by_id]
        if invalid:
            raise err(
                "CHAPTER_NOT_LEVEL1",
                "只能生成本项目未归档的一级章节",
                422,
                {"invalid_ids": invalid},
            )
        roots = [by_id[value] for value in wanted]
        roots.sort(key=lambda chapter: (chapter.order_no, str(chapter.created_at or "")))

    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    results: list[dict] = []
    for chapter in roots:
        try:
            result = generate_chapter(
                db,
                user,
                chapter,
                instruction=instruction,
                enforce_length=(chapter.level == 1),
            )
            revision = result["revision"]
            word_count = revision.get("word_count")
            length_range = ((revision.get('input_snapshot') or {}).get('document_policy') or {}).get('length_bounds') or document_policy.length_bounds(chapter)
            length_ok = (
                length_range[0] <= int(word_count) <= length_range[1]
                if word_count is not None and chapter.level == 1
                else None
            )
            usage_total["model"] = result["usage"].get("model") or usage_total["model"]
            usage_total["input_tokens"] += int(result["usage"].get("input_tokens") or 0)
            usage_total["output_tokens"] += int(result["usage"].get("output_tokens") or 0)
            usage_total["retries"] += int(result["usage"].get("retries") or 0)
            results.append(
                {
                    "chapter_id": str(chapter.id),
                    "title": chapter.title,
                    "order_no": chapter.order_no,
                    "status": "succeeded",
                    "revision_id": revision["id"],
                    "revision": revision["revision"],
                    "word_count": word_count,
                    "citation_count": revision.get("citation_count", 0),
                    "fact_ref_count": revision.get("fact_ref_count", 0),
                    "issue_count": len(result["issues"]),
                    "open_question_count": len(result["open_questions"]),
                    "input_tokens": result["usage"].get("input_tokens", 0),
                    "output_tokens": result["usage"].get("output_tokens", 0),
                    "target_length": chapter.target_length,
                    "length_ok": length_ok,
                    "warnings": result["warnings"],
                    "error": None,
                    "error_code": None,
                }
            )
        except Exception as exc:  # noqa: BLE001 - 单章失败要继续生成其他章节
            db.rollback()
            from app.services.generation_jobs import failure
            failure_detail = failure(exc)
            code = failure_detail['error_code']
            logger.exception("章节 %s 生成失败：%s", chapter.id, exc)
            results.append(
                {
                    "chapter_id": str(chapter.id),
                    "title": chapter.title,
                    "order_no": chapter.order_no,
                    "status": "failed",
                    "revision_id": None,
                    "revision": None,
                    "word_count": None,
                    "citation_count": 0,
                    "fact_ref_count": 0,
                    "issue_count": 0,
                    "open_question_count": 0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "target_length": chapter.target_length,
                    "length_ok": None,
                    "warnings": [],
                    "error": failure_detail['error'],
                    "error_code": str(code),
                    "error_details": failure_detail.get('error_details', {}),
                }
            )

    succeeded = sum(1 for item in results if item["status"] == "succeeded")
    failed = len(results) - succeeded
    audit.record(
        db,
        user,
        "project.chapters.generate_all",
        "project",
        project.id,
        {
            "total": len(results),
            "succeeded": succeeded,
            "failed": failed,
            "instruction": instruction,
            "chapters": [
                {
                    "chapter_id": item["chapter_id"],
                    "title": item["title"],
                    "status": item["status"],
                    "revision": item["revision"],
                    "word_count": item["word_count"],
                    "citation_count": item["citation_count"],
                    "fact_ref_count": item["fact_ref_count"],
                    "issue_count": item["issue_count"],
                    "open_question_count": item["open_question_count"],
                    "error_code": item["error_code"],
                }
                for item in results
            ],
            "model": usage_total["model"],
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
        },
    )
    db.commit()
    return {
        "project_id": str(project.id),
        "total": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "chapters": results,
        "usage": usage_total,
        "auto_confirmed": False,
        "warnings": (
            ["有章节生成失败，请查看每章 error 后重试单章；已成功章节的版本与内容均已保留。"]
            if failed
            else []
        ),
    }


def _is_uuid(value: str) -> bool:
    try:
        UUID(str(value))
        return True
    except (ValueError, TypeError):
        return False


# ---------------------------------------------------------------------------
# 人工编辑 / 版本读取 / 证据
# ---------------------------------------------------------------------------


def edit_revision(db: Session, user: User, base_rev: ChapterRevision, body) -> ChapterRevision:
    latest_no = (
        db.query(func.max(ChapterRevision.revision))
        .filter(ChapterRevision.chapter_id == base_rev.chapter_id)
        .scalar()
        or 0
    )
    if (
        body.base_revision != base_rev.revision
        or base_rev.revision != int(latest_no)
    ):
        raise err(
            "REVISION_CONFLICT",
            "版本冲突：该版本不是最新版本，请刷新后基于最新版本再保存",
            409,
            {"current_revision": int(latest_no), "base_revision": body.base_revision},
        )

    content = body.content_json
    if not isinstance(content, dict):
        raise err("INVALID_CONTENT", "content_json 必须是对象", 422)
    blocks = content.get("blocks")
    if not isinstance(blocks, list) or not blocks:
        raise err("INVALID_CONTENT", "content_json.blocks 必须是非空数组", 422)
    original_assets = {b['id']: b for b in (base_rev.content_json or {}).get('blocks', [])
                       if b.get('type') in ('equation', 'diagram')}
    for idx, block in enumerate(blocks):
        if not isinstance(block, dict) or block.get("type") not in BLOCK_TYPES:
            raise err(
                "INVALID_CONTENT",
                f"第 {idx + 1} 个 block 结构不合法",
                422,
            )
        if block.get('type') in ('equation', 'diagram'):
            original = original_assets.get(block.get('id'))
            if not original or any(block.get(k) != original.get(k) for k in ('type','asset_key','asset_hash','asset')):
                raise err('METHOD_ASSET_IMMUTABLE', '人工编辑不得改写冻结公式、来源或伪造新资产；请通过图文方案重新生成。', 422)
            from app.services.method_assets import validate_frozen
            try:
                validate_frozen(block)
            except ValueError as exc:
                raise err('METHOD_ASSET_INVALID', str(exc), 422)

    snapshot = dict(base_rev.input_snapshot or {})
    snapshot["model"] = "manual"
    # 人工编辑不会自动解决上一版的校验问题：原样带入，避免“改一个字就显示 0 issue”
    carried_issues = [
        {**item, "carried_from_revision": base_rev.revision}
        for item in (base_rev.issues or [])
        if isinstance(item, dict)
    ]
    carried_questions = [
        {**item, "carried_from_revision": base_rev.revision}
        for item in (base_rev.open_questions or [])
        if isinstance(item, dict)
    ]
    needs_check = bool(
        carried_issues
        or carried_questions
        or base_rev.source_state == "needs_check"
        or FABRICATED_MARK in json.dumps(content, ensure_ascii=False)
    )
    new_rev = ChapterRevision(
        tenant_id=base_rev.tenant_id,
        chapter_id=base_rev.chapter_id,
        revision=int(latest_no) + 1,
        base_revision=body.base_revision,
        content_json=content,
        input_snapshot=snapshot,
        model="manual",
        prompt_version=base_rev.prompt_version,
        status="draft",
        source_state="needs_check" if needs_check else base_rev.source_state,
        issues=carried_issues,
        open_questions=carried_questions,
        input_tokens=0,
        output_tokens=0,
        created_by=user.id,
    )
    db.add(new_rev)
    audit.record(
        db,
        user,
        "chapter.revision.edit",
        "chapter_revision",
        base_rev.id,
        {
            "chapter_id": str(base_rev.chapter_id),
            "base_revision": body.base_revision,
            "new_revision": new_rev.revision,
            "carried_issues": len(carried_issues),
            "carried_open_questions": len(carried_questions),
        },
    )
    db.commit()
    db.refresh(new_rev)
    return new_rev


def revision_evidence(db: Session, chapter: Chapter, revision: ChapterRevision) -> dict:
    snapshot = revision.input_snapshot or {}
    source_ids = [str(x) for x in (snapshot.get("source_block_ids") or [])]
    fact_ids = [str(x) for x in (snapshot.get("fact_revision_ids") or [])]
    sources = []
    if source_ids:
        try:
            uuids = [UUID(s) for s in source_ids if _is_uuid(s)]
        except (ValueError, TypeError):
            uuids = []
        blocks = (
            db.query(SourceBlock)
            .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
            .join(Document, Document.id == DocumentVersion.document_id)
            .filter(
                SourceBlock.id.in_(uuids),
                Document.project_id == chapter.project_id,
            )
            .order_by(SourceBlock.page_no)
            .all()
        )
        titles = _document_titles(db, blocks)
        for b in blocks:
            sources.append(
                {
                    "id": str(b.id),
                    "page_no": b.page_no,
                    "printed_page": b.printed_page,
                    "block_type": b.block_type,
                    "document_title": titles.get(str(b.id), ""),
                    "text": (b.text or "")[:1200],
                }
            )
    facts = []
    if fact_ids:
        try:
            uuids = [UUID(s) for s in fact_ids if _is_uuid(s)]
        except (ValueError, TypeError):
            uuids = []
        rows = (
            db.query(FactRevision)
            .filter(
                FactRevision.id.in_(uuids),
                FactRevision.project_id == chapter.project_id,
            )
            .all()
        )
        for f in rows:
            facts.append(
                {
                    "id": str(f.id),
                    "key": f.key,
                    "object_label": f.object_label,
                    "value": f.value,
                    "unit": f.unit,
                    "claim_type": f.claim_type,
                    "status": f.status,
                }
            )
    return {"sources": sources, "facts": facts}

"""D14：本地反馈 → 候选规则 → 人工审批 → 新 skill 版本（最小闭环）。

铁律：
- 候选只能由反馈归纳，必须带 source_feedback_ids；无法追溯的建议直接丢弃；
- 候选不得包含客户项目名、地名、阿拉伯数字或反馈原文长句；prompt 与落库前都做脱敏校验；
- draft 候选绝不自动生效；approve 才写 skill 文件并递增版本，旧版本 retired、可回滚；
- 反馈事件与审计分开：反馈是学习数据，审计是合规记录。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy.orm import Session

from app.errors import err
from app.llm import AnthropicCompatClient
from app.models import (
    FeedbackEvent,
    Membership,
    Project,
    SkillCandidate,
    SkillVersion,
    User,
)
from app.services import audit
from app.services import chapter_generation as cg
from app.services import skills as skill_service
from app.services.access import get_project_or_404, require_project_access

MAX_FEEDBACK = 40
DEFAULT_LIMIT = 20
MAX_CANDIDATES = 5
CANDIDATE_TYPES = ("rule", "prompt", "terminology", "example")
SENSITIVE_META_KEYS = {
    "quote",
    "value",
    "text",
    "instruction",
    "title",
    "old_text",
    "new_text",
    "before",
    "after",
}


# ---------------------------------------------------------------------------
# 权限与序列化
# ---------------------------------------------------------------------------


def require_skill_admin(db: Session, user: User, project_id: UUID | None = None) -> None:
    """POC 管理员规则：poc-admin 账号，或本项目/本机构任一项目的 owner/admin。"""
    if user.account == "poc-admin":
        return
    query = db.query(Membership).filter(
        Membership.tenant_id == user.tenant_id,
        Membership.user_id == user.id,
        Membership.role.in_(("owner", "admin")),
    )
    if project_id is not None:
        query = query.filter(Membership.project_id == project_id)
    if query.first() is None:
        raise err("FORBIDDEN", "仅管理员或项目负责人可管理专业包", 403)


def _check_candidate_access(db: Session, user: User, candidate: SkillCandidate) -> None:
    if candidate.tenant_id != user.tenant_id:
        raise err("FORBIDDEN", "无权访问该候选", 403)
    require_skill_admin(db, user)


def serialize_candidate(row: SkillCandidate) -> dict:
    return {
        "id": str(row.id),
        "skill_name": row.skill_name,
        "base_version": row.base_version,
        "type": row.type,
        "title": row.title,
        "diff_json": row.diff_json or {},
        "rationale": row.rationale,
        "source_feedback_ids": row.source_feedback_ids or [],
        "status": row.status,
        "reviewer_id": str(row.reviewer_id) if row.reviewer_id else None,
        "reviewed_at": row.reviewed_at.isoformat() if row.reviewed_at else None,
        "review_note": row.review_note,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


# ---------------------------------------------------------------------------
# 反馈筛选与脱敏
# ---------------------------------------------------------------------------


def _used_feedback_ids(db: Session, user: User, skill_name: str) -> set[str]:
    rows = (
        db.query(SkillCandidate)
        .filter(
            SkillCandidate.tenant_id == user.tenant_id,
            SkillCandidate.skill_name == skill_name,
        )
        .all()
    )
    used: set[str] = set()
    for row in rows:
        used.update(str(x) for x in (row.source_feedback_ids or []))
    return used


def _pending_feedback(
    db: Session,
    user: User,
    skill_name: str,
    project_id: UUID | None,
    limit: int,
) -> list[FeedbackEvent]:
    used = _used_feedback_ids(db, user, skill_name)
    query = db.query(FeedbackEvent).filter(FeedbackEvent.tenant_id == user.tenant_id)
    if project_id is not None:
        query = query.filter(FeedbackEvent.project_id == project_id)
    rows = query.order_by(FeedbackEvent.created_at.desc()).limit(200).all()
    picked = [row for row in rows if str(row.id) not in used][: max(1, min(limit, MAX_FEEDBACK))]
    picked.sort(key=lambda row: row.created_at or datetime.min)
    return picked


def _project_tokens(db: Session, user: User, project_id: UUID | None) -> list[str]:
    query = db.query(Project).filter(Project.tenant_id == user.tenant_id)
    if project_id is not None:
        query = query.filter(Project.id == project_id)
    tokens: list[str] = []
    generic = (
        "防洪治理工程",
        "勘察设计",
        "治理工程",
        "工程",
        "项目",
        "勘察",
        "设计",
        "服务",
        "建设",
        "技术",
        "咨询",
        "采购",
    )
    for project in query.all():
        name = str(project.name or "").strip()
        if not name:
            continue
        if name not in tokens:
            tokens.append(name)
        core = name
        for word in generic:
            core = core.replace(word, "|")
        for token in re.split(r"[|，,、（）()\s]+", core):
            token = token.strip()
            # 只把足够长的地名/工程名片段视为敏感词，避免“勘察设计”这类通用词误伤
            if len(token) >= 3 and token not in tokens:
                tokens.append(token)
    return tokens


def _mask_text(text: str | None, project_tokens: list[str], limit: int = 600) -> str:
    value = str(text or "")
    for token in sorted(project_tokens, key=len, reverse=True):
        if token:
            value = value.replace(token, "【项目】")
    value = re.sub(r"[0-9]", "#", value)
    return value.strip()[:limit]


def _safe_meta(value: dict | None) -> dict:
    if not isinstance(value, dict):
        return {}
    out: dict = {}
    for key, item in value.items():
        if key in SENSITIVE_META_KEYS:
            continue
        if isinstance(item, (str, int, float, bool)) or item is None:
            text = str(item) if item is not None else ""
            out[str(key)] = text[:80]
        elif isinstance(item, (list, tuple)):
            out[str(key)] = len(item)
        elif isinstance(item, dict):
            out[str(key)] = len(item)
    return out


def _feedback_prompt_line(event: FeedbackEvent, project_tokens: list[str]) -> str:
    instruction = _mask_text(event.instruction, project_tokens, 400) or "（无文字意见）"
    before = _safe_meta(event.before_json)
    after = _safe_meta(event.after_json)
    return (
        f"- id={event.id} | object={event.object_type} | action={event.action} | "
        f"instruction={instruction} | before={json.dumps(before, ensure_ascii=False)} | "
        f"after={json.dumps(after, ensure_ascii=False)}"
    )


# ---------------------------------------------------------------------------
# 候选安全校验
# ---------------------------------------------------------------------------


def _clean_text(value, limit: int) -> str:
    text = re.sub(r"^\s*[0-9０-９]+[.、)）]\s*", "", str(value or ""))
    return re.sub(r"\s+", " ", text).strip()[:limit]


def _event_corpus(events: list[FeedbackEvent]) -> list[str]:
    corpus: list[str] = []
    for event in events:
        if event.instruction:
            corpus.append(_clean_text(event.instruction, 4000))
        for payload in (event.before_json or {}, event.after_json or {}):
            if isinstance(payload, dict):
                for key, value in payload.items():
                    if key in SENSITIVE_META_KEYS and isinstance(value, str):
                        corpus.append(_clean_text(value, 4000))
    return [text for text in corpus if len(text) >= 10]


def _verbatim_overlap(candidate: str, sources: list[str], window: int = 12) -> str | None:
    text = _clean_text(candidate, 8000)
    for source in sources:
        if source and source in text:
            return source[:40]
        if len(text) >= window and len(source) >= window:
            for index in range(0, len(source) - window + 1):
                chunk = source[index : index + window]
                if chunk in text:
                    return chunk
    return None


def candidate_safety_reason(
    title: str,
    content: str,
    rationale: str,
    project_tokens: list[str],
    event_sources: list[str],
) -> str | None:
    """返回不安全原因；None 表示通过。"""
    combined = " ".join([title, content, rationale])
    if "#" in combined or "【项目】" in combined:
        return "contains_masked_placeholder"
    for token in project_tokens:
        if token and token in combined:
            return f"contains_project_token:{token[:20]}"
    if re.search(r"[0-9]", combined):
        return "contains_digits"
    overlap = _verbatim_overlap(combined, event_sources)
    if overlap:
        return f"contains_feedback_verbatim:{overlap[:20]}"
    return None


def _default_target(candidate_type: str) -> str:
    if candidate_type == "rule":
        return "rules/learned_rules.yaml"
    if candidate_type == "terminology":
        return "learned/terminology_notes.md"
    return "learned/prompt_notes.md"


# ---------------------------------------------------------------------------
# 候选生成
# ---------------------------------------------------------------------------


def _candidate_prompt(events: list[FeedbackEvent], project_tokens: list[str]) -> tuple[str, str]:
    system = (
        "你是水利勘察设计技术标专业能力包的维护助手。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释。\n"
        "任务：把下列用户反馈摘要归纳为 1~5 条可复用的专业包变更候选。\n"
        "硬约束：\n"
        "1. 只能归纳通用写作规则、提示词要求、术语约定或抽象示例；\n"
        "2. 禁止出现任何阿拉伯数字（含规范编号、日期、金额、工期、比例、序号）；\n"
        "3. 禁止出现项目名、地名、客户名、人名、公司名；\n"
        "4. 禁止复制反馈原文长句，必须抽象改写；\n"
        "5. 每条候选必须引用至少 1 个输入中的 feedback id，禁止编造 ID；\n"
        "6. type 只能是 rule/prompt/terminology/example；content 用一句到三句中文规则；\n"
        "7. 不得建议自动生效；候选只是草案。\n"
        '输出结构：{"candidates":[{"type":"rule","title":"...","content":"...",'
        '"rationale":"...","source_feedback_ids":["<feedback id>"]}]}'
    )
    lines = [
        "【反馈摘要（已脱敏；id 原样引用）】",
        *[_feedback_prompt_line(event, project_tokens) for event in events],
        "",
        "请只输出 JSON。",
    ]
    return system, "\n".join(lines)


def _candidates_validator(data: dict) -> None:
    candidates = data.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("candidates 必须是非空数组")
    for idx, item in enumerate(candidates):
        if not isinstance(item, dict):
            raise ValueError(f"第 {idx + 1} 条候选不是对象")
        if not str(item.get("title") or "").strip():
            raise ValueError(f"第 {idx + 1} 条候选缺少 title")
        if not str(item.get("content") or "").strip():
            raise ValueError(f"第 {idx + 1} 条候选缺少 content")
        if not isinstance(item.get("source_feedback_ids"), list):
            raise ValueError(f"第 {idx + 1} 条候选缺少 source_feedback_ids")


def generate_candidates(
    db: Session,
    user: User,
    skill_name: str,
    *,
    project_id: UUID | None = None,
    limit: int = DEFAULT_LIMIT,
) -> dict:
    skill = skill_service.load_skill(skill_name)
    if project_id is not None:
        project = get_project_or_404(db, user.tenant_id, project_id)
        require_project_access(db, user, project.id, min_role="owner")
    require_skill_admin(db, user, project_id)

    events = _pending_feedback(db, user, skill_name, project_id, limit)
    if not events:
        raise err(
            "NO_FEEDBACK",
            "没有未处理的反馈事件，无法归纳候选；请先在要求/事实/目录/章节操作中留下意见",
            422,
        )

    project_tokens = _project_tokens(db, user, project_id)
    event_sources = _event_corpus(events)
    valid_ids = {str(event.id) for event in events}
    system, base_prompt = _candidate_prompt(events, project_tokens)
    client = AnthropicCompatClient()

    accepted: list[dict] = []
    dropped: list[dict] = []
    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    prompt = base_prompt
    for attempt in range(2):
        data, usage = cg._call_json(
            client,
            system,
            prompt,
            _candidates_validator,
            max_tokens=4096,
            purpose="skill-candidates",
        )
        usage_total["model"] = usage.get("model") or usage_total["model"]
        usage_total["input_tokens"] += int(usage.get("input_tokens") or 0)
        usage_total["output_tokens"] += int(usage.get("output_tokens") or 0)
        usage_total["retries"] += int(usage.get("retries") or 0)
        accepted = []
        dropped = []
        for raw in data.get("candidates") or []:
            if not isinstance(raw, dict):
                continue
            title = _clean_text(raw.get("title"), 300)
            content = _clean_text(raw.get("content"), 1200)
            rationale = _clean_text(raw.get("rationale"), 800)
            candidate_type = str(raw.get("type") or "rule").strip().lower()
            if candidate_type not in CANDIDATE_TYPES:
                candidate_type = "rule"
            raw_ids = [str(x) for x in (raw.get("source_feedback_ids") or []) if str(x)]
            cited = list(dict.fromkeys(x for x in raw_ids if x in valid_ids))
            if not cited:
                dropped.append({"title": title[:80], "reason": "unreferenced_feedback"})
                continue
            reason = candidate_safety_reason(
                title, content, rationale, project_tokens, event_sources
            )
            if reason:
                dropped.append({"title": title[:80], "reason": reason})
                continue
            accepted.append(
                {
                    "type": candidate_type,
                    "title": title,
                    "content": content,
                    "rationale": rationale,
                    "source_feedback_ids": cited,
                    "target": _default_target(candidate_type),
                }
            )
            if len(accepted) >= MAX_CANDIDATES:
                break
        if accepted:
            break
        if attempt == 0:
            prompt = (
                base_prompt
                + "\n\n【上一次候选全部不合格，必须重写】\n"
                + "不合格原因：" + "；".join(item["reason"] for item in dropped[:5])
                + "\n请严格去掉项目名、地名、数字和反馈原文，只写通用规则。"
            )
    if not accepted:
        raise err(
            "NO_VALID_CANDIDATES",
            "模型给出的建议均无法追溯到反馈或未通过脱敏校验，已全部丢弃",
            422,
            {"dropped": dropped[:10]},
        )

    rows: list[SkillCandidate] = []
    for item in accepted:
        row = SkillCandidate(
            tenant_id=user.tenant_id,
            skill_name=skill_name,
            base_version=skill["version"],
            type=item["type"],
            title=item["title"],
            diff_json={
                "target": item["target"],
                "content": item["content"],
                "source_feedback_ids": item["source_feedback_ids"],
            },
            rationale=item["rationale"],
            source_feedback_ids=item["source_feedback_ids"],
            status="draft",
            created_by=user.id,
        )
        db.add(row)
        rows.append(row)
    db.flush()
    audit.record(
        db,
        user,
        "skill.candidates.generate",
        "skill",
        None,
        {
            "skill_name": skill_name,
            "base_version": skill["version"],
            "feedback_count": len(events),
            "feedback_ids": [str(event.id) for event in events],
            "candidate_count": len(rows),
            "dropped_count": len(dropped),
            "dropped_reasons": dropped[:10],
            "project_id": str(project_id) if project_id else None,
            "model": usage_total["model"],
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
        },
    )
    db.commit()
    for row in rows:
        db.refresh(row)
    return {
        "skill_name": skill_name,
        "base_version": skill["version"],
        "feedback_count": len(events),
        "candidates": [serialize_candidate(row) for row in rows],
        "dropped": dropped,
        "warnings": (
            [f"有 {len(dropped)} 条模型建议因无法追溯反馈或未通过脱敏校验被丢弃。"]
            if dropped
            else []
        ),
        "usage": usage_total,
    }


# ---------------------------------------------------------------------------
# 审批与版本
# ---------------------------------------------------------------------------


def _append_markdown(path: Path, title: str, content: str, meta: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    block = f"\n## {title}\n\n{content}\n\n> {meta}\n"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(block)


def _apply_rule(path: Path, candidate: SkillCandidate, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"rules": []}
    if path.exists():
        loaded = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if isinstance(loaded, dict) and isinstance(loaded.get("rules"), list):
            data = loaded
    code = "SKILL_LEARNED_" + str(candidate.id).replace("-", "")[:8].upper()
    entries = [r for r in data["rules"] if isinstance(r, dict)]
    if not any(r.get("code") == code for r in entries):
        entries.append(
            {
                "code": code,
                "title": candidate.title,
                "message": content,
                "severity": "minor",
                "source_feedback_ids": list(candidate.source_feedback_ids or []),
                "candidate_id": str(candidate.id),
                "approved_at": datetime.utcnow().isoformat(),
            }
        )
    data["rules"] = entries
    path.write_text(
        yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100),
        encoding="utf-8",
    )


def _apply_candidate(skill: dict, candidate: SkillCandidate) -> None:
    diff = candidate.diff_json or {}
    content = str(diff.get("content") or "").strip()
    if not content:
        raise err("CANDIDATE_EMPTY", "候选内容为空，无法应用", 422)
    meta = (
        f"来源反馈：{', '.join(candidate.source_feedback_ids or [])}；"
        f"候选：{candidate.id}；审批时间：{datetime.utcnow().isoformat()}"
    )
    root: Path = skill["root"]
    if candidate.type == "rule":
        _apply_rule(root / "rules" / "learned_rules.yaml", candidate, content)
    elif candidate.type == "terminology":
        _append_markdown(
            root / "learned" / "terminology_notes.md",
            candidate.title,
            content,
            meta,
        )
    else:  # prompt / example
        _append_markdown(
            root / "learned" / "prompt_notes.md",
            candidate.title,
            content,
            meta,
        )


def approve_candidate(db: Session, user: User, candidate_id: UUID) -> dict:
    candidate = db.query(SkillCandidate).filter(SkillCandidate.id == candidate_id).first()
    if candidate is None:
        raise err("NOT_FOUND", "候选不存在", 404)
    _check_candidate_access(db, user, candidate)
    if candidate.status != "draft":
        raise err("CANDIDATE_NOT_DRAFT", "只有 draft 候选可以审批", 409)

    skill = skill_service.load_skill(candidate.skill_name)
    current_version = skill["version"]
    skill_service.ensure_initial_version(db, skill, user)
    skill_service.snapshot_current(skill, current_version)
    new_version = skill_service.bump_patch(current_version)

    _apply_candidate(skill, candidate)
    skill_service.set_manifest_version(skill, new_version)
    skill_service.snapshot_current(skill, new_version)
    new_skill = skill_service.load_skill(candidate.skill_name)

    for row in (
        db.query(SkillVersion)
        .filter(
            SkillVersion.skill_name == candidate.skill_name,
            SkillVersion.status == "active",
        )
        .all()
    ):
        row.status = "retired"
    db.add(
        SkillVersion(
            skill_name=candidate.skill_name,
            version=new_version,
            status="active",
            content_hash=new_skill["content_hash"],
            files_json=new_skill["files"],
            change_summary=f"采纳候选「{candidate.title}」",
            source_candidate_id=candidate.id,
            created_by=user.id,
        )
    )
    candidate.status = "approved"
    candidate.reviewer_id = user.id
    candidate.reviewed_at = datetime.utcnow()
    candidate.review_note = "审批通过"
    db.flush()
    audit.record(
        db,
        user,
        "skill.candidate.approve",
        "skill_candidate",
        candidate.id,
        {
            "skill_name": candidate.skill_name,
            "candidate_type": candidate.type,
            "title": candidate.title,
            "previous_version": current_version,
            "new_version": new_version,
            "source_feedback_ids": candidate.source_feedback_ids or [],
        },
    )
    db.commit()
    db.refresh(candidate)
    return {
        "candidate": serialize_candidate(candidate),
        "previous_version": current_version,
        "version": new_version,
        "skill": skill_service.serialize_skill(new_skill, db),
    }


def reject_candidate(
    db: Session, user: User, candidate_id: UUID, reason: str | None
) -> dict:
    candidate = db.query(SkillCandidate).filter(SkillCandidate.id == candidate_id).first()
    if candidate is None:
        raise err("NOT_FOUND", "候选不存在", 404)
    _check_candidate_access(db, user, candidate)
    text = (reason or "").strip()
    if not text:
        raise err("REASON_REQUIRED", "驳回候选必须填写理由", 422)
    if candidate.status != "draft":
        raise err("CANDIDATE_NOT_DRAFT", "只有 draft 候选可以驳回", 409)
    candidate.status = "rejected"
    candidate.reviewer_id = user.id
    candidate.reviewed_at = datetime.utcnow()
    candidate.review_note = text[:2000]
    audit.record(
        db,
        user,
        "skill.candidate.reject",
        "skill_candidate",
        candidate.id,
        {
            "skill_name": candidate.skill_name,
            "title": candidate.title,
            "reason": text[:1000],
        },
    )
    db.commit()
    db.refresh(candidate)
    return {"candidate": serialize_candidate(candidate)}


def activate_version(db: Session, user: User, skill_name: str, version: str) -> dict:
    """回滚到已存档版本：恢复文件、切换 active/retired，不删除候选与历史。"""
    require_skill_admin(db, user, None)
    skill = skill_service.load_skill(skill_name)
    current_version = skill["version"]
    if current_version == version:
        raise err("VERSION_ALREADY_ACTIVE", "该版本已是当前生效版本", 409)
    skill_service.ensure_initial_version(db, skill, user)
    skill_service.snapshot_current(skill, current_version)
    skill_service.restore_snapshot(skill, version)
    restored = skill_service.load_skill(skill_name)
    if restored["version"] != version:
        raise err("VERSION_RESTORE_FAILED", "版本存档中的 manifest 版本与目标不一致", 500)

    for row in (
        db.query(SkillVersion)
        .filter(
            SkillVersion.skill_name == skill_name,
            SkillVersion.status == "active",
        )
        .all()
    ):
        row.status = "retired"
    target = (
        db.query(SkillVersion)
        .filter(SkillVersion.skill_name == skill_name, SkillVersion.version == version)
        .first()
    )
    if target is None:
        target = SkillVersion(
            skill_name=skill_name,
            version=version,
            status="active",
            content_hash=restored["content_hash"],
            files_json=restored["files"],
            change_summary="从存档恢复",
            created_by=user.id,
        )
        db.add(target)
    else:
        target.status = "active"
        target.content_hash = restored["content_hash"]
        target.files_json = restored["files"]
    db.flush()
    audit.record(
        db,
        user,
        "skill.version.activate",
        "skill",
        None,
        {
            "skill_name": skill_name,
            "previous_version": current_version,
            "active_version": version,
        },
    )
    db.commit()
    return {
        "skill_name": skill_name,
        "previous_version": current_version,
        "version": version,
        "skill": skill_service.serialize_skill(restored, db),
    }

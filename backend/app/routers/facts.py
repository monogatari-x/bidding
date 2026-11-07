"""项目事实 API（D4）：候选列表（按状态/范围/标段筛选）、逐条确认/驳回（写 Confirmation 审计）。"""
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.llm import LLMError
from app.models import Confirmation, Document, DocumentVersion, FactRevision, SourceBlock, User
from app.services import feedback as feedback_service
from app.services import reextract
from app.services.access import claim_lot_for_project, require_project_access
from app.services.batch import batch_confirm as run_batch_confirm
from app.services.compact import compact_facts

router = APIRouter(tags=["facts"])


class FactReextractBody(BaseModel):
    instruction: str | None = None


class FactOut(BaseModel):
    id: UUID
    logical_id: UUID
    revision: int
    scope_type: str
    lot_id: UUID | None
    key: str
    object_label: str
    value_type: str
    value: str | None
    unit: str | None
    conditions: dict | None
    claim_type: str
    status: str
    source_ids: list[str] | None
    source_pages: list[int] = []  # 由块 ID 解析出的页码（P03 原文跳转用）
    source_version_ids: list[str] = []  # 块所属文档版本（原文定位按版本过滤）
    confirmation_id: UUID | None
    needs_recheck: bool = False  # D6：来源页文本被更正过，需复核
    created_at: datetime | None = None
    quote: str | None = None  # D9：事实原文依据（旧数据为空）

    model_config = {"from_attributes": True}


class FactConfirmBody(BaseModel):
    decision: str  # confirm / reject
    reason: str | None = None


class FactBatchConfirmBody(BaseModel):
    ids: list[UUID] = []


def _page_maps(db: Session, project_id: UUID) -> tuple[dict[str, int], dict[str, str]]:
    """项目内 块 ID → 页码 / 文档版本 ID（一次查出，供列表回链）。"""
    blocks = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(Document.project_id == project_id)
        .all()
    )
    return (
        {str(b.id): b.page_no for b in blocks},
        {str(b.id): str(b.document_version_id) for b in blocks},
    )


def serialize_one_fact(db: Session, project_id: UUID, row: FactRevision) -> FactOut:
    page_of, version_of = _page_maps(db, project_id)
    item = FactOut.model_validate(row)
    item.source_pages = sorted({page_of[s] for s in (row.source_ids or []) if s in page_of})
    item.source_version_ids = sorted(
        {version_of[s] for s in (row.source_ids or []) if s in version_of}
    )
    return item


def _load_facts(
    db: Session,
    project_id: UUID,
    status: str | None = None,
    scope_type: str | None = None,
    lot_id: UUID | None = None,
    key: str | None = None,
) -> list[FactOut]:
    q = db.query(FactRevision).filter(FactRevision.project_id == project_id)
    if status:
        q = q.filter(FactRevision.status == status)
    else:
        # 默认排除被驳回/被替代历史：现行候选、已确认、冲突、缺口都要给人工看
        q = q.filter(
            FactRevision.status.in_(("candidate", "confirmed", "conflict", "gap"))
        )
    if scope_type:
        q = q.filter(FactRevision.scope_type == scope_type)
    if lot_id is not None:
        # AC-04：公共事实对所有标段可见；标段专有事实只对所属标段可见
        q = q.filter(
            or_(FactRevision.scope_type == "project_common", FactRevision.lot_id == lot_id)
        )
    if key:
        q = q.filter(FactRevision.key == key)

    rows = q.order_by(FactRevision.created_at).all()
    # 同 logical_id 只返回最新修订
    latest: dict[UUID, FactRevision] = {}
    for r in rows:
        cur = latest.get(r.logical_id)
        if cur is None or r.revision > cur.revision:
            latest[r.logical_id] = r

    page_of, version_of = _page_maps(db, project_id)
    out = []
    for r in latest.values():
        item = FactOut.model_validate(r)
        item.source_pages = sorted({page_of[s] for s in (r.source_ids or []) if s in page_of})
        item.source_version_ids = sorted(
            {version_of[s] for s in (r.source_ids or []) if s in version_of}
        )
        out.append(item)
    return out


@router.get("/projects/{project_id}/facts", response_model=None)
def list_facts(
    project_id: UUID,
    status: str | None = Query(default=None),
    scope_type: str | None = Query(default=None),
    lot_id: UUID | None = Query(default=None),
    key: str | None = Query(default=None),
    view: str = Query(default="full", pattern="^(full|compact)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """view=full（默认）原列表；view=compact 按 key 分组（同 key 一条主条，值不同标冲突）。"""
    require_project_access(db, user, project_id, min_role="reviewer")
    if lot_id is not None:
        claim_lot_for_project(db, user.tenant_id, project_id, lot_id)
    items = _load_facts(db, project_id, status, scope_type, lot_id, key)
    if view == "compact":
        return compact_facts([item.model_dump(mode="json") for item in items])
    return items


@router.post("/facts/batch-confirm", response_model=dict)
def batch_confirm_facts(
    body: FactBatchConfirmBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """批量确认事实（只处理 candidate；已有确认/驳回的跳过；写一条审计）。"""
    return run_batch_confirm(
        db, user, body.ids, FactRevision, "fact", "fact.batch_confirm"
    )


@router.post("/facts/{revision_id}/reextract", response_model=None)
def reextract_fact(
    revision_id: UUID,
    body: FactReextractBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按修改意见重新识别单条事实：新 revision +1、旧版 superseded、写审计，不自动确认。"""
    fact = db.query(FactRevision).filter(FactRevision.id == revision_id).first()
    if fact is None:
        raise err("NOT_FOUND", "事实不存在", 404)
    require_project_access(db, user, fact.project_id, min_role="writer")
    try:
        new_rev, old_rev, usage = reextract.reextract_fact(db, user, fact, body.instruction)
    except LLMError as exc:
        raise err(
            exc.code,
            str(exc),
            502,
            {"llm_status": exc.status} if exc.status is not None else {},
        )
    item = serialize_one_fact(db, fact.project_id, new_rev)
    return {
        "revision": item.model_dump(mode="json"),
        "previous_revision": old_rev.revision,
        "previous_value": old_rev.value,
        "previous_unit": old_rev.unit,
        "previous_key": old_rev.key,
        "previous_quote": old_rev.quote,
        "usage": usage,
        "warnings": usage.get("warnings") or [],
    }


@router.post("/facts/{revision_id}/confirm", response_model=FactOut)
def confirm_fact(
    revision_id: UUID,
    body: FactConfirmBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    fact = db.query(FactRevision).filter(FactRevision.id == revision_id).first()
    if fact is None:
        raise err("NOT_FOUND", "事实不存在", 404)
    require_project_access(db, user, fact.project_id, min_role="owner")
    if body.decision not in ("confirm", "reject"):
        raise err("INVALID_DECISION", "decision 必须是 confirm 或 reject", 422)
    if body.decision == "reject" and not body.reason:
        raise err("REASON_REQUIRED", "驳回必须填写理由", 422)
    old_status = fact.status
    conf = Confirmation(
        tenant_id=user.tenant_id,
        object_revision_id=fact.id,
        decision=body.decision,
        reason=body.reason,
        actor_id=user.id,
        evidence_ids=fact.source_ids,
    )
    db.add(conf)
    db.flush()
    fact.status = "confirmed" if body.decision == "confirm" else "rejected"
    fact.confirmation_id = conf.id
    fact.needs_recheck = False
    feedback_service.record_event(
        db,
        user,
        project_id=fact.project_id,
        object_type="fact",
        object_id=fact.id,
        action="confirm" if body.decision == "confirm" else "reject",
        instruction=body.reason,
        before={
            "status": old_status,
            "key": fact.key,
            "value_type": fact.value_type,
            "claim_type": fact.claim_type,
            "scope_type": fact.scope_type,
        },
        after={"status": fact.status, "revision": fact.revision},
    )
    db.commit()
    db.refresh(fact)

    item = FactOut.model_validate(fact)
    page_of, version_of = _page_maps(db, fact.project_id)
    item.source_pages = sorted({page_of[s] for s in (fact.source_ids or []) if s in page_of})
    item.source_version_ids = sorted(
        {version_of[s] for s in (fact.source_ids or []) if s in version_of}
    )
    return item

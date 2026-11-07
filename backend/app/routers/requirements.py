"""要求条目 API（D3）：候选列表、按类/状态筛选、逐条确认/驳回（写 Confirmation 审计）。"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.llm import LLMError
from app.models import Confirmation, Document, DocumentVersion, Project, RequirementRevision, SourceBlock, User
from app.services import feedback as feedback_service
from app.services import reextract
from app.services.access import claim_lot_for_project, require_project_access
from app.services.batch import batch_confirm as run_batch_confirm
from app.services.compact import compact_requirements
from app.services.sections import build_sections_view, load_block_sections

router = APIRouter(tags=["requirements"])


class ReextractBody(BaseModel):
    instruction: str | None = None


class RequirementOut(BaseModel):
    id: UUID
    logical_id: UUID
    revision: int
    category: str
    quote: str
    interpretation: str | None
    mandatory: bool
    is_disqualifying: bool
    score: str | None
    status: str
    source_ids: list[str] | None
    source_pages: list[int] = []  # 由块 ID 解析出的页码（P03 左侧原文跳转用）
    source_version_ids: list[str] = []  # 块所属文档版本（原文定位按版本过滤，防同项目多文件同页号混淆）
    needs_recheck: bool = False  # D6：来源页文本被更正过，需复核

    model_config = {"from_attributes": True}


class ConfirmBody(BaseModel):
    decision: str  # confirm / reject
    reason: str | None = None


class BatchConfirmBody(BaseModel):
    ids: list[UUID] = []


def _page_maps(db: Session, project_id: UUID) -> tuple[dict[str, int], dict[str, str]]:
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


def serialize_one(db: Session, project_id: UUID, row: RequirementRevision) -> RequirementOut:
    page_of, version_of = _page_maps(db, project_id)
    item = RequirementOut.model_validate(row)
    item.source_pages = sorted({page_of[s] for s in (row.source_ids or []) if s in page_of})
    item.source_version_ids = sorted(
        {version_of[s] for s in (row.source_ids or []) if s in version_of}
    )
    return item


def _load_requirements(
    db: Session,
    project_id: UUID,
    status: str | None = None,
    category: str | None = None,
    lot_id: UUID | None = None,
) -> list[RequirementOut]:
    """现行候选+已确认（或指定状态），同 logical_id 只保留最新修订，回填来源页码。"""
    q = db.query(RequirementRevision).filter(RequirementRevision.project_id == project_id)
    if status:
        q = q.filter(RequirementRevision.status == status)
    else:
        # 默认排除被合并/驳回历史：只看现行候选与已确认
        q = q.filter(RequirementRevision.status.in_(("candidate", "confirmed")))
    if category:
        q = q.filter(RequirementRevision.category == category)
    if lot_id is not None:
        # AC-04：公共要求对所有标段可见；标段专有要求只对所属标段可见
        q = q.filter(
            or_(
                RequirementRevision.scope_type == "project_common",
                RequirementRevision.lot_id == lot_id,
            )
        )
    rows = q.order_by(RequirementRevision.created_at).all()
    # 同 logical_id 只返回最新修订
    latest: dict[UUID, RequirementRevision] = {}
    for r in rows:
        cur = latest.get(r.logical_id)
        if cur is None or r.revision > cur.revision:
            latest[r.logical_id] = r
    # 块 ID → 页码（当前项目全部页块一次查出）
    from app.models import Document, DocumentVersion, SourceBlock

    blocks = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(Document.project_id == project_id)
        .all()
    )
    page_of = {str(b.id): b.page_no for b in blocks}
    version_of = {str(b.id): str(b.document_version_id) for b in blocks}
    out = []
    for r in latest.values():
        item = RequirementOut.model_validate(r)
        item.source_pages = sorted({page_of[s] for s in (r.source_ids or []) if s in page_of})
        item.source_version_ids = sorted({version_of[s] for s in (r.source_ids or []) if s in version_of})
        out.append(item)
    return out


@router.get("/projects/{project_id}/requirements", response_model=None)
def list_requirements(
    project_id: UUID,
    status: str | None = Query(default=None),
    category: str | None = Query(default=None),
    lot_id: UUID | None = Query(default=None),
    view: str = Query(default="full", pattern="^(full|compact|sections)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """view=full（默认）原列表；view=compact 可解释合并；view=sections 按招标文件章节分组。

    所有视图都只做展示层分组：不改变条目状态、不自动确认；全部条目原样返回，
    sections 的 items 总数恒等于 summary.raw。
    """
    require_project_access(db, user, project_id, min_role="reviewer")
    if lot_id is not None:
        claim_lot_for_project(db, user.tenant_id, project_id, lot_id)
    items = _load_requirements(db, project_id, status, category, lot_id)
    dumped = [item.model_dump(mode="json") for item in items]
    if view == "compact":
        return compact_requirements(dumped)
    if view == "sections":
        block_section, _ = load_block_sections(db, project_id)
        return build_sections_view(dumped, block_section)
    return items


@router.post("/requirements/batch-confirm", response_model=dict)
def batch_confirm_requirements(
    body: BatchConfirmBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """批量确认要求（只处理 candidate；已有确认/驳回的跳过；写一条审计）。"""
    return run_batch_confirm(
        db, user, body.ids, RequirementRevision, "requirement", "requirement.batch_confirm"
    )


@router.post("/requirements/{revision_id}/reextract", response_model=None)
def reextract_requirement(
    revision_id: UUID,
    body: ReextractBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按修改意见重新识别单条要求：新 revision +1、旧版 superseded、写审计，不自动确认。"""
    req = db.query(RequirementRevision).filter(RequirementRevision.id == revision_id).first()
    if req is None:
        raise err("NOT_FOUND", "要求不存在", 404)
    require_project_access(db, user, req.project_id, min_role="writer")
    try:
        new_rev, old_rev, usage = reextract.reextract_requirement(
            db, user, req, body.instruction
        )
    except LLMError as exc:
        raise err(
            exc.code,
            str(exc),
            502,
            {"llm_status": exc.status} if exc.status is not None else {},
        )
    item = serialize_one(db, req.project_id, new_rev)
    return {
        "revision": item.model_dump(mode="json"),
        "previous_revision": old_rev.revision,
        "previous_quote": old_rev.quote,
        "previous_category": old_rev.category,
        "usage": usage,
    }


@router.post("/requirements/{revision_id}/confirm", response_model=RequirementOut)
def confirm_requirement(
    revision_id: UUID,
    body: ConfirmBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    req = db.query(RequirementRevision).filter(RequirementRevision.id == revision_id).first()
    if req is None:
        raise err("NOT_FOUND", "要求不存在", 404)
    require_project_access(db, user, req.project_id, min_role="owner")
    if body.decision not in ("confirm", "reject"):
        raise err("INVALID_DECISION", "decision 必须是 confirm 或 reject", 422)
    # 驳回需说明理由（防止误点）；确认时若为覆盖/冲突类要求也要求理由
    if body.decision == "reject" and not body.reason:
        raise err("REASON_REQUIRED", "驳回必须填写理由", 422)
    old_status = req.status
    conf = Confirmation(
        tenant_id=user.tenant_id,
        object_revision_id=req.id,
        decision=body.decision,
        reason=body.reason,
        actor_id=user.id,
        evidence_ids=req.source_ids,
    )
    db.add(conf)
    db.flush()
    req.status = "confirmed" if body.decision == "confirm" else "rejected"
    req.confirmation_id = conf.id
    # 人工重新核对并表态后，“原文已修改，需复核”提示随之解除
    req.needs_recheck = False
    feedback_service.record_event(
        db,
        user,
        project_id=req.project_id,
        object_type="requirement",
        object_id=req.id,
        action="confirm" if body.decision == "confirm" else "reject",
        instruction=body.reason,
        before={
            "status": old_status,
            "category": req.category,
            "mandatory": req.mandatory,
            "is_disqualifying": req.is_disqualifying,
            "score": req.score,
        },
        after={"status": req.status, "revision": req.revision},
    )
    db.commit()
    db.refresh(req)
    return req

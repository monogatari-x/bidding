"""原文页块 API：P03 左侧原文面板 + P02 分页查看/页文本更正（D6）。"""
import hashlib
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.models import (
    Document,
    DocumentVersion,
    FactRevision,
    RequirementRevision,
    SourceBlock,
    SourceBlockCorrection,
    User,
)
from app.services.access import require_project_access
from app.services import audit
from app.services import rerecognize

router = APIRouter(tags=["blocks"])


class RerecognizeBody(BaseModel):
    instruction: str | None = None


class BlockOut(BaseModel):
    id: UUID
    page_no: int
    text: str
    extraction_quality: str

    model_config = {"from_attributes": True}


class PageOut(BaseModel):
    block_id: UUID
    page_no: int
    printed_page: str | None = None
    block_type: str
    text: str
    extraction_quality: str
    corrected: bool = False
    original_text: str | None = None  # 首次更正前的原文，用于“恢复原文”
    corrections_count: int = 0
    sibling_block_ids: list[UUID] = []  # 同页其他块（page/ocr_page 并存时）


class UpdateBlockBody(BaseModel):
    text: str | None = None
    reason: str | None = None
    # true = 恢复原文（服务端取最早一次更正前的文本与质量，忽略 text）
    restore: bool = False


class CorrectionOut(BaseModel):
    id: UUID
    old_text: str
    new_text: str
    old_quality: str | None
    reason: str | None
    actor_id: UUID
    actor_name: str | None = None
    created_at: datetime | None = None

    model_config = {"from_attributes": True}


def _document_of_version(db: Session, tenant_id: UUID, version_id: UUID) -> tuple[DocumentVersion, Document]:
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.id == version_id, DocumentVersion.tenant_id == tenant_id)
        .first()
    )
    if version is None:
        raise err("NOT_FOUND", "版本不存在", 404)
    doc = db.query(Document).filter(Document.id == version.document_id).first()
    if doc is None:
        raise err("NOT_FOUND", "文档不存在", 404)
    return version, doc


def _block_and_document(db: Session, user: User, block_id: UUID) -> tuple[SourceBlock, Document]:
    block = (
        db.query(SourceBlock)
        .filter(SourceBlock.id == block_id, SourceBlock.tenant_id == user.tenant_id)
        .first()
    )
    if block is None:
        raise err("NOT_FOUND", "原文块不存在", 404)
    version = db.query(DocumentVersion).filter(DocumentVersion.id == block.document_version_id).first()
    if version is None:
        raise err("NOT_FOUND", "原文块所属版本不存在", 404)
    doc = db.query(Document).filter(Document.id == version.document_id).first()
    if doc is None:
        raise err("NOT_FOUND", "原文块所属文档不存在", 404)
    return block, doc


@router.get("/projects/{project_id}/source-blocks", response_model=list[BlockOut])
def list_page_blocks(
    project_id: UUID,
    page: int | None = Query(default=None),
    version_id: UUID | None = Query(default=None),
    block_type: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """页级块。version_id 过滤避免同项目多文件同页号混淆；block_type 区分 page/ocr_page。"""
    require_project_access(db, user, project_id, min_role="reviewer")
    q = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(Document.project_id == project_id)
    )
    if version_id is not None:
        q = q.filter(SourceBlock.document_version_id == version_id)
    if page is not None:
        q = q.filter(SourceBlock.page_no == page)
    if block_type is not None:
        q = q.filter(SourceBlock.block_type == block_type)
    return q.order_by(SourceBlock.page_no).all()


@router.get("/document-versions/{version_id}/pages", response_model=list[PageOut])
def list_version_pages(
    version_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """分页查看器数据：一页一行（同页文字层/OCR 并存时以 OCR 为准），带更正历史摘要。"""
    version, doc = _document_of_version(db, user.tenant_id, version_id)
    require_project_access(db, user, doc.project_id, min_role="reviewer")

    blocks = (
        db.query(SourceBlock)
        .filter(SourceBlock.document_version_id == version.id)
        .order_by(SourceBlock.page_no)
        .all()
    )
    corrections = (
        db.query(SourceBlockCorrection)
        .filter(SourceBlockCorrection.block_id.in_([b.id for b in blocks]))
        .order_by(SourceBlockCorrection.created_at, SourceBlockCorrection.id)
        .all()
        if blocks
        else []
    )
    first_correction: dict[str, SourceBlockCorrection] = {}
    correction_count: dict[str, int] = {}
    for c in corrections:
        key = str(c.block_id)
        first_correction.setdefault(key, c)
        correction_count[key] = correction_count.get(key, 0) + 1

    by_page: dict[int, list[SourceBlock]] = {}
    for b in blocks:
        by_page.setdefault(b.page_no, []).append(b)

    pages: list[PageOut] = []
    for page_no in sorted(by_page):
        same_page = by_page[page_no]
        # 同页优先显示 OCR 文本（D5 既有口径），否则文字层
        representative = next(
            (b for b in same_page if b.block_type == "ocr_page"), same_page[0]
        )
        key = str(representative.id)
        first = first_correction.get(key)
        pages.append(
            PageOut(
                block_id=representative.id,
                page_no=page_no,
                printed_page=representative.printed_page,
                block_type=representative.block_type,
                text=representative.text or "",
                extraction_quality=representative.extraction_quality,
                corrected=(
                    representative.extraction_quality == "corrected"
                    or correction_count.get(key, 0) > 0
                ),
                original_text=first.old_text if first else None,
                corrections_count=correction_count.get(key, 0),
                sibling_block_ids=[b.id for b in same_page if b.id != representative.id],
            )
        )
    return pages


def _referencing_revisions(db: Session, project_id: UUID, block_id: UUID) -> tuple[list, list]:
    """项目内 source_ids 引用了该块的候选/已确认要求与事实。"""
    target = str(block_id)
    reqs = (
        db.query(RequirementRevision)
        .filter(
            RequirementRevision.project_id == project_id,
            RequirementRevision.status.in_(("candidate", "confirmed")),
            RequirementRevision.source_ids.isnot(None),
        )
        .all()
    )
    facts = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed")),
            FactRevision.source_ids.isnot(None),
        )
        .all()
    )
    hit_reqs = [r for r in reqs if target in {str(s) for s in (r.source_ids or [])}]
    hit_facts = [f for f in facts if target in {str(s) for s in (f.source_ids or [])}]
    return hit_reqs, hit_facts


@router.put("/source-blocks/{block_id}", response_model=dict)
def update_block(
    block_id: UUID,
    body: UpdateBlockBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """保存页文本更正：不覆盖历史（写 correction），写审计，并把引用条目标记需复核。"""
    block, doc = _block_and_document(db, user, block_id)
    require_project_access(db, user, doc.project_id, min_role="writer")

    if body.restore:
        first = (
            db.query(SourceBlockCorrection)
            .filter(SourceBlockCorrection.block_id == block.id)
            .order_by(SourceBlockCorrection.created_at, SourceBlockCorrection.id)
            .first()
        )
        if first is None:
            raise err("NOTHING_TO_RESTORE", "该页没有更正历史，无需恢复", 409)
        new_text = first.old_text or ""
        new_quality = first.old_quality or ("ocr" if block.block_type == "ocr_page" else "textlayer")
        reason = body.reason or "恢复原文"
    else:
        if body.text is None:
            raise err("TEXT_REQUIRED", "缺少 text（清空请显式传空字符串）", 422)
        new_text = body.text
        new_quality = "corrected"
        reason = body.reason

    changed = new_text != (block.text or "") or new_quality != block.extraction_quality
    req_hits, fact_hits = _referencing_revisions(db, doc.project_id, block.id)
    if not changed:
        return {
            "block": BlockOut.model_validate(block).model_dump(mode="json"),
            "changed": False,
            "requirements_marked": 0,
            "facts_marked": 0,
        }

    old_text = block.text or ""
    old_quality = block.extraction_quality
    correction = SourceBlockCorrection(
        tenant_id=user.tenant_id,
        block_id=block.id,
        old_text=old_text,
        new_text=new_text,
        old_quality=old_quality,
        actor_id=user.id,
        reason=reason,
        created_by=user.id,
    )
    db.add(correction)
    block.text = new_text
    block.content_sha256 = hashlib.sha256(new_text.encode("utf-8")).hexdigest()
    block.extraction_quality = new_quality

    # 引用该块的候选/已确认要求与事实全部标记需复核；不改状态、不删除
    for row in req_hits + fact_hits:
        row.needs_recheck = True

    audit.record(
        db,
        user,
        "source_block.correct",
        "source_block",
        block.id,
        {
            "document_id": str(doc.id),
            "document_version_id": str(block.document_version_id),
            "page_no": block.page_no,
            "block_type": block.block_type,
            "old_quality": old_quality,
            "new_quality": new_quality,
            "chars_before": len(old_text),
            "chars_after": len(new_text),
            "reason": reason,
            "restore": bool(body.restore),
            "requirements_marked": len(req_hits),
            "facts_marked": len(fact_hits),
        },
    )
    db.commit()
    db.refresh(block)
    return {
        "block": BlockOut.model_validate(block).model_dump(mode="json"),
        "changed": True,
        "requirements_marked": len(req_hits),
        "facts_marked": len(fact_hits),
    }


@router.post("/source-blocks/{block_id}/rerecognize", response_model=None)
def rerecognize_page(
    block_id: UUID,
    body: RerecognizeBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """按修改意见重新识别当前页（OCR 页重跑 OCR；PDF 文字层重跑 pypdf）。

    结果写 SourceBlockCorrection + 审计，不删除旧文本；引用该页的要求/事实标 needs_recheck。
    """
    block, doc = _block_and_document(db, user, block_id)
    require_project_access(db, user, doc.project_id, min_role="writer")
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.id == block.document_version_id)
        .first()
    )
    if version is None:
        raise err("NOT_FOUND", "原文块所属版本不存在", 404)
    return rerecognize.rerecognize_block(
        db, user, block, doc, version, body.instruction
    )


@router.get("/source-blocks/{block_id}/corrections", response_model=list[CorrectionOut])
def list_corrections(
    block_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """页文本更正历史（时间正序，谁改的、改前改后、原因）。"""
    block, doc = _block_and_document(db, user, block_id)
    require_project_access(db, user, doc.project_id, min_role="reviewer")
    rows = (
        db.query(SourceBlockCorrection)
        .filter(SourceBlockCorrection.block_id == block.id)
        .order_by(SourceBlockCorrection.created_at, SourceBlockCorrection.id)
        .all()
    )
    users = {str(u.id): u.display_name for u in db.query(User).filter(User.tenant_id == user.tenant_id).all()}
    out = []
    for row in rows:
        item = CorrectionOut.model_validate(row)
        item.actor_name = users.get(str(row.actor_id))
        out.append(item)
    return out

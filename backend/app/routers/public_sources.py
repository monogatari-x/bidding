"""D19：公开资料（PublicSource）查询与人工确认 API。

口径（与任务书一致，勿放宽）：
- 网上取得的资料一律 `candidate`，**接口不提供自动确认**；
- confirm / reject 需要项目 owner（或 admin）；confirm 语义是"人工已核对页面"，
  接口不代替人核对，只在返回里提示需人工负责；
- URL + 项目幂等：同一页面重复取证只刷新摘录，不新建行、不改状态。
"""
from datetime import datetime, timezone
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.models import Chapter, Project, PublicSource, User
from app.services import audit
from app.services import chapter_research
from app.services.access import get_project_or_404, require_project_access

router = APIRouter(tags=["public-sources"])

STATUSES = ("candidate", "confirmed", "rejected")


class PublicSourceDecisionBody(BaseModel):
    reason: str | None = None


def serialize_source(row: PublicSource) -> dict:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "chapter_id": str(row.chapter_id) if row.chapter_id else None,
        "url": row.url,
        "domain": row.domain,
        "org": row.org,
        "title": row.title,
        "published_date": row.published_date,
        "stat_year": row.stat_year,
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
        "excerpt": row.excerpt,
        "content_sha256": row.content_sha256,
        "status": row.status,
        "confirmed_by": str(row.confirmed_by) if row.confirmed_by else None,
        "confirmed_at": row.confirmed_at.isoformat() if row.confirmed_at else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def _get_source(db: Session, user: User, source_id: UUID) -> tuple[PublicSource, Project]:
    row = (
        db.query(PublicSource)
        .filter(PublicSource.id == source_id, PublicSource.tenant_id == user.tenant_id)
        .first()
    )
    if row is None:
        raise err("NOT_FOUND", "公开资料来源不存在", 404)
    project = get_project_or_404(db, user.tenant_id, row.project_id)
    return row, project


@router.get("/projects/{project_id}/public-sources", response_model=None)
def list_public_sources(
    project_id: UUID,
    status: str | None = Query(default=None),
    chapter_id: UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    q = db.query(PublicSource).filter(
        PublicSource.project_id == project.id, PublicSource.tenant_id == user.tenant_id
    )
    if status:
        value = status.strip().lower()
        if value in ("all", "*"):
            value = None
        elif value not in STATUSES:
            raise err("STATUS_INVALID", "status 只能是 candidate/confirmed/rejected", 422)
        if value:
            q = q.filter(PublicSource.status == value)
    if chapter_id is not None:
        q = q.filter(PublicSource.chapter_id == chapter_id)
    rows = q.order_by(PublicSource.created_at.desc()).all()
    counts = {key: 0 for key in STATUSES}
    for row in (
        db.query(PublicSource)
        .filter(PublicSource.project_id == project.id, PublicSource.tenant_id == user.tenant_id)
        .all()
    ):
        counts[row.status] = counts.get(row.status, 0) + 1
    return {
        "items": [serialize_source(row) for row in rows],
        "total": len(rows),
        "counts": counts,
        "note": "网上取得的资料一律为 candidate；引用前需人工打开原页面核对并 confirm。",
    }


@router.post("/public-sources/{source_id}/confirm", response_model=None)
def confirm_public_source(
    source_id: UUID,
    body: PublicSourceDecisionBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row, project = _get_source(db, user, source_id)
    require_project_access(db, user, project.id, min_role="owner")
    if row.status == "rejected":
        raise err("SOURCE_REJECTED", "该来源已被驳回，不能直接确认；请重新取证", 409)
    if not (row.url or "").startswith(("http://", "https://")):
        raise err("SOURCE_URL_INVALID", "来源缺少可回查 URL，不能确认", 422)
    if row.status != "confirmed":
        row.status = "confirmed"
        row.confirmed_by = user.id
        row.confirmed_at = datetime.now(timezone.utc)
        audit.record(
            db,
            user,
            "public_source.confirm",
            "public_source",
            row.id,
            {"url": row.url, "title": row.title, "reason": (body.reason if body else None) or ""},
        )
    db.commit()
    db.refresh(row)
    return {
        **serialize_source(row),
        "confirmed_by_manual": True,
        "note": "确认表示已人工打开原页面核对内容与统计年份；引用仍只用于区域背景。",
    }


@router.post("/public-sources/{source_id}/reject", response_model=None)
def reject_public_source(
    source_id: UUID,
    body: PublicSourceDecisionBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row, project = _get_source(db, user, source_id)
    require_project_access(db, user, project.id, min_role="owner")
    if row.status != "rejected":
        from app.services.public_source_evidence import invalidate_revisions
        invalidate_revisions(db, row)
        row.status = "rejected"
        row.confirmed_by = user.id
        row.confirmed_at = datetime.now(timezone.utc)
        audit.record(
            db,
            user,
            "public_source.reject",
            "public_source",
            row.id,
            {"url": row.url, "reason": (body.reason if body else None) or ""},
        )
    db.commit()
    db.refresh(row)
    return serialize_source(row)


@router.get("/chapter-revisions/{revision_id}/public-sources", response_model=None)
def revision_public_sources(
    revision_id: UUID,
    cited_only: bool = Query(default=False, description="只返回正文实际引用的来源"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """P05 右侧"公开资料"折叠区：本次版本实际引用的公开来源（含确认状态）。"""
    from app.models import ChapterRevision

    revision = db.query(ChapterRevision).filter(ChapterRevision.id == revision_id).first()
    if revision is None:
        raise err("NOT_FOUND", "章节版本不存在", 404)
    chapter = db.query(Chapter).filter(Chapter.id == revision.chapter_id).first()
    if chapter is None:
        raise err("NOT_FOUND", "章节不存在", 404)
    project = get_project_or_404(db, user.tenant_id, chapter.project_id)
    require_project_access(db, user, project.id, min_role="reviewer")

    content = revision.content_json or {}
    items = [
        item
        for item in (content.get("public_sources") or [])
        if not cited_only or item.get("cited")
    ]
    # 以数据库当前状态覆盖快照状态（人工确认后页面应立刻反映）
    ids = []
    for item in items:
        try:
            ids.append(UUID(str(item.get("id"))))
        except (ValueError, TypeError):
            continue
    current = {
        str(row.id): serialize_source(row)
        for row in db.query(PublicSource).filter(PublicSource.id.in_(ids),
            PublicSource.project_id == chapter.project_id, PublicSource.tenant_id == user.tenant_id).all()
    } if ids else {}
    merged = []
    for item in items:
        row = current.get(str(item.get("id")))
        same_content = bool(row and item.get('content_sha256') and
                            item.get('content_sha256') == row.get('content_sha256'))
        # 历史摘录、年份及 hash 是当时使用的内容，不能被当前页面静默覆盖。
        merged.append({**item, 'current_status': (row or {}).get('status'),
                       'status': (row or {}).get('status') if same_content or (row or {}).get('status') == 'rejected' else 'candidate',
                       'content_changed': not same_content, 'snapshot_status': item.get('status')})
    snapshot = revision.input_snapshot or {}
    research = snapshot.get("research") or {}
    return {
        "items": merged,
        "total": len(merged),
        "research": research,
        "note": "公开资料仅用于区域背景；candidate 状态需人工核对原页面后再确认。",
    }

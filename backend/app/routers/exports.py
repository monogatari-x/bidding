"""P06 Word 导出 API（D10）。

- POST /projects/{id}/exports：生成审阅草稿 DOCX（POC 只实现 review_draft）；
- GET  /projects/{id}/exports：导出历史；
- GET  /exports/{id}/download：鉴权后下载并写审计。

权限统一 owner/admin（含项目 owner）；非成员 403。导出只读项目数据。
"""
from uuid import UUID

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.services import audit
from app.services import docx_export
from app.services.access import get_project_or_404, require_project_access

router = APIRouter(tags=["exports"])

DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


class CreateExportBody(BaseModel):
    mode: str = "review_draft"
    # D17：可选快照（各章 revision 号 / 问题单 hash）；与当前不一致 → 422
    snapshot: dict | None = None
    # Optional chapter UUID -> exact revision UUID. Other chapters keep latest drafts.
    revision_selection: dict[UUID, UUID] | None = None


@router.post("/projects/{project_id}/exports", response_model=None, status_code=201)
def create_export(
    project_id: UUID,
    body: CreateExportBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    mode = (body.mode if body else "review_draft").strip()
    expected_snapshot = body.snapshot if body else None
    return docx_export.create_export(
        db, user, project, mode, expected_snapshot=expected_snapshot,
        revision_selection=body.revision_selection if body else None,
    )


@router.get("/projects/{project_id}/exports", response_model=None)
def list_exports(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    items = docx_export.list_exports(db, project.id)
    return {"items": items, "total": len(items)}


@router.get("/exports/{export_id}/download", response_model=None)
def download_export(
    export_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    job = docx_export.get_export_or_404(db, export_id)
    project = get_project_or_404(db, user.tenant_id, job.project_id)
    require_project_access(db, user, project.id, min_role="owner")
    path = docx_export.resolve_export_file(job)
    audit.record(
        db,
        user,
        "project.export.download",
        "export",
        job.id,
        {
            "project_id": str(project.id),
            "mode": job.mode,
            "file_name": job.file_name,
            "sha256": job.sha256,
            "size_bytes": job.size_bytes,
        },
    )
    db.commit()
    return FileResponse(
        path=str(path),
        media_type=DOCX_MEDIA_TYPE,
        filename=job.file_name or path.name,
    )

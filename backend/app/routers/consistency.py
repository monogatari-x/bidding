"""D16：全篇一致性终审 API。"""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.models import User
from app.services import consistency as consistency_service
from app.services.access import get_project_or_404, require_project_access

router = APIRouter(tags=["consistency"])


class ConsistencyReviewBody(BaseModel):
    use_llm: bool = False


@router.post("/projects/{project_id}/consistency:review", response_model=None)
def review_consistency(
    project_id: UUID,
    body: ConsistencyReviewBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """全篇一致性终审：跨章重复 / 术语一致性 / 多主题覆盖 + 可选 LLM 建议。"""
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    return consistency_service.review_consistency(
        db, user, project, use_llm=bool(body.use_llm) if body else False
    )


@router.get("/projects/{project_id}/consistency", response_model=None)
def get_latest_consistency(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    report = consistency_service.latest_report(db, project.id)
    return {"report": report, "has_report": report is not None}

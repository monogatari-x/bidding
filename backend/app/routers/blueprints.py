"""D16：全篇蓝图 API（生成 / 启用 / 查询 / 修订）。"""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.llm import LLMError
from app.models import Project, User
from app.services import blueprint as blueprint_service
from app.services.access import get_project_or_404, require_project_access

router = APIRouter(tags=["blueprint"])


class BlueprintGenerateBody(BaseModel):
    instruction: str | None = None


class BlueprintActivateBody(BaseModel):
    blueprint_id: UUID | None = None


class BlueprintEditBody(BaseModel):
    style_basis: str | None = None
    global_caution: str | None = None
    terminology: list[dict] | None = None
    chapters: list[dict] | None = None


def _raise_llm(exc: LLMError):
    raise err(
        exc.code,
        str(exc),
        502,
        {"llm_status": exc.status} if exc.status is not None else {},
    )


@router.post("/projects/{project_id}/blueprint:generate", response_model=None)
def generate_blueprint(
    project_id: UUID,
    body: BlueprintGenerateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    instruction = (body.instruction if body else None) or None
    if instruction and len(instruction) > 4000:
        raise err("INSTRUCTION_TOO_LONG", "修改意见不能超过 4000 字", 422)
    try:
        return blueprint_service.generate_blueprint(db, user, project, instruction)
    except LLMError as exc:
        _raise_llm(exc)


@router.post("/projects/{project_id}/blueprint:activate", response_model=None)
def activate_blueprint(
    project_id: UUID,
    body: BlueprintActivateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return blueprint_service.activate_blueprint(
        db, user, project, body.blueprint_id if body else None
    )


@router.get("/projects/{project_id}/blueprint", response_model=None)
def get_blueprint(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """返回 active 蓝图；没有 active 时 blueprint=null，latest 给出最新草稿供 P04 展示。"""
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    active = blueprint_service.active_blueprint(db, project.id)
    latest = blueprint_service.latest_blueprint(db, project.id)
    warnings: list[str] = []
    if active is None:
        warnings.append("尚未启用全篇蓝图；章节生成会提示“章节间一致性可能下降”。")
    return {
        "blueprint": blueprint_service.serialize_blueprint(active) if active else None,
        "active": active is not None,
        "latest": blueprint_service.serialize_blueprint(latest) if latest else None,
        "warnings": warnings,
    }


@router.get("/projects/{project_id}/blueprints", response_model=None)
def list_blueprints(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    return blueprint_service.list_blueprints(db, project.id)


@router.patch("/blueprints/{blueprint_id}", response_model=None)
def edit_blueprint(
    blueprint_id: UUID,
    body: BlueprintEditBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = blueprint_service.get_blueprint_or_404(db, blueprint_id)
    project = get_project_or_404(db, user.tenant_id, row.project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return blueprint_service.edit_blueprint(
        db, user, project, blueprint_id, body.model_dump(exclude_unset=True)
    )

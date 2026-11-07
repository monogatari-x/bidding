"""D14：专业包（skill）列表、详情、候选与版本 API。

- 查看：任何已登录用户；
- 生成候选 / 审批 / 驳回 / 回滚：poc-admin 或 owner/admin；
- 候选不自动生效，审批才递增版本；旧版本 retired，可回滚。
"""
from uuid import UUID
from pathlib import Path
import re

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.llm import LLMError
from app.models import SkillCandidate, SkillVersion, User
from app.services import skill_learning
from app.services import skills as skill_service

router = APIRouter(tags=["skills"])


class CandidateGenerateBody(BaseModel):
    project_id: UUID | None = None
    limit: int = 20


class CandidateRejectBody(BaseModel):
    reason: str | None = None


def _raise_llm(exc: LLMError):
    raise err(
        exc.code,
        str(exc),
        502,
        {"llm_status": exc.status} if exc.status is not None else {},
    )


def _load(name: str) -> dict:
    try:
        return skill_service.load_skill(name)
    except skill_service.SkillError as exc:
        raise err(exc.code, str(exc), 404)


@router.get("/skills", response_model=None)
def list_skills(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    root = skill_service.SKILLS_DIR
    names: list[str] = []
    if root.exists():
        for path in sorted(root.iterdir()):
            if path.is_dir() and (path / "manifest.yaml").exists():
                names.append(path.name)
    if skill_service.DEFAULT_SKILL_NAME not in names:
        names.insert(0, skill_service.DEFAULT_SKILL_NAME)
    items = []
    for name in names:
        try:
            skill = skill_service.load_skill(name)
            skill_service.ensure_initial_version(db, skill, user)
            items.append(skill_service.serialize_skill(skill, db))
        except skill_service.SkillError as exc:
            items.append({"name": name, "error": exc.code, "message": str(exc)})
    db.commit()
    return items


@router.get("/skills/{name}", response_model=None)
def get_skill(
    name: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    skill = _load(name)
    skill_service.ensure_initial_version(db, skill, user)
    db.commit()
    payload = skill_service.serialize_skill(skill, db)
    payload["versions"] = [
        skill_service.serialize_version(row)
        for row in skill_service.versions_for(db, name)
    ]
    payload["candidate_count"] = skill_service.skill_count_hint(db, name)
    payload["sources_markdown"] = skill["sources"]
    return payload


@router.get("/skills/{name}/versions", response_model=None)
def list_versions(
    name: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    skill = _load(name)
    skill_service.ensure_initial_version(db, skill, user)
    db.commit()
    return [
        skill_service.serialize_version(row)
        for row in skill_service.versions_for(db, name)
    ]


@router.get("/skills/{name}/candidates", response_model=None)
def list_candidates(
    name: str,
    status: str | None = Query(default=None, pattern="^(draft|approved|rejected)$"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _load(name)
    query = db.query(SkillCandidate).filter(
        SkillCandidate.tenant_id == user.tenant_id,
        SkillCandidate.skill_name == name,
    )
    if status:
        query = query.filter(SkillCandidate.status == status)
    rows = query.order_by(SkillCandidate.created_at.desc()).all()
    return [skill_learning.serialize_candidate(row) for row in rows]


@router.get('/skills/{name}/versions/{version}/content', response_model=None)
def version_content(name: str, version: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if not re.fullmatch(r'[A-Za-z0-9_-]+', name) or not re.fullmatch(r'\d+\.\d+\.\d+', version):
        raise err('SKILL_VERSION_INVALID', '版本或专业包名称不合法', 422)
    row = db.query(SkillVersion).filter(SkillVersion.skill_name == name, SkillVersion.version == version).first()
    if row is None:
        raise err('SKILL_VERSION_NOT_FOUND', '未找到该版本记录', 404)
    base = (skill_service.SKILLS_DIR / name).resolve()
    root = base / 'versions' / version
    if not root.is_dir():
        current = _load(name)
        if current['version'] != version:
            raise err('SKILL_SNAPSHOT_MISSING', '该历史版本的规则快照缺失，无法展示；不会用当前规则替代。', 404)
        root = base
    root = root.resolve()
    if not root.is_relative_to(base):
        raise err('SKILL_SNAPSHOT_INVALID', '规则快照位置不合法', 409)
    index = skill_service.file_index({'root': root})
    if skill_service.hash_file_index(index) != row.content_hash:
        raise err('SKILL_SNAPSHOT_CHANGED', '该版本文件与登记校验值不一致，请核对后再查看。', 409)
    files = []
    for rel, digest in index.items():
        path = (root / rel).resolve()
        if not path.is_relative_to(root):
            raise err('SKILL_SNAPSHOT_INVALID', '规则文件位置不合法', 409)
        if path.suffix.lower() not in {'.md', '.yaml', '.yml', '.json', '.txt'}:
            continue
        files.append({'path': rel, 'sha256': digest, 'content': path.read_text(encoding='utf-8')})
    return {**skill_service.serialize_version(row), 'files': files}


@router.post("/skills/{name}/candidates:generate", response_model=None)
def generate_candidates(
    name: str,
    body: CandidateGenerateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    _load(name)
    try:
        return skill_learning.generate_candidates(
            db,
            user,
            name,
            project_id=body.project_id if body else None,
            limit=body.limit if body else 20,
        )
    except LLMError as exc:
        _raise_llm(exc)


@router.post("/skills/candidates/{candidate_id}/approve", response_model=None)
def approve_candidate(
    candidate_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return skill_learning.approve_candidate(db, user, candidate_id)


@router.post("/skills/candidates/{candidate_id}/reject", response_model=None)
def reject_candidate(
    candidate_id: UUID,
    body: CandidateRejectBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return skill_learning.reject_candidate(db, user, candidate_id, body.reason)


@router.post("/skills/{name}/versions/{version}:activate", response_model=None)
def activate_version(
    name: str,
    version: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return skill_learning.activate_version(db, user, name, version)

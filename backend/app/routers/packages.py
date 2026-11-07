"""成果包接口（D1 子集）。POC 固定 kind=technical_design、coverage_mode=selected_chapters。"""
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.models import DeliverablePackage, Lot, User
from app.schemas import PackageCreate, PackageOut
from app.services.access import claim_lot_for_project, require_project_access

router = APIRouter(tags=["packages"])


@router.post("/lots/{lot_id}/packages", response_model=PackageOut, status_code=201)
def create_package(
    lot_id: UUID,
    body: PackageCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    lot = db.query(Lot).filter(Lot.id == lot_id, Lot.tenant_id == user.tenant_id).first()
    if lot is None:
        # 统一策略：不泄露存在性
        from app.errors import err

        raise err("FORBIDDEN", "无权访问该标段", 403)
    require_project_access(db, user, lot.project_id, min_role="owner")
    # 复合外键已保证 tenant 一致；这里再显式断言 lot 属于其项目链路
    claim_lot_for_project(db, user.tenant_id, lot.project_id, lot.id)
    package = DeliverablePackage(
        tenant_id=user.tenant_id,
        project_id=lot.project_id,
        lot_id=lot.id,
        kind=body.kind,
        coverage_mode=body.coverage_mode,
        template_version_id=body.template_version_id,
        created_by=user.id,
    )
    db.add(package)
    db.commit()
    db.refresh(package)
    return package

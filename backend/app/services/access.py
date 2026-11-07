"""访问控制与对象归属校验。所有接口的权限判定必须经过这里，不得在路由内自行实现第二套。"""
from uuid import UUID

from sqlalchemy.orm import Session

from app.auth import ROLE_LEVEL
from app.errors import err
from app.models import Lot, Membership, Project


def get_membership(db: Session, user_id: UUID, project_id: UUID) -> Membership | None:
    return (
        db.query(Membership)
        .filter(Membership.user_id == user_id, Membership.project_id == project_id)
        .first()
    )


def require_project_access(db: Session, user, project_id: UUID, min_role: str = "reviewer") -> Membership:
    """成员关系校验；非成员一律 403，错误信息不携带项目名等元数据。"""
    m = get_membership(db, user.id, project_id)
    if m is None:
        raise err("FORBIDDEN", "无权访问该项目", 403)
    if ROLE_LEVEL.get(m.role, 0) < ROLE_LEVEL[min_role]:
        raise err("FORBIDDEN", f"当前角色（{m.role}）无权执行该操作", 403)
    return m


def get_project_or_404(db: Session, tenant_id: UUID, project_id: UUID) -> Project:
    project = (
        db.query(Project)
        .filter(Project.id == project_id, Project.tenant_id == tenant_id)
        .first()
    )
    if project is None:
        # 统一 403 策略：无权/不存在不区分，避免探测
        raise err("FORBIDDEN", "无权访问该项目", 403)
    return project


def claim_lot_for_project(db: Session, tenant_id: UUID, project_id: UUID, lot_id: UUID) -> Lot:
    """标段必须存在且属于当前项目；跨项目/跨租户挂接在这里被拒。"""
    lot = db.query(Lot).filter(Lot.id == lot_id, Lot.tenant_id == tenant_id).first()
    if lot is None:
        raise err("NOT_FOUND", "标段不存在", 404)
    if lot.project_id != project_id:
        raise err("LOT_PROJECT_MISMATCH", "标段不属于该项目", 422)
    return lot

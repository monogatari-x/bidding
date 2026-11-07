"""审计留痕（POC 最小实现）。

删除与批量确认等破坏性操作必须调用 record()，与业务写在同一事务里提交；
审计失败时不吞异常（宁可操作失败，也不做无留痕的删除）。
"""
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import AuditEvent, User


def record(
    db: Session,
    user: User,
    action: str,
    object_type: str,
    object_id: UUID | None = None,
    detail: dict | None = None,
) -> AuditEvent:
    event = AuditEvent(
        tenant_id=user.tenant_id,
        actor_id=user.id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        detail=detail or {},
        created_by=user.id,
    )
    db.add(event)
    return event

"""D14：反馈事件写入（学习数据，与 AuditEvent 分开）。

所有写入与业务操作同事务：调用方负责 commit。写失败不吞异常，避免
“业务成功但学习数据丢失”无法追溯。
"""
from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import FeedbackEvent, User


def _jsonable(value):
    """把 UUID/datetime 等转成可 JSON 序列化的值；保留中文字符。"""
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    return value


def record_event(
    db: Session,
    user: User,
    *,
    project_id: UUID | None,
    object_type: str,
    object_id: UUID | None,
    action: str,
    instruction: str | None = None,
    before: dict | None = None,
    after: dict | None = None,
    skill_version: str | None = None,
    model: str | None = None,
) -> FeedbackEvent:
    event = FeedbackEvent(
        tenant_id=user.tenant_id,
        project_id=project_id,
        object_type=object_type,
        object_id=object_id,
        action=action,
        instruction=(instruction or "").strip()[:4000] or None,
        before_json=_jsonable(before) if before else None,
        after_json=_jsonable(after) if after else None,
        skill_version=skill_version,
        model=model,
        actor_id=user.id,
        created_by=user.id,
    )
    db.add(event)
    return event


def serialize_event(event: FeedbackEvent) -> dict:
    return {
        "id": str(event.id),
        "tenant_id": str(event.tenant_id),
        "project_id": str(event.project_id) if event.project_id else None,
        "object_type": event.object_type,
        "object_id": str(event.object_id) if event.object_id else None,
        "action": event.action,
        "instruction": event.instruction,
        "before_json": event.before_json or {},
        "after_json": event.after_json or {},
        "skill_version": event.skill_version,
        "model": event.model,
        "actor_id": str(event.actor_id) if event.actor_id else None,
        "created_at": event.created_at.isoformat() if event.created_at else None,
    }

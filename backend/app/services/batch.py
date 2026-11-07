"""批量确认（要求/事实共用）。

规则：
- 只处理 status=candidate 的条目；不存在的 ID 与已确认/已驳回/已替代的条目跳过；
- 涉及的项目必须是当前用户的 owner/admin（与单条确认一致），否则 403；
- 每条写一条 Confirmation(decision=confirm, reason="批量确认")；
- 整批写一条 AuditEvent，记录数量与跳过清单。
"""
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Confirmation, User
from app.services import audit
from app.services import feedback as feedback_service
from app.services.access import require_project_access


def batch_confirm(
    db: Session,
    user: User,
    ids: list[UUID],
    model,
    object_type: str,
    action: str,
) -> dict:
    if not ids:
        return {"confirmed": 0, "skipped": 0, "skipped_ids": [], "confirmed_ids": []}

    rows = (
        db.query(model)
        .filter(model.tenant_id == user.tenant_id, model.id.in_(ids))
        .all()
    )
    by_id = {row.id: row for row in rows}

    # 权限在写之前统一判定：任一项目无权即整批 403，不产生半批数据
    for project_id in {row.project_id for row in rows}:
        require_project_access(db, user, project_id, min_role="owner")

    confirmed_ids: list[str] = []
    skipped_ids: list[str] = []
    confirmed_project_ids: set[str] = set()
    for revision_id in ids:
        row = by_id.get(revision_id)
        if row is None or row.status != "candidate":
            skipped_ids.append(str(revision_id))
            continue
        conf = Confirmation(
            tenant_id=user.tenant_id,
            object_revision_id=row.id,
            decision="confirm",
            reason="批量确认",
            actor_id=user.id,
            evidence_ids=row.source_ids,
        )
        db.add(conf)
        db.flush()
        row.status = "confirmed"
        row.confirmation_id = conf.id
        # 人工批量确认也是一次明确表态：解除“原文已修改，需复核”提示
        row.needs_recheck = False
        confirmed_ids.append(str(row.id))
        confirmed_project_ids.add(str(row.project_id))

    if confirmed_ids:
        feedback_service.record_event(
            db,
            user,
            project_id=UUID(confirmed_project_ids.pop()) if len(confirmed_project_ids) == 1 else None,
            object_type=object_type,
            object_id=None,
            action="confirm",
            instruction="批量确认",
            before={"status": "candidate"},
            after={"confirmed": len(confirmed_ids), "skipped": len(skipped_ids)},
        )

    audit.record(
        db,
        user,
        action,
        object_type,
        None,
        {
            "confirmed": len(confirmed_ids),
            "skipped": len(skipped_ids),
            "skipped_ids": skipped_ids,
            "confirmed_ids": confirmed_ids,
            "project_ids": sorted({str(row.project_id) for row in rows}),
        },
    )
    db.commit()
    return {
        "confirmed": len(confirmed_ids),
        "skipped": len(skipped_ids),
        "skipped_ids": skipped_ids,
        "confirmed_ids": confirmed_ids,
    }

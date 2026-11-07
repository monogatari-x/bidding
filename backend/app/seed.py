"""POC 预置数据：1 个演示机构 + 1 个对照机构，4 个测试账号。

⚠️ 仅 POC 演示/测试用；正式环境删除本文件，改由管理员界面建号。
"""
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Membership, Project, Tenant, User

# 固定 UUID 便于测试断言（POC 演示数据，非敏感）
TENANT_DEMO = UUID("00000000-0000-4000-8000-0000000000a1")
TENANT_OTHER = UUID("00000000-0000-4000-8000-0000000000a2")
USER_ADMIN = UUID("00000000-0000-4000-8000-0000000000b1")  # demo 机构管理员
USER_ALICE = UUID("00000000-0000-4000-8000-0000000000b2")  # 项目负责人（建项目）
USER_BOB = UUID("00000000-0000-4000-8000-0000000000b3")  # demo 机构但非项目成员（负向测试）
USER_CAROL = UUID("00000000-0000-4000-8000-0000000000b4")  # 另一机构用户（跨租户负向测试）

ACCOUNTS = ("poc-admin", "alice", "bob", "carol")


def seed_if_empty(db: Session) -> None:
    if db.query(User).count() > 0:
        return
    db.add(Tenant(id=TENANT_DEMO, name="演示设计院（POC）", status="active"))
    db.add(Tenant(id=TENANT_OTHER, name="对照机构（POC）", status="active"))
    db.add_all(
        [
            User(id=USER_ADMIN, tenant_id=TENANT_DEMO, account="poc-admin", display_name="POC管理员"),
            User(id=USER_ALICE, tenant_id=TENANT_DEMO, account="alice", display_name="项目负责人甲"),
            User(id=USER_BOB, tenant_id=TENANT_DEMO, account="bob", display_name="非成员乙"),
            User(id=USER_CAROL, tenant_id=TENANT_OTHER, account="carol", display_name="外机构丙"),
        ]
    )
    db.commit()

"""D1 验收测试：项目/标段/成果包可用性 + AC-01 隔离负向 + 持久化 + 数据库层拒绝跨项目关联。

对应任务书 D1 验收：
- 启动一次能登录预置账号、建项目/标段/成果包，重启后记录仍在；
- 项目外用户不能读项目；数据库能拒绝跨项目关联（前置：目标对象存在且有权用户可读）。
"""
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import DeliverablePackage, Project
from app.seed import TENANT_DEMO, TENANT_OTHER


def _mk_project(client, name="某河道治理勘察设计"):
    r = client.post(
        "/api/v1/projects",
        json={
            "name": name,
            "engineering_type": "river",
            "service_stage": "初步设计",
            "summary": "POC 合成项目",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _mk_lot(client, project_id, code="LOT-A", name="一标段"):
    r = client.post(f"/api/v1/projects/{project_id}/lots", json={"code": code, "name": name})
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 前置证明：对象存在且有权用户可读（避免"无对象"伪装成权限通过） ----------
def test_member_can_read_own_project(as_alice):
    p = _mk_project(as_alice)
    r = as_alice.get(f"/api/v1/projects/{p['id']}")
    assert r.status_code == 200
    assert r.json()["name"].startswith("某河道")


def test_create_lot_and_package(as_alice):
    p = _mk_project(as_alice, name="某灌区改造项目")
    lot = _mk_lot(as_alice, p["id"])
    r = as_alice.post(f"/api/v1/lots/{lot['id']}/packages", json={})
    assert r.status_code == 201, r.text
    pkg = r.json()
    assert pkg["kind"] == "technical_design"
    assert pkg["coverage_mode"] == "selected_chapters"
    assert pkg["project_id"] == p["id"]
    assert pkg["lot_id"] == lot["id"]


# ---------- AC-01：无权用户（同租户非成员） ----------
def test_outsider_cannot_read_project(as_alice, as_bob):
    p = _mk_project(as_alice)
    r = as_bob.get(f"/api/v1/projects/{p['id']}")
    assert r.status_code == 403
    body = r.json()
    assert body["code"] == "FORBIDDEN"
    # 不泄露项目元数据
    assert p["name"] not in r.text


def test_outsider_cannot_create_lot(as_alice, as_bob):
    p = _mk_project(as_alice)
    r = as_bob.post(f"/api/v1/projects/{p['id']}/lots", json={"code": "X", "name": "越权标段"})
    assert r.status_code == 403


def test_outsider_cannot_create_package(as_alice, as_bob):
    p = _mk_project(as_alice)
    lot = _mk_lot(as_alice, p["id"])
    r = as_bob.post(f"/api/v1/lots/{lot['id']}/packages", json={})
    assert r.status_code == 403


# ---------- AC-01：跨租户用户 ----------
def test_other_tenant_cannot_read_project(as_alice, as_carol):
    p = _mk_project(as_alice)
    r = as_carol.get(f"/api/v1/projects/{p['id']}")
    assert r.status_code == 403


def test_other_tenant_cannot_create_package(as_alice, as_carol):
    p = _mk_project(as_alice)
    lot = _mk_lot(as_alice, p["id"])
    r = as_carol.post(f"/api/v1/lots/{lot['id']}/packages", json={})
    assert r.status_code in (403, 404)


# ---------- 未认证 ----------
def test_missing_auth_rejected(client):
    r = client.get("/api/v1/projects/00000000-0000-4000-8000-0000000000ff")
    assert r.status_code == 401
    assert r.json()["code"] == "UNAUTHENTICATED"


# ---------- 冲突：标段编号重复 ----------
def test_lot_code_conflict(as_alice):
    p = _mk_project(as_alice, name="编号冲突测试项目")
    _mk_lot(as_alice, p["id"], code="LOT-D")
    r = as_alice.post(f"/api/v1/projects/{p['id']}/lots", json={"code": "LOT-D", "name": "重复"})
    assert r.status_code == 409
    assert r.json()["code"] == "LOT_CODE_CONFLICT"


# ---------- 持久化：重启（新建客户端实例）后记录仍在 ----------
def test_restart_persistence(app, as_alice):
    p = _mk_project(as_alice, name="重启持久化项目")
    _mk_lot(as_alice, p["id"], code="LOT-P", name="持久化标段")
    # 模拟重启：新的 TestClient 实例（同一 SQLite 文件）
    with TestClient(app) as c2:
        c2.headers.update({"X-POC-User": "alice"})
        r = c2.get(f"/api/v1/projects/{p['id']}")
        assert r.status_code == 200
        assert r.json()["name"] == "重启持久化项目"


# ---------- 数据库层拒绝跨项目关联（绕过 API 直插） ----------
def test_db_rejects_cross_project_package(as_alice):
    p1 = _mk_project(as_alice, name="数据库约束项目一")
    p2 = _mk_project(as_alice, name="数据库约束项目二")
    lot1 = _mk_lot(as_alice, p1["id"], code="LOT-1", name="项目一标段")
    db = SessionLocal()
    try:
        db.add(
            DeliverablePackage(
                tenant_id=TENANT_DEMO,
                project_id=UUID(p2["id"]),  # 故意：项目二 + 项目一的标段
                lot_id=UUID(lot1["id"]),
            )
        )
        db.commit()
        pytest.fail("跨项目关联应被数据库拒绝")
    except IntegrityError:
        db.rollback()
    finally:
        db.close()
    # 对照：同项目组合可正常插入
    db = SessionLocal()
    try:
        db.add(
            DeliverablePackage(
                tenant_id=TENANT_DEMO, project_id=UUID(p1["id"]), lot_id=UUID(lot1["id"])
            )
        )
        db.commit()
    finally:
        db.close()


def test_db_rejects_cross_tenant_reference(as_alice):
    p1 = _mk_project(as_alice, name="跨租户约束项目")
    lot1 = _mk_lot(as_alice, p1["id"], code="LOT-T", name="租户标段")
    db = SessionLocal()
    try:
        db.add(
            DeliverablePackage(
                tenant_id=TENANT_OTHER,  # 另一租户
                project_id=UUID(p1["id"]),
                lot_id=UUID(lot1["id"]),
            )
        )
        db.commit()
        pytest.fail("跨租户关联应被数据库拒绝")
    except IntegrityError:
        db.rollback()
    finally:
        db.close()

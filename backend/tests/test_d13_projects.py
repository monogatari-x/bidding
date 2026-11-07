"""D13 验收测试：项目列表/归档恢复/物理删除级联。

覆盖：
- 列表只返回成员项目、默认排除归档、include_archived 生效、非成员不泄露；
- 创建者自动 owner；
- archive/unarchive 权限、状态与审计；
- 删除 confirm_name 不匹配 422、非 owner 403、跨租户 403；
- 合成项目全链路级联删除（资料/解析/要求/事实/章节/反馈/导出），其他项目不受影响；
- 删除失败回滚不半删（注入审计错误模拟事务中断）。

双库：默认 SQLite；设置 BIDPOC_DATABASE_URL 指向 PostgreSQL bid_poc_test 跑第二遍。
"""
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import (
    AuditEvent,
    Chapter,
    ChapterPlanHistory,
    ChapterRevision,
    Confirmation,
    DeliverablePackage,
    Document,
    DocumentApplicability,
    DocumentVersion,
    ExportJob,
    FactRevision,
    FeedbackEvent,
    Lot,
    Membership,
    ParseRun,
    Project,
    RequirementRevision,
    SourceBlock,
    SourceBlockCorrection,
)
from app.routers import projects as projects_router
from app.seed import TENANT_DEMO, USER_ADMIN, USER_ALICE, USER_BOB

from tests.test_d8_chapters import _add_member

@pytest.fixture()
def as_admin(app):
    """同租户另一个非项目成员账号；用于验证“非成员项目不出现在列表”，
    且不把 bob 变成任何项目的 owner（避免污染 D14 的“任一项目 owner 可审批”判定）。"""
    with TestClient(app) as c:
        c.headers.update({"X-POC-User": "poc-admin"})
        yield c


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _mk_project(client, name):
    r = client.post(
        "/api/v1/projects",
        json={
            "name": name,
            "engineering_type": "river",
            "service_stage": "初步设计",
            "summary": "D13 合成项目（可安全删除）",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def _mk_lot(client, pid):
    r = client.post(f"/api/v1/projects/{pid}/lots", json={"code": "D13-LOT", "name": "合成标段"})
    assert r.status_code == 201, r.text
    return r.json()


def _doc_chain(pid, lot_id):
    """建 2 个版本（含 predecessor 链）、解析记录、原文块、适用范围、原文更正。"""
    db = SessionLocal()
    try:
        doc = Document(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            role="tender",
            title="D13 合成招标文件.pdf",
            classification="local_only",
            created_by=USER_ALICE,
        )
        db.add(doc)
        db.flush()
        ver1 = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=1,
            original_filename="d13.pdf",
            object_key=f"test/d13-{uuid4()}.pdf",
            sha256="c" * 64,
            size_bytes=128,
            mime="application/pdf",
            created_by=USER_ALICE,
        )
        db.add(ver1)
        db.flush()
        ver2 = DocumentVersion(
            tenant_id=TENANT_DEMO,
            document_id=doc.id,
            revision=2,
            predecessor_id=ver1.id,
            original_filename="d13-v2.pdf",
            object_key=f"test/d13-{uuid4()}.pdf",
            sha256="d" * 64,
            size_bytes=256,
            mime="application/pdf",
            created_by=USER_ALICE,
        )
        db.add(ver2)
        db.flush()
        run = ParseRun(
            tenant_id=TENANT_DEMO,
            document_version_id=ver2.id,
            parser_id="stub-d13",
            parser_version="1",
            status="succeeded",
            total_pages=1,
            parsed_pages=1,
            created_by=USER_ALICE,
        )
        db.add(run)
        db.flush()
        block = SourceBlock(
            tenant_id=TENANT_DEMO,
            parse_run_id=run.id,
            document_version_id=ver2.id,
            page_no=1,
            block_type="page",
            text="D13 合成原文：综合治理河长 12.3km。",
            content_sha256="e" * 64,
            created_by=USER_ALICE,
        )
        db.add(block)
        db.flush()
        for version in (ver1, ver2):
            db.add(
                DocumentApplicability(
                    tenant_id=TENANT_DEMO,
                    document_version_id=version.id,
                    project_id=UUID(pid),
                    lot_id=UUID(lot_id),
                    confirmed_by=USER_ALICE,
                )
            )
        db.add(
            SourceBlockCorrection(
                tenant_id=TENANT_DEMO,
                block_id=block.id,
                old_text="12.3km",
                new_text="12.4km",
                old_quality="textlayer",
                actor_id=USER_ALICE,
                reason="D13 合成更正",
            )
        )
        db.commit()
        return {
            "document_id": str(doc.id),
            "version_ids": [str(ver1.id), str(ver2.id)],
            "run_id": str(run.id),
            "block_id": str(block.id),
        }
    finally:
        db.close()


def _insert_requirement(pid, quote, source_ids, *, lot_id=None):
    db = SessionLocal()
    try:
        row = RequirementRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type="lot_specific" if lot_id else "project_common",
            lot_id=UUID(lot_id) if lot_id else None,
            category="other",
            quote=quote,
            source_ids=source_ids,
            status="candidate",
            created_by=USER_ALICE,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _insert_fact(pid, key, value, source_ids):
    db = SessionLocal()
    try:
        row = FactRevision(
            logical_id=uuid4(),
            revision=1,
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            scope_type="project_common",
            key=key,
            object_label=f"{key}对象",
            value_type="text",
            value=value,
            conditions={
                "start_event": None,
                "stage": None,
                "condition": None,
                "frequency": None,
                "vertical_datum": None,
                "station": None,
            },
            claim_type="source_fact",
            source_ids=source_ids,
            status="candidate",
            created_by=USER_ALICE,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return str(row.id)
    finally:
        db.close()


def _insert_chapters(pid, requirement_ids):
    """父/子章节 + 正文版本 + 目录重做历史（覆盖自引用 FK 与子表）。"""
    db = SessionLocal()
    try:
        parent = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            parent_id=None,
            title="D13 合成一级章节",
            level=1,
            order_no=1,
            objective="验证删除级联。",
            requirement_revision_ids=requirement_ids,
            target_length=1800,
            status="draft",
            archived=False,
            created_by=USER_ALICE,
        )
        db.add(parent)
        db.flush()
        child = Chapter(
            tenant_id=TENANT_DEMO,
            project_id=UUID(pid),
            parent_id=parent.id,
            title="D13 合成二级小节",
            level=2,
            order_no=1,
            objective="验证父节点自引用删除。",
            requirement_revision_ids=[],
            target_length=800,
            status="draft",
            archived=False,
            created_by=USER_ALICE,
        )
        db.add(child)
        db.flush()
        revision = ChapterRevision(
            tenant_id=TENANT_DEMO,
            chapter_id=parent.id,
            revision=1,
            content_json={
                "blocks": [{"id": "b1", "type": "paragraph", "text": "D13 合成章节正文。"}],
                "claims": [],
                "requirement_responses": [],
            },
            input_snapshot={"d13": True},
            model="stub",
            prompt_version="d13-test",
            status="draft",
            source_state="none",
            created_by=USER_ALICE,
        )
        db.add(revision)
        db.add(
            ChapterPlanHistory(
                tenant_id=TENANT_DEMO,
                chapter_id=parent.id,
                old_values={"title": "旧标题"},
                new_values={"title": parent.title},
                instruction="D13 合成目录调整",
                actor_id=USER_ALICE,
                created_by=USER_ALICE,
            )
        )
        db.commit()
        return {
            "chapter_ids": [str(parent.id), str(child.id)],
            "chapter_revision_id": str(revision.id),
        }
    finally:
        db.close()


def _build_full_project(client, name):
    project = _mk_project(client, name)
    pid = project["id"]
    lot = _mk_lot(client, pid)
    package = client.post(f"/api/v1/lots/{lot['id']}/packages", json={})
    assert package.status_code == 201, package.text
    chain = _doc_chain(pid, lot["id"])
    req_id = _insert_requirement(pid, "D13 合成要求：须提供勘察方案。", [chain["block_id"]], lot_id=lot["id"])
    fact_id = _insert_fact(pid, "D13合成事实", "12.3km", [chain["block_id"]])
    chapters = _insert_chapters(pid, [req_id])
    # 确认要求/事实：生成 confirmations 与 feedback_events
    r = client.post(f"/api/v1/requirements/{req_id}/confirm", json={"decision": "confirm"})
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/facts/{fact_id}/confirm", json={"decision": "confirm"})
    assert r.status_code == 200, r.text
    # 真实导出：产生 export_jobs 行与磁盘文件
    r = client.post(f"/api/v1/projects/{pid}/exports", json={"mode": "review_draft"})
    assert r.status_code == 201, r.text
    export = r.json()
    return {
        "project": project,
        "pid": pid,
        "lot_id": lot["id"],
        "package_id": package.json()["id"],
        "requirement_id": req_id,
        "fact_id": fact_id,
        "export_id": export["export_id"] if "export_id" in export else export.get("id"),
        **chain,
        **chapters,
    }


def _row_counts(pid):
    db = SessionLocal()
    try:
        return {
            "project": db.query(Project).filter(Project.id == UUID(pid)).count(),
            "memberships": db.query(Membership).filter(Membership.project_id == UUID(pid)).count(),
            "lots": db.query(Lot).filter(Lot.project_id == UUID(pid)).count(),
            "documents": db.query(Document).filter(Document.project_id == UUID(pid)).count(),
            "requirements": db.query(RequirementRevision)
            .filter(RequirementRevision.project_id == UUID(pid))
            .count(),
            "facts": db.query(FactRevision).filter(FactRevision.project_id == UUID(pid)).count(),
            "chapters": db.query(Chapter).filter(Chapter.project_id == UUID(pid)).count(),
            "feedback": db.query(FeedbackEvent).filter(FeedbackEvent.project_id == UUID(pid)).count(),
            "exports": db.query(ExportJob).filter(ExportJob.project_id == UUID(pid)).count(),
            "packages": db.query(DeliverablePackage)
            .filter(DeliverablePackage.project_id == UUID(pid))
            .count(),
        }
    finally:
        db.close()


def _audit_rows(action, pid):
    db = SessionLocal()
    try:
        return (
            db.query(AuditEvent)
            .filter(AuditEvent.action == action, AuditEvent.object_id == UUID(pid))
            .all()
        )
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 列表
# ---------------------------------------------------------------------------


def test_list_only_member_projects_and_no_leak(as_alice, as_admin):
    alice_project = _mk_project(as_alice, f"D13-ALICE-{uuid4().hex[:8]}")
    admin_project = _mk_project(as_admin, f"D13-OTHER-{uuid4().hex[:8]}")

    rows = as_alice.get("/api/v1/projects").json()
    ids = {row["id"] for row in rows}
    assert alice_project["id"] in ids
    assert admin_project["id"] not in ids
    assert admin_project["name"] not in str(rows)

    mine = next(row for row in rows if row["id"] == alice_project["id"])
    assert mine["role"] == "owner"
    assert mine["status"] == "active"
    assert mine["chapter_count"] == 0 and mine["document_count"] == 0
    assert "updated_at" in mine


def test_create_sets_owner_membership(as_alice):
    project = _mk_project(as_alice, f"D13-OWNER-{uuid4().hex[:8]}")
    db = SessionLocal()
    try:
        membership = (
            db.query(Membership)
            .filter(
                Membership.project_id == UUID(project["id"]),
                Membership.user_id == USER_ALICE,
            )
            .one()
        )
        assert membership.role == "owner"
    finally:
        db.close()
    rows = as_alice.get("/api/v1/projects").json()
    assert next(r for r in rows if r["id"] == project["id"])["role"] == "owner"


def test_list_counts_and_archive_filter(as_alice):
    project = _mk_project(as_alice, f"D13-ARCHIVE-LIST-{uuid4().hex[:8]}")
    pid = project["id"]
    lot = _mk_lot(as_alice, pid)
    _doc_chain(pid, lot["id"])

    row = next(r for r in as_alice.get("/api/v1/projects").json() if r["id"] == pid)
    assert row["document_count"] == 1

    r = as_alice.post(f"/api/v1/projects/{pid}/archive")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "archived"

    active_ids = {x["id"] for x in as_alice.get("/api/v1/projects").json()}
    assert pid not in active_ids
    all_rows = as_alice.get("/api/v1/projects", params={"include_archived": "true"}).json()
    archived = next(x for x in all_rows if x["id"] == pid)
    assert archived["status"] == "archived"

    # 归档后详情仍可由成员访问（POC 允许）
    assert as_alice.get(f"/api/v1/projects/{pid}").status_code == 200

    r = as_alice.post(f"/api/v1/projects/{pid}/unarchive")
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert pid in {x["id"] for x in as_alice.get("/api/v1/projects").json()}


# ---------------------------------------------------------------------------
# 归档权限与审计
# ---------------------------------------------------------------------------


def test_archive_requires_owner_and_writes_audit(as_alice, as_bob, as_carol):
    project = _mk_project(as_alice, f"D13-PERM-{uuid4().hex[:8]}")
    pid = project["id"]
    _add_member(pid, role="reviewer", user_id=USER_BOB)

    r = as_bob.post(f"/api/v1/projects/{pid}/archive")
    assert r.status_code == 403
    # 跨租户同样 403，且不泄露项目信息
    r = as_carol.post(f"/api/v1/projects/{pid}/archive")
    assert r.status_code == 403
    assert project["name"] not in r.text

    r = as_alice.post(f"/api/v1/projects/{pid}/archive")
    assert r.status_code == 200
    audits = _audit_rows("project.archive", pid)
    assert len(audits) == 1
    assert audits[0].detail["previous_status"] == "active"
    assert audits[0].detail["status"] == "archived"
    # 归档后详情与导出仍对成员开放（只从列表隐藏）
    assert as_alice.get(f"/api/v1/projects/{pid}").status_code == 200
    assert as_alice.get(f"/api/v1/projects/{pid}/exports").status_code == 200

    # 重复归档幂等，不重复写审计
    assert as_alice.post(f"/api/v1/projects/{pid}/archive").status_code == 200
    assert len(_audit_rows("project.archive", pid)) == 1

    r = as_alice.post(f"/api/v1/projects/{pid}/unarchive")
    assert r.status_code == 200
    assert len(_audit_rows("project.unarchive", pid)) == 1

    # 非成员（bob 换成另一个项目）不能归档
    other = _mk_project(as_alice, f"D13-PERM2-{uuid4().hex[:8]}")
    assert as_bob.post(f"/api/v1/projects/{other['id']}/archive").status_code == 403


# ---------------------------------------------------------------------------
# 删除权限 / 二次确认
# ---------------------------------------------------------------------------


def test_delete_confirm_name_mismatch(as_alice):
    project = _mk_project(as_alice, f"D13-CONFIRM-{uuid4().hex[:8]}")
    pid = project["id"]
    r = as_alice.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": "错误的名字"})
    assert r.status_code == 422, r.text
    assert r.json()["code"] == "CONFIRM_NAME_MISMATCH"
    assert _row_counts(pid)["project"] == 1


def test_delete_non_owner_and_non_member_forbidden(as_alice, as_bob, as_carol, as_admin):
    project = _mk_project(as_alice, f"D13-DELPERM-{uuid4().hex[:8]}")
    pid = project["id"]
    _add_member(pid, role="writer", user_id=USER_BOB)
    r = as_bob.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": project["name"]})
    assert r.status_code == 403
    assert _row_counts(pid)["project"] == 1

    # 项目 admin：归档/恢复允许，但物理删除必须精确 owner → 403
    admin_project = _mk_project(as_alice, f"D13-DELADMIN-{uuid4().hex[:8]}")
    admin_pid = admin_project["id"]
    _add_member(admin_pid, role="admin", user_id=USER_ADMIN)
    assert as_admin.post(f"/api/v1/projects/{admin_pid}/archive").status_code == 200
    assert as_admin.post(f"/api/v1/projects/{admin_pid}/unarchive").status_code == 200
    r = as_admin.request(
        "DELETE",
        f"/api/v1/projects/{admin_pid}",
        json={"confirm_name": admin_project["name"]},
    )
    assert r.status_code == 403, r.text
    assert r.json()["code"] == "FORBIDDEN"
    assert _row_counts(admin_pid)["project"] == 1
    # 对照：项目 owner（alice）可以硬删同一合成项目
    r = as_alice.request(
        "DELETE",
        f"/api/v1/projects/{admin_pid}",
        json={"confirm_name": admin_project["name"]},
    )
    assert r.status_code == 200, r.text
    assert _row_counts(admin_pid)["project"] == 0

    stranger_project = _mk_project(as_alice, f"D13-DELPERM2-{uuid4().hex[:8]}")
    r = as_bob.request(
        "DELETE",
        f"/api/v1/projects/{stranger_project['id']}",
        json={"confirm_name": stranger_project["name"]},
    )
    assert r.status_code == 403
    assert _row_counts(stranger_project["id"])["project"] == 1

    # 跨租户 403，且不泄露项目名
    r = as_carol.request(
        "DELETE",
        f"/api/v1/projects/{stranger_project['id']}",
        json={"confirm_name": stranger_project["name"]},
    )
    assert r.status_code == 403
    assert stranger_project["name"] not in r.text
    assert _row_counts(stranger_project["id"])["project"] == 1


# ---------------------------------------------------------------------------
# 完整级联删除
# ---------------------------------------------------------------------------


def test_delete_cascades_full_project_and_keeps_others(as_alice):
    data = _build_full_project(as_alice, f"D13-DELETE-{uuid4().hex[:8]}")
    pid = data["pid"]
    guard = _build_full_project(as_alice, f"D13-GUARD-{uuid4().hex[:8]}")
    guard_pid = guard["pid"]

    before = _row_counts(pid)
    assert before == {
        "project": 1,
        "memberships": 1,
        "lots": 1,
        "documents": 1,
        "requirements": 1,
        "facts": 1,
        "chapters": 2,
        "feedback": 2,
        "exports": 1,
        "packages": 1,
    }
    # 子表也真实存在
    db = SessionLocal()
    try:
        assert db.query(DocumentVersion).filter(DocumentVersion.document_id == UUID(data["document_id"])).count() == 2
        assert db.query(ParseRun).filter(ParseRun.id == UUID(data["run_id"])).count() == 1
        assert db.query(SourceBlock).filter(SourceBlock.id == UUID(data["block_id"])).count() == 1
        assert db.query(SourceBlockCorrection).filter(
            SourceBlockCorrection.block_id == UUID(data["block_id"])
        ).count() == 1
        assert db.query(DocumentApplicability).filter(
            DocumentApplicability.document_version_id.in_([UUID(v) for v in data["version_ids"]])
        ).count() == 2
        assert db.query(Confirmation).filter(
            Confirmation.object_revision_id.in_(
                [UUID(data["requirement_id"]), UUID(data["fact_id"])]
            )
        ).count() == 2
        assert db.query(ChapterRevision).filter(ChapterRevision.id == UUID(data["chapter_revision_id"])).count() == 1
        assert db.query(ChapterPlanHistory).filter(
            ChapterPlanHistory.chapter_id.in_([UUID(c) for c in data["chapter_ids"]])
        ).count() == 1
        export_job = db.query(ExportJob).filter(ExportJob.id == UUID(data["export_id"])).one()
        export_path = Path(export_job.file_path)
    finally:
        db.close()
    assert export_path.is_file()

    r = as_alice.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": data["project"]["name"]})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["deleted"] is True
    counts = body["counts"]
    for key in (
        "confirmations", "chapter_plan_history", "chapter_revisions", "chapters",
        "source_block_corrections", "fact_revisions", "requirement_revisions",
        "source_blocks", "parse_runs", "document_applicabilities", "document_versions",
        "documents", "export_jobs", "feedback_events", "deliverable_packages",
        "memberships", "lots",
    ):
        assert counts[key] >= 1, f"{key} 应删除至少 1 行，实际 {counts[key]}"
    assert counts["confirmations"] == 2
    assert counts["document_versions"] == 2
    assert counts["chapters"] == 2
    assert body["export_files_removed"] >= 1

    assert _row_counts(pid) == {
        "project": 0,
        "memberships": 0,
        "lots": 0,
        "documents": 0,
        "requirements": 0,
        "facts": 0,
        "chapters": 0,
        "feedback": 0,
        "exports": 0,
        "packages": 0,
    }
    db = SessionLocal()
    try:
        version_ids = [UUID(v) for v in data["version_ids"]]
        assert db.query(DocumentVersion).filter(DocumentVersion.id.in_(version_ids)).count() == 0
        assert db.query(ParseRun).filter(ParseRun.id == UUID(data["run_id"])).count() == 0
        assert db.query(SourceBlock).filter(SourceBlock.id == UUID(data["block_id"])).count() == 0
        assert db.query(SourceBlockCorrection).filter(
            SourceBlockCorrection.block_id == UUID(data["block_id"])
        ).count() == 0
        assert db.query(Confirmation).filter(
            Confirmation.object_revision_id.in_(
                [UUID(data["requirement_id"]), UUID(data["fact_id"])]
            )
        ).count() == 0
        assert db.query(ChapterRevision).filter(ChapterRevision.id == UUID(data["chapter_revision_id"])).count() == 0
        assert db.query(ChapterPlanHistory).filter(
            ChapterPlanHistory.chapter_id.in_([UUID(c) for c in data["chapter_ids"]])
        ).count() == 0
        # 审计保留
        audit_rows = db.query(AuditEvent).filter(
            AuditEvent.action == "project.delete", AuditEvent.object_id == UUID(pid)
        ).all()
        assert len(audit_rows) == 1
        assert audit_rows[0].detail["name"] == data["project"]["name"]
        assert audit_rows[0].detail["counts"]["documents"] == 1
    finally:
        db.close()
    assert not export_path.is_file()
    assert not export_path.parent.is_dir()

    # 其他项目完整保留（含其文档/章节/导出）
    assert _row_counts(guard_pid) == before
    db = SessionLocal()
    try:
        guard_job = db.query(ExportJob).filter(ExportJob.id == UUID(guard["export_id"])).one()
        assert Path(guard_job.file_path).is_file()
    finally:
        db.close()


def test_delete_rolls_back_and_never_half_deletes(as_alice, monkeypatch):
    data = _build_full_project(as_alice, f"D13-ROLLBACK-{uuid4().hex[:8]}")
    pid = data["pid"]
    before = _row_counts(pid)

    def _boom(*args, **kwargs):
        raise IntegrityError("audit insert", {}, Exception("injected fk failure"))

    monkeypatch.setattr(projects_router.audit, "record", _boom)
    r = as_alice.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": data["project"]["name"]})
    assert r.status_code == 409, r.text
    assert r.json()["code"] == "PROJECT_DELETE_BLOCKED"
    monkeypatch.undo()

    # 事务回滚：项目与所有子对象仍在，审计也未留下删除记录
    assert _row_counts(pid) == before
    db = SessionLocal()
    try:
        assert db.query(DocumentVersion).filter(
            DocumentVersion.id.in_([UUID(v) for v in data["version_ids"]])
        ).count() == 2
        assert db.query(ChapterRevision).filter(
            ChapterRevision.id == UUID(data["chapter_revision_id"])
        ).count() == 1
        assert db.query(ExportJob).filter(ExportJob.id == UUID(data["export_id"])).count() == 1
        assert db.query(AuditEvent).filter(
            AuditEvent.action == "project.delete", AuditEvent.object_id == UUID(pid)
        ).count() == 0
    finally:
        db.close()

    # 回滚后仍可正常删除（证明没有留下脏事务）
    r = as_alice.request("DELETE", f"/api/v1/projects/{pid}", json={"confirm_name": data["project"]["name"]})
    assert r.status_code == 200, r.text
    assert _row_counts(pid)["project"] == 0

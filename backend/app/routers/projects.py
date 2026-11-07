"""项目接口：创建/列表/详情/归档/恢复/物理删除（D1 + D13）。"""
import shutil
from datetime import datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import and_, func
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.models import (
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
    User,
)
from app.schemas import (
    LotCreate,
    LotOut,
    ProjectCreate,
    ProjectDeleteBody,
    ProjectListItemOut,
    ProjectOut,
)
from app.services import audit, docx_export
from app.services.access import get_project_or_404, require_project_access

router = APIRouter(tags=["projects"])


# ---------------------------------------------------------------------------
# 创建 / 列表 / 详情
# ---------------------------------------------------------------------------


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = Project(
        tenant_id=user.tenant_id,
        name=body.name,
        engineering_type=body.engineering_type,
        service_stage=body.service_stage,
        owner_id=user.id,
        deadline_at=body.deadline_at,
        summary=body.summary,
        status="active",
        updated_at=datetime.utcnow(),
        created_by=user.id,
    )
    db.add(project)
    db.flush()
    # 创建者自动成为 owner（D13 验收项）
    db.add(Membership(tenant_id=user.tenant_id, user_id=user.id, project_id=project.id, role="owner"))
    db.commit()
    db.refresh(project)
    return project


@router.get("/projects", response_model=list[ProjectListItemOut])
def list_projects(
    include_archived: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """当前用户的项目工作台列表。

    只返回 tenant 内、且当前用户有 membership 的项目；非成员项目不出现（不泄露名称）。
    默认排除 status=archived，include_archived=true 时一并返回并带 status。
    """
    query = (
        db.query(Project, Membership.role)
        .join(
            Membership,
            and_(Membership.project_id == Project.id, Membership.user_id == user.id),
        )
        .filter(Project.tenant_id == user.tenant_id)
    )
    if not include_archived:
        query = query.filter(Project.status == "active")
    rows = query.order_by(Project.updated_at.desc(), Project.created_at.desc()).all()
    if not rows:
        return []

    project_ids = [project.id for project, _role in rows]
    chapter_counts = dict(
        db.query(Chapter.project_id, func.count(Chapter.id))
        .filter(Chapter.project_id.in_(project_ids), Chapter.archived.is_(False))
        .group_by(Chapter.project_id)
        .all()
    )
    document_counts = dict(
        db.query(Document.project_id, func.count(Document.id))
        .filter(
            Document.project_id.in_(project_ids),
            Document.lifecycle_status != "deleted",
        )
        .group_by(Document.project_id)
        .all()
    )
    return [
        ProjectListItemOut(
            id=project.id,
            tenant_id=project.tenant_id,
            name=project.name,
            engineering_type=project.engineering_type,
            service_stage=project.service_stage,
            owner_id=project.owner_id,
            deadline_at=project.deadline_at,
            summary=project.summary,
            row_version=project.row_version,
            status=project.status,
            updated_at=project.updated_at,
            role=role,
            chapter_count=chapter_counts.get(project.id, 0),
            document_count=document_counts.get(project.id, 0),
        )
        for project, role in rows
    ]


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    return project


# ---------------------------------------------------------------------------
# 归档 / 恢复
# ---------------------------------------------------------------------------


def _set_project_status(
    db: Session,
    user: User,
    project: Project,
    status: str,
    action: str,
) -> Project:
    if project.status == status:
        return project
    previous = project.status
    project.status = status
    project.updated_at = datetime.utcnow()
    audit.record(
        db,
        user,
        action,
        "project",
        project.id,
        {"name": project.name, "previous_status": previous, "status": status},
    )
    db.commit()
    db.refresh(project)
    return project


@router.post("/projects/{project_id}/archive", response_model=ProjectOut)
def archive_project(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """归档：仅从列表隐藏，资料/要求/事实/章节/导出全部保留，可恢复。"""
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return _set_project_status(db, user, project, "archived", "project.archive")


@router.post("/projects/{project_id}/unarchive", response_model=ProjectOut)
def unarchive_project(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return _set_project_status(db, user, project, "active", "project.unarchive")


# ---------------------------------------------------------------------------
# 物理删除
# ---------------------------------------------------------------------------


def _cleanup_export_files(project_id: UUID, job_paths: list[str]) -> int:
    """删除项目导出目录与 export_jobs 指向的文件；只允许操作 export_root 内路径。"""
    root = docx_export.export_root().resolve()
    removed = 0
    project_dir = (root / str(project_id)).resolve()
    try:
        project_dir.relative_to(root)
    except ValueError:
        project_dir = None
    if project_dir is not None and project_dir.is_dir():
        try:
            files = [item for item in project_dir.rglob("*") if item.is_file()]
            shutil.rmtree(project_dir)
            removed += len(files)
        except OSError:
            # 目录/文件被占用时不虚报删除数量；数据库删除已提交，不回滚
            pass
    for raw in job_paths:
        try:
            path = Path(raw).resolve()
            path.relative_to(root)
        except (ValueError, OSError):
            continue
        try:
            if path.is_file():
                path.unlink()
                removed += 1
        except OSError:
            # 文件清理失败不回滚已提交的数据库删除；响应中给出计数即可
            continue
    return removed


@router.delete("/projects/{project_id}")
def delete_project(
    project_id: UUID,
    body: ProjectDeleteBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """物理删除项目（不可逆）。

    安全门槛：精确 owner 角色（admin 不可硬删）+ confirm_name 与项目名完全一致；
    全部删除在同一事务内，任一 FK/数据库错误回滚并返回 409 PROJECT_DELETE_BLOCKED，绝不半删。
    审计事件 project.delete 与删除同事务提交，但审计表本身不删。
    """
    project = get_project_or_404(db, user.tenant_id, project_id)
    membership = require_project_access(db, user, project.id, min_role="reviewer")
    # 任务书要求物理删除仅 owner：ROLE_LEVEL 中 admin 与 owner 同级，
    # 这里不能再走 min_role="owner"，必须精确校验 membership.role。
    if membership.role != "owner":
        raise err("FORBIDDEN", "只有项目负责人（owner）可以物理删除项目", 403)
    if body.confirm_name != project.name:
        raise err(
            "CONFIRM_NAME_MISMATCH",
            "项目名不一致，未执行删除；请输入完整项目名",
            422,
        )

    pid = project.id
    pname = project.name

    # 先收集子对象 ID：confirmations/source_block_corrections/parse_runs 等表没有 project_id
    requirement_ids = [
        row[0]
        for row in db.query(RequirementRevision.id)
        .filter(
            RequirementRevision.tenant_id == user.tenant_id,
            RequirementRevision.project_id == pid,
        )
        .all()
    ]
    fact_ids = [
        row[0]
        for row in db.query(FactRevision.id)
        .filter(FactRevision.tenant_id == user.tenant_id, FactRevision.project_id == pid)
        .all()
    ]
    chapter_ids = [
        row[0]
        for row in db.query(Chapter.id)
        .filter(Chapter.tenant_id == user.tenant_id, Chapter.project_id == pid)
        .all()
    ]
    document_ids = [
        row[0]
        for row in db.query(Document.id)
        .filter(Document.tenant_id == user.tenant_id, Document.project_id == pid)
        .all()
    ]
    version_ids = (
        [
            row[0]
            for row in db.query(DocumentVersion.id)
            .filter(
                DocumentVersion.tenant_id == user.tenant_id,
                DocumentVersion.document_id.in_(document_ids),
            )
            .all()
        ]
        if document_ids
        else []
    )
    block_ids = (
        [
            row[0]
            for row in db.query(SourceBlock.id)
            .filter(
                SourceBlock.tenant_id == user.tenant_id,
                SourceBlock.document_version_id.in_(version_ids),
            )
            .all()
        ]
        if version_ids
        else []
    )
    export_paths = [
        row[0]
        for row in db.query(ExportJob.file_path)
        .filter(ExportJob.tenant_id == user.tenant_id, ExportJob.project_id == pid)
        .all()
    ]

    counts: dict[str, int] = {}
    try:
        # 1. 确认记录（无 project_id，按要求/事实修订 ID 定位）
        revision_ids = requirement_ids + fact_ids
        counts["confirmations"] = (
            db.query(Confirmation)
            .filter(
                Confirmation.tenant_id == user.tenant_id,
                Confirmation.object_revision_id.in_(revision_ids),
            )
            .delete(synchronize_session=False)
            if revision_ids
            else 0
        )
        # 2. 目录重做历史 → 章节版本 → 章节（先解除自引用父节点）
        counts["chapter_plan_history"] = (
            db.query(ChapterPlanHistory)
            .filter(
                ChapterPlanHistory.tenant_id == user.tenant_id,
                ChapterPlanHistory.chapter_id.in_(chapter_ids),
            )
            .delete(synchronize_session=False)
            if chapter_ids
            else 0
        )
        counts["chapter_revisions"] = (
            db.query(ChapterRevision)
            .filter(
                ChapterRevision.tenant_id == user.tenant_id,
                ChapterRevision.chapter_id.in_(chapter_ids),
            )
            .delete(synchronize_session=False)
            if chapter_ids
            else 0
        )
        db.query(Chapter).filter(
            Chapter.tenant_id == user.tenant_id, Chapter.project_id == pid
        ).update({Chapter.parent_id: None}, synchronize_session=False)
        counts["chapters"] = db.query(Chapter).filter(
            Chapter.tenant_id == user.tenant_id, Chapter.project_id == pid
        ).delete(synchronize_session=False)
        # 3. 原文更正 → 事实/要求修订
        counts["source_block_corrections"] = (
            db.query(SourceBlockCorrection)
            .filter(
                SourceBlockCorrection.tenant_id == user.tenant_id,
                SourceBlockCorrection.block_id.in_(block_ids),
            )
            .delete(synchronize_session=False)
            if block_ids
            else 0
        )
        counts["fact_revisions"] = db.query(FactRevision).filter(
            FactRevision.tenant_id == user.tenant_id, FactRevision.project_id == pid
        ).delete(synchronize_session=False)
        counts["requirement_revisions"] = db.query(RequirementRevision).filter(
            RequirementRevision.tenant_id == user.tenant_id,
            RequirementRevision.project_id == pid,
        ).delete(synchronize_session=False)
        # 4. 原文块 → 解析记录 → 适用范围 → 版本（先解除 predecessor 自引用）→ 文档
        counts["source_blocks"] = (
            db.query(SourceBlock)
            .filter(
                SourceBlock.tenant_id == user.tenant_id,
                SourceBlock.document_version_id.in_(version_ids),
            )
            .delete(synchronize_session=False)
            if version_ids
            else 0
        )
        counts["parse_runs"] = (
            db.query(ParseRun)
            .filter(
                ParseRun.tenant_id == user.tenant_id,
                ParseRun.document_version_id.in_(version_ids),
            )
            .delete(synchronize_session=False)
            if version_ids
            else 0
        )
        counts["document_applicabilities"] = (
            db.query(DocumentApplicability)
            .filter(
                DocumentApplicability.tenant_id == user.tenant_id,
                DocumentApplicability.document_version_id.in_(version_ids),
            )
            .delete(synchronize_session=False)
            if version_ids
            else 0
        )
        if document_ids:
            db.query(DocumentVersion).filter(
                DocumentVersion.tenant_id == user.tenant_id,
                DocumentVersion.document_id.in_(document_ids),
            ).update({DocumentVersion.predecessor_id: None}, synchronize_session=False)
        counts["document_versions"] = (
            db.query(DocumentVersion)
            .filter(
                DocumentVersion.tenant_id == user.tenant_id,
                DocumentVersion.document_id.in_(document_ids),
            )
            .delete(synchronize_session=False)
            if document_ids
            else 0
        )
        counts["documents"] = db.query(Document).filter(
            Document.tenant_id == user.tenant_id, Document.project_id == pid
        ).delete(synchronize_session=False)
        # 5. 导出记录 → 反馈 → 成果包 → 成员 → 标段 → 项目
        counts["export_jobs"] = db.query(ExportJob).filter(
            ExportJob.tenant_id == user.tenant_id, ExportJob.project_id == pid
        ).delete(synchronize_session=False)
        counts["feedback_events"] = db.query(FeedbackEvent).filter(
            FeedbackEvent.tenant_id == user.tenant_id, FeedbackEvent.project_id == pid
        ).delete(synchronize_session=False)
        # D16 新增的项目级数据也要进级联，否则项目删除被 FK 挡住（409 回滚）
        from app.models import ConsistencyReport, DocumentBlueprint

        counts["consistency_reports"] = db.query(ConsistencyReport).filter(
            ConsistencyReport.tenant_id == user.tenant_id, ConsistencyReport.project_id == pid
        ).delete(synchronize_session=False)
        counts["document_blueprints"] = db.query(DocumentBlueprint).filter(
            DocumentBlueprint.tenant_id == user.tenant_id, DocumentBlueprint.project_id == pid
        ).delete(synchronize_session=False)
        counts["deliverable_packages"] = db.query(DeliverablePackage).filter(
            DeliverablePackage.tenant_id == user.tenant_id,
            DeliverablePackage.project_id == pid,
        ).delete(synchronize_session=False)
        counts["memberships"] = db.query(Membership).filter(
            Membership.tenant_id == user.tenant_id, Membership.project_id == pid
        ).delete(synchronize_session=False)
        counts["lots"] = db.query(Lot).filter(
            Lot.tenant_id == user.tenant_id, Lot.project_id == pid
        ).delete(synchronize_session=False)
        db.query(Project).filter(
            Project.tenant_id == user.tenant_id, Project.id == pid
        ).delete(synchronize_session=False)
        counts["projects"] = 1

        audit.record(
            db,
            user,
            "project.delete",
            "project",
            pid,
            {
                "name": pname,
                "counts": counts,
                "export_files": len(export_paths),
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise err(
            "PROJECT_DELETE_BLOCKED",
            "项目仍存在未清理的关联数据，删除已回滚，未发生半删",
            409,
            {"reason": "FOREIGN_KEY_OR_CONSTRAINT"},
        )
    except SQLAlchemyError:
        db.rollback()
        raise err(
            "PROJECT_DELETE_BLOCKED",
            "删除过程中数据库报错，已回滚，未发生半删",
            409,
            {"reason": "DB_ERROR"},
        )
    except Exception:
        # 非数据库异常（例如审计写入失败）同样回滚，交由统一错误处理
        db.rollback()
        raise

    export_files_removed = _cleanup_export_files(pid, export_paths)
    return {
        "deleted": True,
        "project_id": str(pid),
        "counts": counts,
        "export_files_removed": export_files_removed,
    }


# ---------------------------------------------------------------------------
# 标段（沿用 D1，不改逻辑）
# ---------------------------------------------------------------------------


@router.post("/projects/{project_id}/lots", response_model=LotOut, status_code=201)
def create_lot(
    project_id: UUID,
    body: LotCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    dup = (
        db.query(Lot)
        .filter(
            Lot.tenant_id == user.tenant_id,
            Lot.project_id == project.id,
            Lot.code == body.code,
        )
        .first()
    )
    if dup is not None:
        raise err("LOT_CODE_CONFLICT", f"标段编号 {body.code} 已存在", 409)
    lot = Lot(
        tenant_id=user.tenant_id,
        project_id=project.id,
        code=body.code,
        name=body.name,
        created_by=user.id,
    )
    db.add(lot)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise err("LOT_CODE_CONFLICT", f"标段编号 {body.code} 已存在", 409)
    db.refresh(lot)
    return lot

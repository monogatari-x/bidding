"""核心业务模型（D1 子集：组织/项目/标段/成果包/文档骨架）。

约定（对应《页面与字段清单》§3）：
- 所有业务行含 id/tenant_id/created_at/created_by；
- 可编辑聚合含 row_version（乐观锁）；
- 跨项目关联用 (tenant_id, xxx_id) 复合外键，数据库层即可拒绝跨项目/跨租户挂接。
"""
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def _pk() -> Mapped[UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid4)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    created_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)


class Tenant(TimestampMixin, Base):
    __tablename__ = "tenants"
    id: Mapped[UUID] = _pk()
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active")


class User(TimestampMixin, Base):
    __tablename__ = "users"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    account: Mapped[str] = mapped_column(String(100))
    display_name: Mapped[str] = mapped_column(String(100))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (
        UniqueConstraint("tenant_id", "account", name="uq_user_tenant_account"),
        UniqueConstraint("tenant_id", "id", name="uq_user_tenant_id"),
    )


class Project(TimestampMixin, Base):
    __tablename__ = "projects"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    name: Mapped[str] = mapped_column(String(200))
    # river/reservoir/irrigation/water_supply/other
    engineering_type: Mapped[str] = mapped_column(String(30))
    service_stage: Mapped[str] = mapped_column(String(100))
    owner_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # D13：active / archived；归档只从列表隐藏，数据与详情/导出仍保留
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow
    )
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_project_tenant_id"),
        CheckConstraint("status IN ('active','archived')", name="ck_project_status"),
    )


class Membership(Base):
    """项目成员与角色：admin/owner/writer/reviewer。server_scope 由此计算。"""

    __tablename__ = "memberships"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    user_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    role: Mapped[str] = mapped_column(String(20))
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "user_id"], ["users.tenant_id", "users.id"]),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("user_id", "project_id", name="uq_membership_user_project"),
        CheckConstraint("role IN ('admin','owner','writer','reviewer')", name="ck_membership_role"),
    )


class Lot(TimestampMixin, Base):
    __tablename__ = "lots"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    code: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default="active")
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("tenant_id", "project_id", "code", name="uq_lot_project_code"),
        # 供成果包/适用范围做三列外键，使"标段属于同项目"在数据库层成立
        UniqueConstraint("tenant_id", "project_id", "id", name="uq_lot_tenant_project_id"),
    )


class DeliverablePackage(TimestampMixin, Base):
    """成果包。POC 固定 kind=technical_design、coverage_mode=selected_chapters。"""

    __tablename__ = "deliverable_packages"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    lot_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    kind: Mapped[str] = mapped_column(String(40), default="technical_design")
    coverage_mode: Mapped[str] = mapped_column(String(40), default="selected_chapters")
    # D5 建 Chapter 表后强校验归属；D1 仅存列表占位
    selected_chapter_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    template_version_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        # 三列外键：lot 必须属于同一 project，跨项目挂接直接被数据库拒绝
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "lot_id"],
            ["lots.tenant_id", "lots.project_id", "lots.id"],
        ),
        CheckConstraint("kind = 'technical_design'", name="ck_package_kind_poc"),
        CheckConstraint("coverage_mode = 'selected_chapters'", name="ck_package_coverage_poc"),
    )


class Document(TimestampMixin, Base):
    __tablename__ = "documents"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    # tender/addendum/base/reference/standard/corporate
    role: Mapped[str] = mapped_column(String(20))
    title: Mapped[str] = mapped_column(String(300))
    # public/redacted_allowed/local_only/unclassified；unclassified 不得外发
    classification: Mapped[str] = mapped_column(String(30))
    lifecycle_status: Mapped[str] = mapped_column(String(20), default="active")
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        CheckConstraint(
            "role IN ('tender','addendum','base','reference','standard','corporate')",
            name="ck_document_role",
        ),
        CheckConstraint(
            "classification IN ('public','redacted_allowed','local_only','unclassified')",
            name="ck_document_classification",
        ),
        UniqueConstraint("tenant_id", "id", name="uq_document_tenant_id"),
    )


class DocumentVersion(TimestampMixin, Base):
    """原件版本：不可变；sha256 服务端计算；object_key 由服务端分配。"""

    __tablename__ = "document_versions"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    document_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    predecessor_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    original_filename: Mapped[str] = mapped_column(String(500))
    object_key: Mapped[str] = mapped_column(String(500))
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime: Mapped[str] = mapped_column(String(100))
    affected_document_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_id"], ["documents.tenant_id", "documents.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "predecessor_id"],
            ["document_versions.tenant_id", "document_versions.id"],
        ),
        UniqueConstraint("document_id", "revision", name="uq_docver_document_revision"),
        UniqueConstraint("tenant_id", "id", name="uq_docver_tenant_id"),
    )


class ParseRun(TimestampMixin, Base):
    """解析运行记录：页覆盖台账（total = parsed + failed + blank）。"""

    __tablename__ = "parse_runs"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    parser_id: Mapped[str] = mapped_column(String(60))
    parser_version: Mapped[str] = mapped_column(String(40))
    config_hash: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(20))  # queued/running/needs_review/succeeded/failed
    total_pages: Mapped[int] = mapped_column(Integer, default=0)
    parsed_pages: Mapped[int] = mapped_column(Integer, default=0)
    failed_pages: Mapped[int] = mapped_column(Integer, default=0)
    blank_pages: Mapped[int] = mapped_column(Integer, default=0)
    review_page_nos: Mapped[list | None] = mapped_column(JSON, nullable=True)
    errors: Mapped[list | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_version_id"],
            ["document_versions.tenant_id", "document_versions.id"],
        ),
        UniqueConstraint("tenant_id", "id", name="uq_parse_run_tenant_id"),
    )


class SourceBlock(TimestampMixin, Base):
    """原文块。D3 起步为页级块（block_type=page，text=整页文字层），块级细分后续版本引入。"""

    __tablename__ = "source_blocks"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    parse_run_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    page_no: Mapped[int] = mapped_column(Integer, nullable=False)
    printed_page: Mapped[str | None] = mapped_column(String(40), nullable=True)
    bbox: Mapped[list | None] = mapped_column(JSON, nullable=True)
    block_type: Mapped[str] = mapped_column(String(20), default="page")
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # D 包：OCR 结构化输出（ocr-worker）。text 恒为权威引用文本（线性化），
    # 与下游 quote 校验同口径；markdown/html/blocks 为辅助视图，供人复核与后续消费。
    markdown: Mapped[str | None] = mapped_column(Text, nullable=True)
    html_tables: Mapped[dict | None] = mapped_column(JSON, nullable=True)   # {table_1: '<table>…</table>'}
    blocks_json: Mapped[list | None] = mapped_column(JSON, nullable=True)   # 版面块（bbox/table cells/crop_ref/review）
    content_sha256: Mapped[str] = mapped_column(String(64))
    extraction_quality: Mapped[str] = mapped_column(String(20), default="textlayer")
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "parse_run_id"], ["parse_runs.tenant_id", "parse_runs.id"]
        ),
        ForeignKeyConstraint(
            ["tenant_id", "document_version_id"],
            ["document_versions.tenant_id", "document_versions.id"],
        ),
        UniqueConstraint("document_version_id", "page_no", "block_type", name="uq_block_page"),
    )


class SourceBlockCorrection(TimestampMixin, Base):
    """原文页文本更正历史（D6）。

    一次保存一行；SourceBlock.text 永远是“当前生效文本”，本表保留改前/改后与操作人，
    用于追溯“谁在什么时候把哪一页原文改成了什么”。
    """

    __tablename__ = "source_block_corrections"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    block_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    old_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    new_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    old_quality: Mapped[str | None] = mapped_column(String(20), nullable=True)
    actor_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class ProcessingTask(TimestampMixin, Base):
    """Durable OCR/extraction progress; unique active key prevents double starts."""
    __tablename__ = 'processing_tasks'
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    document_version_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default='queued')
    active_key: Mapped[str | None] = mapped_column(String(180), unique=True, nullable=True)
    input_hash: Mapped[str] = mapped_column(String(64), default='')
    progress: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)


class RequirementRevision(TimestampMixin, Base):
    """招标要求（修订表）。status=candidate/confirmed/rejected/superseded。"""

    __tablename__ = "requirement_revisions"
    id: Mapped[UUID] = _pk()
    logical_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    scope_type: Mapped[str] = mapped_column(String(20), default="project_common")
    lot_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    # eligibility/rejection/scoring/service/deliverable/schedule/format/personnel/other
    category: Mapped[str] = mapped_column(String(20))
    quote: Mapped[str] = mapped_column(Text, nullable=False)  # 原文，逐字
    interpretation: Mapped[str | None] = mapped_column(Text, nullable=True)
    mandatory: Mapped[bool] = mapped_column(Boolean, default=False)
    is_disqualifying: Mapped[bool] = mapped_column(Boolean, default=False)
    score: Mapped[str | None] = mapped_column(String(20), nullable=True)  # Decimal 以字符串存
    source_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)  # SourceBlock 修订 ID 列表
    status: Mapped[str] = mapped_column(String(20), default="candidate")
    confirmation_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    # 来源页文本被人工更正后置真；不改 status 枚举，P03 显示“原文已修改，需复核”
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("logical_id", "revision", name="uq_requirement_logical_rev"),
        CheckConstraint(
            "category IN ('eligibility','rejection','scoring','service','deliverable',"
            "'schedule','format','personnel','other')",
            name="ck_requirement_category",
        ),
        CheckConstraint("status IN ('candidate','confirmed','rejected','superseded')", name="ck_requirement_status"),
    )


class FactRevision(TimestampMixin, Base):
    """项目事实（修订表）。来源事实与拟方法/承诺分列，不因模型输出自动批准。"""

    __tablename__ = "fact_revisions"
    id: Mapped[UUID] = _pk()
    logical_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    # project_common / lot_specific；common 时 lot_id 必须为空，specific 时必须有值（DB 约束）
    scope_type: Mapped[str] = mapped_column(String(20), default="project_common")
    lot_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    key: Mapped[str] = mapped_column(String(80), nullable=False)
    object_label: Mapped[str] = mapped_column(String(200), nullable=False)
    # decimal/integer/text/date/duration；decimal 以字符串存，避免浮点误差
    value_type: Mapped[str] = mapped_column(String(20), nullable=False)
    value: Mapped[str | None] = mapped_column(String(500), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(50), nullable=True)
    conditions: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # D9：重新识别事实时保留其原文依据（逐字，可为空以兼容 D4 旧数据）
    quote: Mapped[str | None] = mapped_column(Text, nullable=True)
    # source_fact/proposed_method/approved_commitment/calculation_result
    claim_type: Mapped[str] = mapped_column(String(30), default="source_fact")
    source_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)  # SourceBlock ID 列表
    status: Mapped[str] = mapped_column(String(20), default="candidate")
    confirmation_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    # 来源页文本被人工更正后置真；不改 status 枚举
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "lot_id"],
            ["lots.tenant_id", "lots.project_id", "lots.id"],
        ),
        UniqueConstraint("logical_id", "revision", name="uq_fact_logical_rev"),
        CheckConstraint(
            "scope_type IN ('project_common','lot_specific')", name="ck_fact_scope_type"
        ),
        CheckConstraint(
            "(scope_type = 'project_common' AND lot_id IS NULL) OR "
            "(scope_type = 'lot_specific' AND lot_id IS NOT NULL)",
            name="ck_fact_scope_lot",
        ),
        CheckConstraint(
            "value_type IN ('decimal','integer','text','date','duration')",
            name="ck_fact_value_type",
        ),
        CheckConstraint(
            "claim_type IN ('source_fact','proposed_method','approved_commitment','calculation_result')",
            name="ck_fact_claim_type",
        ),
        # D17：扩展冲突/缺口状态（F04/F05）；旧库由 db._ensure_columns 迁移约束
        CheckConstraint(
            "status IN ('candidate','confirmed','conflict','gap','rejected','superseded')",
            name="ck_fact_status",
        ),
    )


class Confirmation(Base):
    """人工确认记录：actor 由服务端身份写入。"""

    __tablename__ = "confirmations"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    object_revision_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    decision: Mapped[str] = mapped_column(String(20))  # confirm/reject
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    decided_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    evidence_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (CheckConstraint("decision IN ('confirm','reject')", name="ck_confirmation_decision"),)


class AuditEvent(TimestampMixin, Base):
    """审计事件（POC 最小实现）：删除/批量确认等破坏性操作留痕。

    只记录"谁在什么时候对什么做了什么"，detail 存数量、引用计数等结构化信息。
    """

    __tablename__ = "audit_events"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    actor_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    # document.soft_delete / document.hard_delete / parse_run.delete /
    # requirement.batch_confirm / fact.batch_confirm
    action: Mapped[str] = mapped_column(String(60), nullable=False)
    object_type: Mapped[str] = mapped_column(String(40), nullable=False)
    object_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)


class Chapter(TimestampMixin, Base):
    """技术标目录节点（D8/P04）。POC 只做 3 个一级代表章节，level 预留 1-3 层。"""

    __tablename__ = "chapters"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    parent_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    level: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    order_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    objective: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 本章响应的 RequirementRevision.id 列表（JSON；服务端校验必须属于同项目）
    requirement_revision_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    owner_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    target_length: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    # D9：重新生成目录时旧草稿目录不物理删除（正文版本必须保留），改为归档不再展示
    archived: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # D11：目录来源（评标办法 2.2.4(2) 第X项 / 投标文件格式 第X项 / 参考历史方案结构）
    source: Mapped[str | None] = mapped_column(String(300), nullable=True)
    # D11：招标结构键（scoring:1 / format:6 / scoring:1:sub:2），用于覆盖率映射
    section_key: Mapped[str | None] = mapped_column(String(80), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        # 三列自引用外键：父章节必须属于同一租户同一项目，跨项目挂接被数据库拒绝
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "parent_id"],
            ["chapters.tenant_id", "chapters.project_id", "chapters.id"],
        ),
        UniqueConstraint("tenant_id", "project_id", "id", name="uq_chapter_tenant_project_id"),
        UniqueConstraint("tenant_id", "id", name="uq_chapter_tenant_id"),
        UniqueConstraint(
            "tenant_id", "project_id", "parent_id", "order_no", name="uq_chapter_order"
        ),
        CheckConstraint("level BETWEEN 1 AND 3", name="ck_chapter_level"),
        CheckConstraint("status IN ('draft','confirmed','frozen')", name="ck_chapter_status"),
    )


class ChapterRevision(TimestampMixin, Base):
    """章节版本（D8/P05）：只增不改，新版本永远 revision+1。

    input_snapshot（InputSnapshot 最小实现）:
      requirement_revision_ids / fact_revision_ids / source_block_ids / model /
      prompt_hash / schema_version / scope_hash / skill_versions
    """

    __tablename__ = "chapter_revisions"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    chapter_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    base_revision: Mapped[int | None] = mapped_column(Integer, nullable=True)
    content_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    input_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str] = mapped_column(String(100), default="")
    prompt_version: Mapped[str] = mapped_column(String(40), default="")
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    source_state: Mapped[str] = mapped_column(String(20), default="none", nullable=False)
    issues: Mapped[list | None] = mapped_column(JSON, nullable=True)
    open_questions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # D9：目录被“按意见重做本章目录”调整后，旧正文需复核（不删正文、不改内容）
    needs_recheck: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    # D16：生成正文前先产出的本章子大纲（内部骨架，不新建 Chapter 记录）
    sub_outline: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "chapter_id"], ["chapters.tenant_id", "chapters.id"]),
        UniqueConstraint("chapter_id", "revision", name="uq_chapter_revision"),
        UniqueConstraint("tenant_id", "id", name="uq_chapter_revision_tenant_id"),
        CheckConstraint(
            "status IN ('draft','needs_review','approved')", name="ck_chapter_revision_status"
        ),
        CheckConstraint(
            "source_state IN ('none','has_sources','needs_check','checked')",
            name="ck_chapter_revision_source_state",
        ),
    )


class ChapterPlanHistory(TimestampMixin, Base):
    """D9：按意见重做本章目录的版本留痕（只记录元数据新旧值，不覆盖正文）。"""

    __tablename__ = "chapter_plan_history"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    chapter_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    old_values: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    new_values: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    instruction: Mapped[str] = mapped_column(Text, nullable=False, default="")
    actor_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "chapter_id"], ["chapters.tenant_id", "chapters.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_chapter_plan_history_tenant_id"),
    )


class ExportJob(TimestampMixin, Base):
    """D10：Word 导出任务/产物（最小实现）。

    每次导出生成一个新文件，file_path 以 export id 命名，绝不覆盖旧文件；
    coverage_manifest 保存本次覆盖范围（章节/评分项/引用），供 P06 与审计复核。
    """

    __tablename__ = "export_jobs"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    # review_draft（审阅草稿）/ reviewed_sample（已审样稿；POC 暂未实现）
    mode: Mapped[str] = mapped_column(String(20), nullable=False, default="review_draft")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="succeeded")
    file_name: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    file_path: Mapped[str] = mapped_column(String(500), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    coverage_manifest: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # D17：导出快照（各章 revision id/号 + 问题单 hash），保证正文与问题单同源
    snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        CheckConstraint("mode IN ('review_draft','reviewed_sample')", name="ck_export_mode"),
        CheckConstraint("status IN ('succeeded','failed')", name="ck_export_status"),
    )


class FeedbackEvent(TimestampMixin, Base):
    """D14：用户操作反馈（学习数据，与审计分离）。

    反馈用于归纳可复用的 skill 候选规则：要求/事实确认与驳回、重新识别、
    目录重做、段落/整章重写等。before/after 只存结构化元数据，不在这里复制全文。
    """

    __tablename__ = "feedback_events"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    # requirement/fact/outline/chapter_block/issue/export
    object_type: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    object_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    # confirm/reject/reextract/replan/rewrite/dismiss/edit
    action: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    before_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    skill_version: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    actor_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]
        ),
        CheckConstraint(
            "object_type IN ('requirement','fact','outline','chapter_block','issue','export')",
            name="ck_feedback_object_type",
        ),
        CheckConstraint(
            "action IN ('confirm','reject','reextract','replan','rewrite','dismiss','edit')",
            name="ck_feedback_action",
        ),
    )


class SkillVersion(Base):
    """D14：专业包版本。文件是当前生效内容，本表记录版本、哈希与启停状态。"""

    __tablename__ = "skill_versions"
    id: Mapped[UUID] = _pk()
    skill_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    version: Mapped[str] = mapped_column(String(40), nullable=False)
    # active / retired
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    files_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    change_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_candidate_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("skill_name", "version", name="uq_skill_version"),
        CheckConstraint("status IN ('active','retired')", name="ck_skill_version_status"),
    )


class SkillCandidate(Base):
    """D14：由反馈归纳出的候选规则；draft 不生效，必须人工审批。"""

    __tablename__ = "skill_candidates"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    skill_name: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    base_version: Mapped[str] = mapped_column(String(40), nullable=False)
    # rule / prompt / terminology / example
    type: Mapped[str] = mapped_column(String(20), nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    diff_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_feedback_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # draft / approved / rejected
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="draft")
    reviewer_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        CheckConstraint(
            "type IN ('rule','prompt','terminology','example')",
            name="ck_skill_candidate_type",
        ),
        CheckConstraint(
            "status IN ('draft','approved','rejected')",
            name="ck_skill_candidate_status",
        ),
    )


class DocumentBlueprint(TimestampMixin, Base):
    """D16：全篇蓝图（一次会话级规划，供各章生成时统一消费）。

    一个项目多版本，任何时刻最多一个 status=active；版本只增不改（可原地修订文本，
    修订留审计）。blueprint_json 结构见 services/blueprint.py。
    """

    __tablename__ = "document_blueprints"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    blueprint_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft", nullable=False)
    instruction: Mapped[str | None] = mapped_column(Text, nullable=True)
    model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("project_id", "version", name="uq_blueprint_project_version"),
        UniqueConstraint("tenant_id", "id", name="uq_blueprint_tenant_id"),
        CheckConstraint("status IN ('draft','active')", name="ck_blueprint_status"),
    )


class ConsistencyReport(TimestampMixin, Base):
    """D16：全篇一致性终审结果（跨章重复/术语/多主题/可选 LLM 建议）。"""

    __tablename__ = "consistency_reports"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    issues: Mapped[list | None] = mapped_column(JSON, nullable=True)
    summary: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    use_llm: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    model: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_consistency_report_tenant_id"),
    )


class DocumentApplicability(Base):
    """资料适用范围：一行一个获准标段；project_common 时 lot_id 为空。"""

    __tablename__ = "document_applicabilities"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    document_version_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    lot_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    confirmed_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "document_version_id"],
            ["document_versions.tenant_id", "document_versions.id"],
        ),
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        ForeignKeyConstraint(
            ["tenant_id", "project_id", "lot_id"],
            ["lots.tenant_id", "lots.project_id", "lots.id"],
        ),
    )


class ExpertPerson(TimestampMixin, Base):
    """机构共享人员档案。历史任职与当前可用性分别保存。"""
    __tablename__ = "expert_persons"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("tenants.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    organization: Mapped[str | None] = mapped_column(String(300), nullable=True)
    specialties: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    education: Mapped[str | None] = mapped_column(String(200), nullable=True)
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    certificates: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    experience_years: Mapped[int | None] = mapped_column(Integer, nullable=True)
    experience_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    skills: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    attributes: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    sources: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    conflicts: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    verification_status: Mapped[str] = mapped_column(String(20), default="candidate", nullable=False)
    availability: Mapped[str] = mapped_column(String(20), default="unknown", nullable=False)
    availability_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    identity_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    import_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    row_version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow)
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_expert_person_tenant_id"),
        UniqueConstraint("tenant_id", "import_key", name="uq_expert_person_import"),
        UniqueConstraint("tenant_id", "identity_hash", name="uq_expert_person_identity"),
        CheckConstraint("verification_status IN ('candidate','verified','disputed')", name="ck_expert_person_verification"),
        CheckConstraint("availability IN ('unknown','available','unavailable')", name="ck_expert_person_availability"),
        CheckConstraint("experience_years IS NULL OR (experience_years >= 0 AND experience_years <= 100)", name="ck_expert_person_experience"),
    )


class PublicSource(TimestampMixin, Base):
    """D19：公开资料候选事实（工程概况区域背景取证）。

    约定：
    - 网上取得的资料一律 status='candidate'，**绝不自动 confirmed**；
    - 同一 tenant+project+url 幂等（唯一约束），重复取证只更新摘录/时间，不改状态；
    - confirm/reject 只能人工执行（owner），confirm 必须在人工核对页面后调用。
    """

    __tablename__ = "public_sources"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    chapter_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    domain: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    org: Mapped[str | None] = mapped_column(String(300), nullable=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    published_date: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # 统计年份（如 2023），与发布日期分开保存，正文标注口径需要
    stat_year: Mapped[str | None] = mapped_column(String(20), nullable=True)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    excerpt: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="candidate")
    confirmed_by: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "project_id"], ["projects.tenant_id", "projects.id"]),
        UniqueConstraint("tenant_id", "project_id", "url", name="uq_public_source_project_url"),
        CheckConstraint(
            "status IN ('candidate','confirmed','rejected')", name="ck_public_source_status"
        ),
    )


class PublicSourceEvidence(Base):
    """公开资料的内容版本与证据块关联；标题相同不能替代来源关系。"""

    __tablename__ = "public_source_evidence"
    id: Mapped[UUID] = _pk()
    source_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("public_sources.id"), nullable=False, index=True)
    block_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("source_blocks.id"), nullable=False, index=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (UniqueConstraint("source_id", "block_id", "content_sha256", name="uq_public_source_evidence"),)


class ToolCallLog(TimestampMixin, Base):
    """D19：模型侧工具调用审计（只读检索工具的每次实际执行一行）。"""

    __tablename__ = "tool_call_logs"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True, index=True)
    chapter_id: Mapped[UUID | None] = mapped_column(Uuid, nullable=True)
    name: Mapped[str] = mapped_column(String(60), nullable=False)
    input_summary: Mapped[str] = mapped_column(String(600), nullable=False, default="")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ok")
    result_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    elapsed_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str | None] = mapped_column(String(200), nullable=True)
    __table_args__ = (
        CheckConstraint(
            "status IN ('ok','error','budget_exhausted')", name="ck_tool_call_status"
        ),
    )


class PersonnelAssignment(TimestampMixin, Base):
    """来源方案中的历史岗位，不依赖项目删除后仍保留的人员资料。"""

    __tablename__ = "personnel_assignments"
    id: Mapped[UUID] = _pk()
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    person_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    project_name: Mapped[str] = mapped_column(String(300), nullable=False)
    role: Mapped[str] = mapped_column(String(200), nullable=False)
    specialty: Mapped[str | None] = mapped_column(String(200), nullable=True)
    source_refs: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    import_key: Mapped[str] = mapped_column(String(64), nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "person_id"], ["expert_persons.tenant_id", "expert_persons.id"]),
        UniqueConstraint("tenant_id", "import_key", name="uq_personnel_assignment_import"),
    )

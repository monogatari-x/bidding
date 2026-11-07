"""API 请求/响应模型。JSON 一律 snake_case；日期 ISO8601 带时区；UUID 字符串传输。"""
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- 项目 ----
class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    engineering_type: str = Field(pattern="^(river|reservoir|irrigation|water_supply|other)$")
    service_stage: str = Field(min_length=1, max_length=100)
    deadline_at: datetime | None = None
    summary: str | None = Field(default=None, max_length=5000)


class ProjectOut(ORMModel):
    id: UUID
    tenant_id: UUID
    name: str
    engineering_type: str
    service_stage: str
    owner_id: UUID
    deadline_at: datetime | None
    summary: str | None
    row_version: int
    status: str = "active"
    updated_at: datetime | None = None


class ProjectListItemOut(ProjectOut):
    """D13：项目工作台列表项。只对当前用户的成员项目返回。"""

    role: str
    chapter_count: int = 0
    document_count: int = 0


class ProjectDeleteBody(BaseModel):
    confirm_name: str




# ---- 标段 ----
class LotCreate(BaseModel):
    code: str = Field(min_length=1, max_length=50)
    name: str = Field(min_length=1, max_length=200)


class LotOut(ORMModel):
    id: UUID
    project_id: UUID
    code: str
    name: str
    status: str
    row_version: int


# ---- 成果包 ----
class PackageCreate(BaseModel):
    kind: str = Field(default="technical_design", pattern="^technical_design$")
    coverage_mode: str = Field(default="selected_chapters", pattern="^selected_chapters$")
    template_version_id: UUID | None = None


class PackageOut(ORMModel):
    id: UUID
    project_id: UUID
    lot_id: UUID
    kind: str
    coverage_mode: str
    selected_chapter_ids: list[UUID] | None
    template_version_id: UUID | None
    status: str
    row_version: int


# ---- 成员 ----
class MembershipOut(ORMModel):
    user_id: UUID
    project_id: UUID
    role: str


# ---- 文档与解析（D2）----
class ParseRunOut(ORMModel):
    id: UUID
    document_version_id: UUID
    parser_id: str
    parser_version: str
    status: str
    total_pages: int
    parsed_pages: int
    failed_pages: int
    blank_pages: int
    review_page_nos: list[int] | None
    errors: list[dict] | None


class DocumentVersionOut(ORMModel):
    id: UUID
    document_id: UUID
    revision: int
    predecessor_id: UUID | None
    original_filename: str
    sha256: str
    size_bytes: int
    mime: str
    created_at: datetime | None = None


class DocumentOut(BaseModel):
    id: UUID
    project_id: UUID
    role: str
    title: str
    classification: str
    lifecycle_status: str
    latest_version: DocumentVersionOut | None = None
    versions: list[DocumentVersionOut] = []  # D4：完整版本链（新→旧）
    scope: str = ""
    lot_ids: list[str] = []

    @classmethod
    def from_document(cls, doc, version, scope: str, lot_ids: list[str], versions=None) -> "DocumentOut":
        return cls(
            id=doc.id,
            project_id=doc.project_id,
            role=doc.role,
            title=doc.title,
            classification=doc.classification,
            lifecycle_status=doc.lifecycle_status,
            latest_version=DocumentVersionOut.model_validate(version) if version else None,
            versions=[DocumentVersionOut.model_validate(v) for v in (versions or [])],
            scope=scope,
            lot_ids=lot_ids,
        )


class DocumentVersionDetailOut(BaseModel):
    version: DocumentVersionOut
    document: DocumentOut
    parse_runs: list[ParseRunOut]

    @classmethod
    def from_version(cls, version, doc, runs) -> "DocumentVersionDetailOut":
        return cls(
            version=DocumentVersionOut.model_validate(version),
            document=DocumentOut.from_document(doc, version, "", []),
            parse_runs=[ParseRunOut.model_validate(r) for r in runs],
        )

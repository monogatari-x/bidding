"""P04 目录与响应 / P05 章节编写 API（D8，D9 扩展）。

D9 新增：
- 真实技术标目录规划（8~15 个一级章节，6~20 校验 + 评分项覆盖矩阵）；
- 手工新增 / 删除 / 排序章节；
- 要求级/事实级/目录级/段落级“按意见重新生成”，一律新建版本、写审计、不自动确认。
"""
from uuid import UUID
from datetime import date

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.llm import LLMError
from app.models import Chapter, ChapterRevision, Project, User
from app.services import chapter_generation as cg
from app.services import chapter_revision_ops as ops
from app.services import outline_plan
from app.services import tender_structure
from app.services.access import get_project_or_404, require_project_access
from app.services import generation_jobs

router = APIRouter(tags=["chapters"])


class StandardsSearchBody(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    standard_number: str = Field(default='', max_length=100)
    limit: int = Field(default=3, ge=1, le=5)


@router.post('/projects/{project_id}/standards/search')
def search_project_standards(project_id: UUID, body: StandardsSearchBody,
                            db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id)
    from app.services.standards_lookup import gateway
    from app.services.standards_gateway import StandardsGatewayError
    try:
        return gateway().search(body.query, standard_number=body.standard_number, limit=body.limit)
    except (ValueError, StandardsGatewayError) as exc:
        raise err('STANDARDS_LOOKUP_UNAVAILABLE', str(exc), 502)


@router.get('/projects/{project_id}/standards/files/{file_id}/clauses/{seg_id}')
def get_project_standard_clause(project_id: UUID, file_id: int, seg_id: int,
                                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id)
    from app.services.standards_lookup import gateway
    from app.services.standards_gateway import StandardsGatewayError
    try:
        return gateway().get_clause(file_id, seg_id)
    except (ValueError, StandardsGatewayError) as exc:
        raise err('STANDARDS_LOOKUP_UNAVAILABLE', str(exc), 502)


class OutlineGenerateBody(BaseModel):
    # 兼容 D8：chapter_count=3 走“快速演示”；其他值拒绝。不传则走真实目录规划。
    chapter_count: int | None = None
    demo: bool = False


class OutlineConfirmBody(BaseModel):
    chapter_ids: list[UUID] = []


class OutlineRegenerateBody(BaseModel):
    # D15：修改意见用于调整章节取舍/命名/结构（如“合并质量和进度章节”）
    instruction: str | None = None


class ChapterPatchBody(BaseModel):
    title: str | None = None
    objective: str | None = None
    target_length: int | None = None
    requirement_revision_ids: list[UUID] | None = None
    order_no: int | None = None


class ChapterCreateBody(BaseModel):
    title: str
    objective: str | None = None
    target_length: int | None = None
    requirement_revision_ids: list[UUID] = []
    parent_id: UUID | None = None
    order_no: int | None = None


class ChapterGenerateBody(BaseModel):
    instruction: str | None = None
    as_of: date | None = None


class GenerateAllBody(BaseModel):
    # 不传 = 生成全部一级章节；传 = 只生成指定的一级章节（P05 用它逐章显示进度/重试）
    chapter_ids: list[UUID] | None = None
    instruction: str | None = None


class ReplanBody(BaseModel):
    instruction: str | None = None


class BlockRegenerateBody(BaseModel):
    instruction: str | None = None


class RevisionEditBody(BaseModel):
    content_json: dict
    base_revision: int


def _raise_llm(exc: LLMError):
    raise err(
        exc.code,
        str(exc),
        502,
        {"llm_status": exc.status} if exc.status is not None else {},
    )


def _get_chapter(db: Session, user: User, chapter_id: UUID) -> Chapter:
    # 不按 tenant 过滤：跨租户/非成员由 require_project_access 统一返回 403，避免泄露存在性
    chapter = db.query(Chapter).filter(Chapter.id == chapter_id).first()
    if chapter is None:
        raise err("NOT_FOUND", "章节不存在", 404)
    return chapter


def _get_revision(db: Session, user: User, revision_id: UUID) -> tuple[ChapterRevision, Chapter]:
    revision = db.query(ChapterRevision).filter(ChapterRevision.id == revision_id).first()
    if revision is None:
        raise err("NOT_FOUND", "章节版本不存在", 404)
    chapter = _get_chapter(db, user, revision.chapter_id)
    return revision, chapter


@router.post("/projects/{project_id}/outline:generate", response_model=None)
def generate_outline(
    project_id: UUID,
    body: OutlineGenerateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    demo = bool(body.demo) if body else False
    if body is not None and body.chapter_count is not None:
        if body.chapter_count == outline_plan.DEMO_CHAPTERS:
            demo = True
        else:
            raise err(
                "CHAPTER_COUNT_FIXED",
                "正式目录由模型按评分项规划（6~20 章）；仅“快速演示”固定 3 章",
                422,
            )
    try:
        return outline_plan.generate_outline(db, user, project, demo=demo)
    except LLMError as exc:
        _raise_llm(exc)


@router.post("/projects/{project_id}/outline:regenerate", response_model=None)
def regenerate_outline(
    project_id: UUID,
    body: OutlineRegenerateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """D15：整目录按意见重新生成。

    已确认目录返回 409 OUTLINE_CONFIRMED（需先 outline:unconfirm）；
    旧草稿章节归档（正文版本保留并标记“目录已变更，需复核”），写审计
    outline.regenerate。等价于 outline:generate + instruction。
    """
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    try:
        return outline_plan.generate_outline(
            db,
            user,
            project,
            instruction=body.instruction if body else None,
            action="outline.regenerate",
        )
    except LLMError as exc:
        _raise_llm(exc)


@router.post("/projects/{project_id}/outline:unconfirm", response_model=None)
def unconfirm_outline(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """D15：解除整份目录确认（仅 owner）；只把 confirmed 章节改回 draft。"""
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return outline_plan.unconfirm_outline(db, user, project)


@router.get("/projects/{project_id}/chapters", response_model=None)
def list_chapters(
    project_id: UUID,
    with_coverage: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    chapters = cg.list_chapters(db, project.id)
    if with_coverage:
        return {
            "chapters": chapters,
            "coverage": outline_plan.compute_coverage(db, project.id),
        }
    return chapters


@router.get("/projects/{project_id}/chapters/coverage", response_model=None)
def project_coverage(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    return outline_plan.compute_coverage(db, project.id)


@router.get("/projects/{project_id}/structure", response_model=None)
def project_structure(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """D11：返回招标文件结构（评标办法评分项 + 投标文件格式章节 + 来源页）。

    只读；识别不到时返回空数组与 warnings，由目录生成回退。
    """
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="reviewer")
    return tender_structure.extract_tender_structure(db, project.id)


@router.post("/projects/{project_id}/chapters:generate-all", response_model=None)
def generate_all_chapters(
    project_id: UUID,
    body: GenerateAllBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """D11：按 order_no 顺序生成全部一级章节正文（含二级小节）。

    逐章提交，单章失败不阻断其他章节；不自动确认；旧版本保留。
    """
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="writer")
    try:
        return cg.generate_all_chapters(
            db,
            user,
            project,
            chapter_ids=body.chapter_ids if body else None,
            instruction=body.instruction if body else None,
        )
    except LLMError as exc:
        _raise_llm(exc)


class GenerationJobBody(BaseModel):
    chapter_ids: list[UUID] | None = None
    instruction: str | None = Field(default=None, max_length=4000)
    request_key: str = Field(min_length=1, max_length=80)


@router.post('/projects/{project_id}/generation-jobs', response_model=None, status_code=202)
def submit_generation_job(project_id: UUID, body: GenerationJobBody,
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    project = get_project_or_404(db, user.tenant_id, project_id)
    return generation_jobs.submit(db, user, project, body.chapter_ids, body.instruction, body.request_key)


@router.get('/projects/{project_id}/generation-jobs/latest', response_model=None)
def latest_generation_job(project_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_or_404(db, user.tenant_id, project_id)
    return generation_jobs.get_latest(db, user, project_id)


@router.get('/projects/{project_id}/generation-jobs/{job_id}', response_model=None)
def generation_job_status(project_id: UUID, job_id: UUID,
                          user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    get_project_or_404(db, user.tenant_id, project_id)
    return generation_jobs.get_job(db, user, project_id, job_id)


@router.post("/projects/{project_id}/chapters", response_model=None, status_code=201)
def create_chapter(
    project_id: UUID,
    body: ChapterCreateBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    chapter = outline_plan.create_chapter_manual(db, user, project, body)
    return cg.serialize_chapter(db, chapter)


@router.post("/projects/{project_id}/outline:confirm", response_model=None)
def confirm_outline(
    project_id: UUID,
    body: OutlineConfirmBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = get_project_or_404(db, user.tenant_id, project_id)
    require_project_access(db, user, project.id, min_role="owner")
    return cg.confirm_outline(db, user, project, body.chapter_ids)


@router.get("/chapters/{chapter_id}", response_model=None)
def get_chapter(
    chapter_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="reviewer")
    return cg.serialize_chapter(db, chapter)


@router.patch("/chapters/{chapter_id}", response_model=None)
def patch_chapter(
    chapter_id: UUID,
    body: ChapterPatchBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="owner")
    chapter = cg.update_chapter(db, user, chapter, body)
    return cg.serialize_chapter(db, chapter)


@router.delete("/chapters/{chapter_id}", response_model=None)
def delete_chapter(
    chapter_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="owner")
    return outline_plan.delete_chapter(db, user, chapter)


@router.post("/chapters/{chapter_id}/replan", response_model=None)
def replan_chapter(
    chapter_id: UUID,
    body: ReplanBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="owner")
    try:
        return ops.replan_chapter(db, user, chapter, body.instruction)
    except LLMError as exc:
        _raise_llm(exc)


@router.post("/chapters/{chapter_id}/generate", response_model=None)
def generate_chapter(
    chapter_id: UUID,
    body: ChapterGenerateBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="writer")
    try:
        return cg.generate_chapter(
            db, user, chapter, instruction=body.instruction if body else None,
            as_of=body.as_of.isoformat() if body and body.as_of else None,
        )
    except LLMError as exc:
        _raise_llm(exc)


@router.get("/chapters/{chapter_id}/revisions", response_model=None)
def list_revisions(
    chapter_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    chapter = _get_chapter(db, user, chapter_id)
    require_project_access(db, user, chapter.project_id, min_role="reviewer")
    rows = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id == chapter.id)
        .order_by(ChapterRevision.revision.desc())
        .all()
    )
    return [cg.serialize_revision(r, include_content=False) for r in rows]


@router.get("/chapter-revisions/{revision_id}", response_model=None)
def get_revision(
    revision_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revision, chapter = _get_revision(db, user, revision_id)
    require_project_access(db, user, chapter.project_id, min_role="reviewer")
    return cg.serialize_revision(revision)


@router.get("/chapter-revisions/{revision_id}/evidence", response_model=None)
def get_revision_evidence(
    revision_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revision, chapter = _get_revision(db, user, revision_id)
    require_project_access(db, user, chapter.project_id, min_role="reviewer")
    return cg.revision_evidence(db, chapter, revision)


@router.get('/chapter-revisions/{revision_id}/assets/{block_id}.png', response_model=None)
def get_method_asset(revision_id: UUID, block_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    revision, chapter = _get_revision(db, user, revision_id)
    require_project_access(db, user, chapter.project_id, min_role='reviewer')
    block = next((b for b in (revision.content_json or {}).get('blocks', []) if b.get('id') == block_id), None)
    if not block or block.get('type') != 'diagram':
        raise err('ASSET_NOT_FOUND', '本版本未包含该图示', 404)
    from app.services.method_asset_render import render_diagram
    picture = render_diagram(block)
    if picture is None:
        raise err('ASSET_RENDER_UNAVAILABLE', '服务端缺少中文字体，暂时无法渲染图示，请联系管理员配置字体', 503)
    return Response(picture.getvalue(), media_type='image/png', headers={'Cache-Control':'private, no-store'})


@router.patch("/chapter-revisions/{revision_id}", response_model=None)
def edit_revision(
    revision_id: UUID,
    body: RevisionEditBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revision, chapter = _get_revision(db, user, revision_id)
    require_project_access(db, user, chapter.project_id, min_role="writer")
    new_rev = cg.edit_revision(db, user, revision, body)
    return cg.serialize_revision(new_rev)


@router.post(
    "/chapter-revisions/{revision_id}/blocks/{block_id}/regenerate", response_model=None
)
def regenerate_block(
    revision_id: UUID,
    block_id: str,
    body: BlockRegenerateBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    revision, chapter = _get_revision(db, user, revision_id)
    require_project_access(db, user, chapter.project_id, min_role="writer")
    try:
        return ops.regenerate_block(db, user, revision, chapter, block_id, body.instruction)
    except LLMError as exc:
        _raise_llm(exc)

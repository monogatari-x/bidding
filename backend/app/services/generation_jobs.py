"""Project-authorized durable chapter jobs; HTTP requests only submit or poll."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event, Thread
from uuid import UUID, uuid4
import logging

from sqlalchemy import JSON, DateTime, ForeignKeyConstraint, Index, String, Uuid, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column
from app.db import Base, SessionLocal
from app.models import Chapter, ChapterRevision, Project, User
from app.errors import err
from app.services import audit, document_policy, skills
from app.services.access import require_project_access

logger = logging.getLogger(__name__)
POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='chapter-generation')
ACTIVE = ('queued', 'running')
now = lambda: datetime.now(timezone.utc)


class GenerationJob(Base):
    __tablename__ = 'chapter_generation_jobs'
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    tenant_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    project_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    actor_id: Mapped[UUID] = mapped_column(Uuid, nullable=False)
    request_key: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default='queued')
    request: Mapped[dict] = mapped_column(JSON, nullable=False)
    progress: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    results: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        ForeignKeyConstraint(['tenant_id', 'project_id'], ['projects.tenant_id', 'projects.id']),
        Index('uq_generation_job_request', 'project_id', 'request_key', unique=True),
        Index('uq_generation_job_active', 'project_id', unique=True,
              postgresql_where=text("status IN ('queued','running')"),
              sqlite_where=text("status IN ('queued','running')")),
    )


def serialize(job):
    return {'id': str(job.id), 'project_id': str(job.project_id), 'status': job.status,
            'progress': job.progress, 'chapters': job.results,
            'total': len(job.request['chapter_ids']), 'skill': job.request['skill'],
            'created_at': job.created_at.isoformat(), 'updated_at': job.updated_at.isoformat()}


def failure(exc):
    detail = getattr(exc, 'detail', None)
    if isinstance(detail, dict):
        return {'error_code': detail.get('code', type(exc).__name__),
                'error': detail.get('message', '生成失败'), 'error_details': detail.get('details', {})}
    return {'error_code': getattr(exc, 'code', type(exc).__name__), 'error': str(exc)[:1000]}


def revision_result(chapter, revision):
    from app.services import chapter_generation as cg
    r = cg.serialize_revision(revision) if isinstance(revision, ChapterRevision) else revision
    policy = (r.get('input_snapshot') or {}).get('document_policy') or {}
    bounds = policy.get('length_bounds') or document_policy.length_bounds(chapter)
    pending = (r.get('input_snapshot') or {}).get('business_materials', {}).get('status') == 'needs_materials'
    blockers = [i for i in r.get('issues') or [] if i.get('severity') == 'blocker' and i.get('status') != 'verified']
    return {'chapter_id': str(chapter.id), 'title': chapter.title, 'order_no': chapter.order_no,
            'status': 'succeeded', 'revision_id': r['id'], 'revision': r['revision'],
            'acceptance': 'needs_materials' if pending else 'needs_review' if blockers else 'draft_ready',
            'word_count': r.get('word_count'), 'citation_count': r.get('citation_count', 0),
            'fact_ref_count': r.get('fact_ref_count', 0), 'issue_count': len(r.get('issues') or []),
            'open_question_count': len(r.get('open_questions') or []),
            'input_tokens': r.get('input_tokens', 0), 'output_tokens': r.get('output_tokens', 0),
            'target_length': policy.get('target_length', chapter.target_length), 'length_bounds': bounds,
            'length_ok': bounds[0] <= r.get('word_count', 0) <= bounds[1], 'error': None,
            'error_code': None, 'warnings': [],
            'skill_version': (r.get('input_snapshot') or {}).get('skill_versions', {}).get('water_design_v1')}


def recover_interrupted(db):
    """Single application process startup: preserve committed versions; never rerun."""
    for job in db.query(GenerationJob).filter(GenerationJob.status.in_(ACTIVE)).all():
        _interrupt(db, job)
    db.commit()


def _interrupt(db, job):
    seen = {r['chapter_id'] for r in job.results}
    for cid in job.request['chapter_ids']:
        if cid in seen:
            continue
        chapter = db.get(Chapter, UUID(cid))
        revisions = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == UUID(cid)).all()
        saved = next((r for r in revisions if (r.input_snapshot or {}).get('generation_job_id') == str(job.id)), None)
        if saved and chapter:
            job.results = [*job.results, revision_result(chapter, saved)]
    job.status = 'interrupted'
    job.progress = {**job.progress, 'stage': 'interrupted',
                    'message': '服务重启或任务执行中断；已保存正文保留，请核对后重试未完成章节。'}
    job.updated_at = now()


def get_latest(db, user, project_id):
    require_project_access(db, user, project_id)
    job = db.query(GenerationJob).filter(GenerationJob.project_id == project_id,
        GenerationJob.tenant_id == user.tenant_id).order_by(GenerationJob.created_at.desc()).first()
    if job and job.status == 'running':
        updated = job.updated_at.replace(tzinfo=timezone.utc) if job.updated_at.tzinfo is None else job.updated_at
        if (now() - updated).total_seconds() > 120:
            _interrupt(db, job); db.commit()
    return serialize(job) if job else None


def get_job(db, user, project_id, job_id):
    require_project_access(db, user, project_id)
    job = db.get(GenerationJob, job_id)
    if not job or job.project_id != project_id or job.tenant_id != user.tenant_id:
        raise err('FORBIDDEN', '无权访问该生成任务。', 403)
    return serialize(job)


def submit(db, user, project, chapter_ids, instruction, request_key):
    require_project_access(db, user, project.id, min_role='writer')
    if not request_key or len(request_key) > 80:
        raise err('REQUEST_KEY_REQUIRED', '请提供本次操作标识，避免重复生成。', 422)
    previous = db.query(GenerationJob).filter_by(project_id=project.id, request_key=request_key).first()
    if previous:
        return serialize(previous)
    active = db.query(GenerationJob).filter(GenerationJob.project_id == project.id, GenerationJob.status.in_(ACTIVE)).first()
    if active:
        return serialize(active)  # resume monitoring; never launch a duplicate paid operation
    roots = db.query(Chapter).filter(Chapter.project_id == project.id, Chapter.archived.is_(False),
        Chapter.level == 1, Chapter.parent_id.is_(None)).order_by(Chapter.order_no, Chapter.created_at).all()
    if not roots:
        raise err('NO_OUTLINE', '项目还没有一级章节，请先生成目录。', 409)
    if chapter_ids is not None:
        wanted = {str(x) for x in chapter_ids}
        if not wanted or wanted - {str(c.id) for c in roots}:
            raise err('CHAPTER_NOT_LEVEL1', '请选择本项目未归档的一级章节。', 422)
        roots = [c for c in roots if str(c.id) in wanted]
    skill, error = skills.try_load_skill(engineering_type=project.engineering_type)
    if not skill:
        raise err('SKILL_UNAVAILABLE', error or '专业包不可用', 422)
    missing = [c.title for c in roots if document_policy.kind(c.title, c.section_key) != 'form'
        and skill['manifest'].get('require_chapter_guidance')
        and not skills.select_chapter_guidance(c.title, skill=skill, section_key=c.section_key)]
    if missing:
        raise err('SKILL_GUIDANCE_UNRESOLVED', '部分章节尚未匹配专业指引，未启动生成。', 422,
                  {'chapters': missing, 'skill_version': skill['version'], 'skill_hash': skill['content_hash']})
    job = GenerationJob(tenant_id=user.tenant_id, project_id=project.id, actor_id=user.id,
        request_key=request_key, status='queued', progress={'stage': 'queued', 'completed': 0}, results=[],
        request={'chapter_ids': [str(c.id) for c in roots], 'instruction': instruction,
                 'skill': {'version': skill['version'], 'content_hash': skill['content_hash']}})
    db.add(job)
    try:
        db.flush(); audit.record(db, user, 'chapter_generation.submit', 'project', project.id, {'job_id': str(job.id)})
        db.commit()
    except IntegrityError:
        db.rollback()
        active = db.query(GenerationJob).filter(GenerationJob.project_id == project.id, GenerationJob.status.in_(ACTIVE)).first()
        if active:
            return serialize(active)
        raise
    POOL.submit(run, job.id)
    return serialize(job)


def _update(job_id, progress=None):
    with SessionLocal() as db:
        job = db.get(GenerationJob, job_id)
        if job and job.status in ACTIVE:
            if progress is not None:
                job.progress = {**job.progress, **progress}
            job.updated_at = now(); db.commit()


def run(job_id):
    from app.services import chapter_generation as cg, generation_runtime as runtime
    stop = Event()
    def heartbeat():
        while not stop.wait(15):
            try: _update(job_id)
            except Exception: logger.exception('Generation heartbeat failed job=%s', job_id)
    thread = Thread(target=heartbeat, daemon=True)
    try:
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if not job or job.status != 'queued': return
            job.status = 'running'; job.updated_at = now(); db.commit(); thread.start()
            ids = list(job.request['chapter_ids'])
            for index, cid in enumerate(ids):
                actor = db.get(User, job.actor_id); project = db.get(Project, job.project_id)
                chapter = db.get(Chapter, UUID(cid))
                base = {'chapter_id': cid, 'title': chapter.title if chapter else '',
                        'order_no': chapter.order_no if chapter else index + 1}
                started = now()
                _update(job_id, {**base, 'stage': 'preparing', 'completed': index,
                                'chapter_started_at': started.isoformat(), 'message': '', 'purpose': '',
                                'section_title': '', 'block_ids': [], 'section': None})
                try:
                    if not actor or not actor.enabled: raise err('FORBIDDEN', '账号已停用。', 403)
                    require_project_access(db, actor, project.id, min_role='writer')
                    if not chapter or chapter.archived or chapter.status == 'frozen':
                        raise err('CHAPTER_UNAVAILABLE', '章节已归档或冻结，未执行生成。', 409)
                    if document_policy.kind(chapter.title, chapter.section_key) == 'form':
                        item = {**base, 'status': 'skipped', 'error': None,
                                'message': '格式文书请填写原始表单，不生成说明性正文。'}
                    else:
                        current, _ = skills.try_load_skill(engineering_type=project.engineering_type)
                        if not current or current['content_hash'] != job.request['skill']['content_hash']:
                            raise err('SKILL_CHANGED', '生成期间专业包已更新，请按新版本重试剩余章节。', 409)
                        with runtime.scope(lambda p: _update(job_id, p), job_id=str(job_id)):
                            result = cg.generate_chapter(db, actor, chapter, instruction=job.request.get('instruction'))
                        item = revision_result(chapter, result['revision'])
                        item['warnings'] = result.get('warnings', [])
                except Exception as exc:
                    db.rollback(); item = {**base, 'status': 'failed', **failure(exc)}
                    logger.exception('Generation job=%s chapter=%s failed', job_id, cid)
                db.refresh(job)
                job.results = [*job.results, {**item, 'elapsed_seconds': (now() - started).total_seconds()}]
                job.progress = {**job.progress, 'completed': index + 1}; job.updated_at = now(); db.commit()
            job.status = 'completed'
            job.progress = {**job.progress, 'stage': 'completed', 'completed': len(ids)}
            job.updated_at = now(); db.commit()
    except Exception:
        logger.exception('Generation job runner failed job=%s', job_id)
        with SessionLocal() as db:
            job = db.get(GenerationJob, job_id)
            if job and job.status in ACTIVE: _interrupt(db, job); db.commit()
    finally:
        stop.set()

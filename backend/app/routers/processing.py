from uuid import UUID
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.models import ProcessingTask, DocumentVersion, Document, User
from app.services.access import require_project_access
from app.services import processing

router = APIRouter(tags=['processing'])


@router.post('/processing-tasks/{task_id}/resolve')
def resolve(task_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task = db.query(ProcessingTask).filter(ProcessingTask.id == task_id, ProcessingTask.tenant_id == user.tenant_id).with_for_update().first()
    if not task:
        raise err('FORBIDDEN', '无权访问该任务', 403)
    require_project_access(db, user, task.project_id, min_role='writer')
    if task.status != 'unknown' or processing.owner_alive(task.progress or {}):
        raise err('PROCESSING_UNRESOLVED', '尚不能确认旧处理进程已停止，不能重复启动。', 409)
    task.status = 'failed'; task.active_key = None
    processing.audit.record(db, user, 'processing.resolve_interrupted', 'processing_task', task.id, {})
    db.commit()
    return processing.serialize(task)


@router.get('/projects/{project_id}/processing-tasks')
def tasks(project_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_project_access(db, user, project_id)
    rows = db.query(ProcessingTask).filter(ProcessingTask.project_id == project_id,
        ProcessingTask.tenant_id == user.tenant_id).order_by(ProcessingTask.created_at.desc()).limit(20).all()
    return [processing.serialize(t) for t in rows]


@router.post('/projects/{project_id}/extract', status_code=202)
def extract(project_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    task, started = processing.enqueue(db, user, project_id, 'extraction')
    if started:
        processing.POOL.submit(processing.run, task.id)
    return {**processing.serialize(task), 'started': started}


@router.post('/document-versions/{version_id}/ocr-task', status_code=202)
def ocr(version_id: UUID, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    version = db.query(DocumentVersion).filter(DocumentVersion.id == version_id, DocumentVersion.tenant_id == user.tenant_id).first()
    doc = db.get(Document, version.document_id) if version else None
    if not doc:
        raise err('FORBIDDEN', '无权访问该资料', 403)
    task, started = processing.enqueue(db, user, doc.project_id, 'ocr', version_id)
    if started:
        processing.POOL.submit(processing.run, task.id)
    return {**processing.serialize(task), 'started': started}

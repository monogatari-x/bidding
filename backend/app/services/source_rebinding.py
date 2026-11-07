"""Explicit source-ID repair between byte-identical documents; preserves historical revisions."""
from uuid import UUID

from sqlalchemy import func, inspect

from app.models import (Chapter, ChapterRevision, Document, DocumentVersion,
                        FactRevision, RequirementRevision, SourceBlock)
from app.services import audit
from app.services.access import require_project_access, get_project_or_404


def validate_mapping(db, project, mapping):
    """No title/page heuristics: same tenant, project, file hash AND exact block text/hash."""
    checked = {}
    for old_id, new_id in mapping.items():
        pair = []
        for sid in (old_id, new_id):
            row = (db.query(SourceBlock, DocumentVersion, Document)
                   .join(DocumentVersion, SourceBlock.document_version_id == DocumentVersion.id)
                   .join(Document, DocumentVersion.document_id == Document.id)
                   .filter(SourceBlock.id == UUID(str(sid))).one_or_none())
            if not row or row[2].project_id != project.id or row[2].tenant_id != project.tenant_id:
                raise ValueError('Rebinding source is missing or outside project/tenant')
            pair.append(row)
        (old, ov, od), (new, nv, nd) = pair
        if nd.lifecycle_status != 'active' or nd.classification not in ('public', 'redacted_allowed'):
            raise ValueError('Replacement source is not active and allowed for model use')
        if od.role != nd.role or ov.sha256 != nv.sha256 or old.text != new.text or old.content_sha256 != new.content_sha256:
            raise ValueError('Replacement file/block is not exactly equivalent')
        if old.page_no != new.page_no or old.block_type != new.block_type:
            raise ValueError('Replacement source position differs')
        if old.id == new.id:
            raise ValueError('Replacement must identify a different source block')
        checked[str(old.id)] = str(new.id)
    return checked


def _clone(db, cls, old, mapping, user):
    values = {c.key: getattr(old, c.key) for c in inspect(old).mapper.column_attrs
              if c.key not in ('id', 'created_at', 'created_by')}
    latest = db.query(func.max(cls.revision)).filter(cls.logical_id == old.logical_id).scalar()
    values.update(revision=(latest or 0) + 1,
                  source_ids=[mapping.get(str(s), str(s)) for s in old.source_ids or []],
                  # New source binding is not a new human confirmation.
                  status='candidate' if old.status == 'confirmed' else old.status,
                  confirmation_id=None, needs_recheck=True, created_by=user.id)
    new = cls(**values)
    db.add(new)
    db.flush()
    old.status = 'superseded'
    return new


def rebind_sources(db, user, project_id, mapping):
    """Caller controls transaction/backup. Idempotent once current rows use replacement IDs."""
    require_project_access(db, user, project_id, min_role='writer')
    project = get_project_or_404(db, user.tenant_id, project_id)
    # Serialize with other repairs against this project.
    db.query(type(project)).filter_by(id=project.id).with_for_update().one()
    checked = validate_mapping(db, project, mapping)
    replacements = {'facts': {}, 'requirements': {}}
    old_reference_ids = set()
    for cls, kind in ((FactRevision, 'facts'), (RequirementRevision, 'requirements')):
        rows = db.query(cls).filter(cls.project_id == project.id,
                                    cls.status.in_(('candidate', 'confirmed', 'conflict'))).all()
        latest = {}
        for row in rows:
            if row.logical_id not in latest or row.revision > latest[row.logical_id].revision:
                latest[row.logical_id] = row
        for old in latest.values():
            if set(map(str, old.source_ids or [])).intersection(checked):
                new = _clone(db, cls, old, checked, user)
                replacements[kind][str(old.id)] = str(new.id)
                old_reference_ids.add(str(old.id))
    changed_chapters = []
    for chapter in db.query(Chapter).filter_by(project_id=project.id, archived=False):
        ids = chapter.requirement_revision_ids or []
        new_ids = [replacements['requirements'].get(str(x), str(x)) for x in ids]
        if new_ids != ids:
            chapter.requirement_revision_ids = new_ids
            changed_chapters.append(str(chapter.id))
    invalidated = []
    if old_reference_ids:
        revisions = (db.query(ChapterRevision).join(Chapter, Chapter.id == ChapterRevision.chapter_id)
                     .filter(Chapter.project_id == project.id).all())
        for revision in revisions:
            snapshot = revision.input_snapshot or {}
            used = set(map(str, snapshot.get('fact_revision_ids', []) + snapshot.get('requirement_revision_ids', [])))
            if used.intersection(old_reference_ids):
                revision.needs_recheck = True
                revision.source_state = 'needs_check'
                if revision.status == 'approved':
                    revision.status = 'needs_review'
                invalidated.append(str(revision.id))
    result = {'mapping': checked, 'new_revisions': replacements,
              'changed_chapters': changed_chapters, 'marked_needs_recheck': invalidated,
              'confirmation_policy': 'new bindings are candidates (conflicts retained); no automatic human confirmation'}
    if any(replacements.values()):
        audit.record(db, user, 'sources.rebind_identical', 'project', project.id, result)
    db.flush()
    return result

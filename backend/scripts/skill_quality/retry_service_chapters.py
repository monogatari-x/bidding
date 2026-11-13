"""Authorized production retry of two empty failed chapters, using normal generation."""
from uuid import UUID
from pathlib import Path
import hashlib
import json
import time
import traceback
from app.main import create_app
create_app()
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, User
from app.services import chapter_generation as cg, skills
from app.services.access import require_project_access

OUT = Path('/app/backend/releases/20261111-skill162-165329')
PROJECT = UUID('81e06bd6-9fb5-49ec-b06e-c7d6e85719d7')
TARGETS = [UUID('e0891461-c3d7-452e-9e5a-8dc8dac4ca19'), UUID('50276c82-5614-4e6f-8efa-14b4a1d43621')]
report = {'project_id': str(PROJECT), 'results': []}
emit = lambda x: print(json.dumps(x, ensure_ascii=False), flush=True)
def digest(db):
    rows = db.query(ChapterRevision).filter(ChapterRevision.chapter_id.notin_(TARGETS)).order_by(ChapterRevision.id).all()
    data = [(str(r.id), r.content_json, r.input_snapshot) for r in rows]
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()

with SessionLocal() as db:
    assert skills.load_skill()['version'] == '1.6.2'
    actor = db.get(User, UUID('99224adf-8fb4-51eb-ad9a-09c8e47fcb99'))
    assert actor and actor.enabled
    require_project_access(db, actor, PROJECT, min_role='writer')
    report['other_revisions_before'] = digest(db)
    for chapter_id in TARGETS:
        chapter = db.get(Chapter, chapter_id)
        assert chapter and chapter.project_id == PROJECT and not chapter.archived and chapter.status == 'draft'
        existing = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter.id).count()
        if existing:
            report['results'].append({'chapter_id': str(chapter_id), 'title': chapter.title, 'skipped_existing': existing})
            continue
        started = time.monotonic()
        emit({'event': 'generation_started', 'chapter_id': str(chapter_id), 'title': chapter.title})
        try:
            result = cg.generate_chapter(db, actor, chapter)
            r = result['revision']; s = r['input_snapshot']
            item = {'chapter_id': str(chapter_id), 'title': chapter.title, 'revision_id': r['id'],
                    'revision': r['revision'], 'status': r['status'], 'word_count': r['word_count'],
                    'skill_versions': s.get('skill_versions'), 'skill_hash': s.get('skill_content_hash'),
                    'guidance': s.get('skill_guidance'), 'policy': s.get('document_policy'),
                    'model': r['model'], 'issues': r['issues'], 'open_questions': r['open_questions'],
                    'warnings': result.get('warnings'), 'usage': result.get('usage'),
                    'elapsed_seconds': round(time.monotonic() - started, 1)}
            (OUT / ('chapter-' + str(chapter_id) + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
        except Exception as exc:
            db.rollback()
            item = {'chapter_id': str(chapter_id), 'title': chapter.title, 'error': str(exc),
                    'detail': getattr(exc, 'detail', None), 'traceback': traceback.format_exc(),
                    'elapsed_seconds': round(time.monotonic() - started, 1)}
        report['results'].append(item)
        emit({'event': 'generation_finished', **item})
        (OUT / 'retry-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    report['other_revisions_after'] = digest(db)
    report['other_revisions_unchanged'] = report['other_revisions_after'] == report['other_revisions_before']
    (OUT / 'retry-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), 'utf-8')
    emit({'event': 'retry_complete', 'other_revisions_unchanged': report['other_revisions_unchanged']})

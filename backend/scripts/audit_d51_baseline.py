"""Read-only reconciliation of D43-D50 handoff; preserve evidence before new validation."""
from pathlib import Path
from uuid import UUID
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, ExportJob, SkillVersion, AuditEvent
from app.services import chapter_generation as cg, skills

OUT = Path('var/quality/s2-implementation-2026-10-29/d51-review')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')


def main():
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    OUT.mkdir(exist_ok=True)
    skill = skills.load_skill()
    record = {'root': {'version': skill['version'], 'hash': skill['content_hash'],
                       'cards': list(skill['chapters'])}, 'candidates': {}, 'chapters': []}
    for n in range(33, 40):
        version = f'1.5.{n}'
        candidate = skills.load_skill(root=OUT.parent/f'candidate-{version}')
        meta = json.loads((OUT.parent/f'candidate-{version}.json').read_text('utf-8'))
        record['candidates'][version] = {'hash': candidate['content_hash'],
                                        'metadata_matches': candidate['content_hash'] == meta['content_hash']}
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        record['active_rows'] = [skills.serialize_version(r) for r in db.query(SkillVersion)
                                 .filter_by(status='active').all()]
        record['adoption_audits'] = [{'action': r.action, 'detail': r.detail}
                                    for r in db.query(AuditEvent).filter(
                                        AuditEvent.action.like('skill.adopt%')).all()]
        for chapter in db.query(Chapter).filter_by(project_id=PID, archived=False).order_by(Chapter.order_no).all():
            revisions = db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision).all()
            guidance = skills.select_chapter_guidance(chapter.title, skill=skill, section_key=chapter.section_key)
            entry = {'id': str(chapter.id), 'title': chapter.title, 'order': chapter.order_no,
                     'section_key': chapter.section_key, 'guidance': guidance['key'] if guidance else None,
                     'requirements': chapter.requirement_revision_ids, 'revisions': []}
            for rev in revisions:
                content = rev.content_json or {}
                entry['revisions'].append({'id': str(rev.id), 'revision': rev.revision,
                    'base': rev.base_revision, 'model': rev.model, 'needs_recheck': rev.needs_recheck,
                    'skill': (rev.input_snapshot or {}).get('skill_versions'),
                    'stale_responses': sum(bool(r.get('review_basis_stale')) for r in content.get('requirement_responses', [])),
                    'response_count': len(content.get('requirement_responses', []))})
            if revisions:
                rev = revisions[-1]
                (OUT/f'chapter-{chapter.order_no}-baseline.json').write_text(json.dumps({
                    'chapter': entry, 'revision_id': str(rev.id), 'content': rev.content_json,
                    'input_snapshot': rev.input_snapshot, 'issues': rev.issues,
                    'questions': rev.open_questions}, ensure_ascii=False, indent=2), 'utf-8')
                (OUT/f'chapter-{chapter.order_no}-baseline.txt').write_text('\n\n'.join(
                    f"[{b['id']}] {cg._block_search_text(b)}" for b in (rev.content_json or {}).get('blocks', [])), 'utf-8')
            record['chapters'].append(entry)
        job = db.get(ExportJob, UUID('110fc147-278f-4926-8081-fb87acfb7c62'))
        path = Path(job.file_path)
        record['demo'] = {'id': str(job.id), 'sha256': job.sha256,
            'file_matches': path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == job.sha256,
            'manifest': job.coverage_manifest, 'snapshot': job.snapshot}
        db.rollback()
    record['program_hashes'] = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in sorted(Path('app/services').glob('*.py'))}
    (OUT/'baseline.json').write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), 'utf-8')
    print(json.dumps({'root': record['root'], 'candidates': record['candidates'],
        'active_rows': [(r['version'], r['content_hash']) for r in record['active_rows']],
        'demo_matches': record['demo']['file_matches'],
        'chapter_summary': [(r['order'], r['title'], r['guidance'], r['revisions'][-1] if r['revisions'] else None)
                            for r in record['chapters']]}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

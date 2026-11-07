"""Run the normal S2 chapter entry point with the configured DeepSeek and frozen draft."""
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, Project, User
from app.services import chapter_generation as cg, skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
CHAPTERS = {'scheme': UUID('733fa912-b004-4d4d-a7b6-c25ed023d496'),
            'overview': UUID('91d4ff88-f6c4-453e-bb19-cb604c83932a')}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--chapter', choices=CHAPTERS, required=True)
    parser.add_argument('--preflight', action='store_true')
    parser.add_argument('--candidate-record', type=Path)
    args = parser.parse_args()
    registered = json.loads((args.candidate_record or OUT/'skill-1.5.1.json').read_text('utf-8'))
    evaluation_root = Path(registered['root']) if args.candidate_record else None
    skill = skills.load_skill(root=evaluation_root)
    if settings.llm_model != 'deepseek-v4.1-flash' or skill['version'] != registered['version'] or skill['content_hash'] != registered['content_hash']:
        raise RuntimeError('Model or frozen Skill changed; refusing business generation')
    with SessionLocal() as db:
        project = db.get(Project, PID)
        chapter = db.get(Chapter, CHAPTERS[args.chapter])
        user = db.query(User).filter_by(account='alice').one()
        if chapter.project_id != project.id or chapter.archived:
            raise RuntimeError('Wrong or archived chapter')
        facts, excluded_f = cg._filter_sourced_records(db, PID, cg.current_facts(db, PID), '2026-01-14')
        facts = cg._facts_for_prompt(facts)
        by_requirement = {str(r.id): r for r in cg.current_requirements(db, PID)}
        reqs = [by_requirement[str(rid)] for rid in chapter.requirement_revision_ids or [] if str(rid) in by_requirement]
        reqs, excluded_r = cg._filter_sourced_records(db, PID, reqs, '2026-01-14')
        reqs = sorted(reqs, key=lambda r: 0 if r.status == 'confirmed' else 1)
        ids = [str(s) for row in reqs + facts for s in row.source_ids or []]
        blocks, ignored = cg._resolve_evidence(db, PID, ids, as_of='2026-01-14',
            include_design_basis=bool(skill['manifest'].get('verified_design_basis')))
        adoptions = [f for f in facts if f.key in ('historical_equipment_replay_adoption', 'numeric_basis_adoption')]
        adoption_inputs = [{'fact_id': str(f.id), 'key': f.key, 'status': f.status,
                            'primary_source_in_evidence': bool(f.source_ids) and str(f.source_ids[0]) in {str(b.id) for b in blocks}}
                           for f in adoptions]
        if skill['version'] == '1.5.4' and (len(adoptions) != 2 or not all(x['primary_source_in_evidence'] for x in adoption_inputs)):
            raise RuntimeError('New replay inputs did not reach the evidence whitelist')
        preflight = {'chapter_id': str(chapter.id), 'title': chapter.title, 'model': settings.llm_model,
                     'skill': skill['version'], 'skill_hash': skill['content_hash'],
                     'fact_count': len(facts), 'requirement_count': len(reqs),
                     'evidence_count': len(blocks), 'excluded_facts': [str(f.id) for f in excluded_f],
                     'excluded_requirements': [str(r.id) for r in excluded_r], 'ignored': ignored,
                     'source_ids': [str(b.id) for b in blocks], 'as_of': '2026-01-14',
                     'evaluation_candidate': bool(evaluation_root),
                     'adoption_inputs': adoption_inputs,
                     'code_files_sha256': {name: hashlib.sha256((Path('app/services')/name).read_bytes()).hexdigest()
                                           for name in ('chapter_generation.py', 'chapter_repair.py', 'section_generation.py', 'resource_context.py', 'skills.py', 'consistency_rules.py', 'design_basis.py', 'scope_lock.py', 'docx_export.py')},
                     'mode': 'normal service entry; no one-off long instruction'}
        if not blocks or not reqs or ignored or excluded_f or excluded_r:
            raise RuntimeError('Inputs not ready: ' + json.dumps(preflight, ensure_ascii=False))
        save(OUT/(args.chapter+'-preflight.json'), preflight)
        print('PREFLIGHT', json.dumps(preflight, ensure_ascii=False), flush=True)
        if args.preflight:
            return
        lock = OUT/(args.chapter+'.lock')
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(descriptor, str(os.getpid()).encode())
        os.close(descriptor)
        run = OUT/(args.chapter+'-'+datetime.now(ZoneInfo('Asia/Shanghai')).strftime('%Y%m%dT%H%M%S'))
        run.mkdir()
        save(run/'preflight.json', preflight)
        try:
            result = cg.generate_chapter(db, user, chapter, as_of='2026-01-14', evaluation_skill_root=evaluation_root)
            save(run/'result.json', result)
            revision = result['revision']
            text = '\n'.join(cg._block_search_text(b) for b in revision.get('blocks', []))
            (run/'final.txt').write_text(text, encoding='utf-8')
            save(OUT/(args.chapter+'-latest.json'), {'run': str(run), 'revision': revision['revision'],
                  'revision_id': revision['id'], 'business_accepted': False})
            print('DONE', revision['revision'], revision['id'], str(run), flush=True)
        except Exception as exc:
            db.rollback()
            save(run/'error.json', {'type': type(exc).__name__, 'code': getattr(exc, 'code', None), 'message': str(exc)})
            print('FAILED', type(exc).__name__, str(exc), flush=True)
            raise
        finally:
            lock.unlink(missing_ok=True)


if __name__ == '__main__':
    main()

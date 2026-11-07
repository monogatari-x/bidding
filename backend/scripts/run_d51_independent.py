"""Independent chapter generation with immutable Skill and explicit evidence/output logs.

No adoption, no frozen-directory edits, no automatic acceptance. Each successful run
adds a new revision; reviewed historical revisions and exports remain intact.
"""
from datetime import datetime
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import logging
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.llm import AnthropicCompatClient
from app.models import Chapter, ChapterRevision, User
from app.services import chapter_generation as cg, skills

CHAPTERS = {7: '58e76dd8-58d1-4f72-ad1d-55005a76ca94',
            9: 'fc8c961e-9f4a-44c1-b82e-6745efe34431',
            10: 'f4ace8c4-b2f6-46b3-baf8-8a6858e826cb',
            11: '537a131c-208e-49dd-a30e-34ca5b553b7e'}


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), 'utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--skill-root', type=Path, default=Path('skills'))
    parser.add_argument('--chapters', type=int, nargs='+', default=[7, 9, 10, 11])
    parser.add_argument('--label', required=True)
    args = parser.parse_args()
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    assert AnthropicCompatClient().model == 'deepseek-v4.1-flash'
    assert os.environ.get('HTTP_PROXY') == 'http://192.168.1.10:8886'
    assert not os.environ.get('ALL_PROXY')
    assert settings.generation_evidence_review, 'Real evidence-review validation must not use offline test settings'
    settings.style_defensive_rewrite = False
    skill = skills.load_skill(root=args.skill_root)
    logging.basicConfig(level=logging.INFO)
    out = Path('var/quality/s2-implementation-2026-10-29/d51-review')
    batch = out/(args.label+'-'+datetime.now().strftime('%Y%m%dT%H%M%S'))
    batch.mkdir()
    hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(Path('app/services').glob('*.py'))}
    save(batch/'metadata.json', {'version': skill['version'], 'hash': skill['content_hash'],
         'program_hashes': hashes, 'as_of': '2026-01-14', 'model': AnthropicCompatClient().model,
         'style_defensive_rewrite': False, 'chapters': args.chapters})
    results = []
    for order in args.chapters:
        run = batch/f'chapter-{order}'
        run.mkdir()
        print('START', run, flush=True)
        with SessionLocal() as db:
            chapter = db.query(Chapter).filter_by(
                project_id=UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371'),
                order_no=order, archived=False).one()
            assert str(chapter.id) == CHAPTERS[order]
            user = db.query(User).filter_by(account='alice').one()
            head = db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
            save(run/'baseline-head.json', {'id': str(head.id), 'revision': head.revision, 'title': chapter.title})
            result = cg.generate_chapter(db, user, chapter, as_of='2026-01-14',
                evaluation_skill_root=args.skill_root, diagnostic_dir=run/'diagnostics')
            assert skills.load_skill(root=args.skill_root)['content_hash'] == skill['content_hash']
            assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == h for p,h in hashes.items())
            db.commit()
        save(run/'result.json', result)
        revision = result['revision']
        (run/'final.txt').write_text('\n\n'.join(
            f"[{b['id']}] {cg._block_search_text(b)}" for b in revision['blocks']), 'utf-8')
        summary = {'order': order, 'id': revision['id'], 'revision': revision['revision'],
                   'base_revision': revision.get('base_revision'), 'usage': result.get('usage'),
                   'issues': result.get('issues'), 'open_questions': result.get('open_questions'),
                   'warnings': result.get('warnings'), 'headings': [b.get('text') for b in revision['blocks'] if b['type']=='heading']}
        results.append(summary)
        save(batch/'summary.json', results)
        print('DONE', order, revision['id'], revision['revision'], flush=True)


if __name__ == '__main__':
    main()

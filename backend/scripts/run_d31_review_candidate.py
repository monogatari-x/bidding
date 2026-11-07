"""Generate one complete chapter using the frozen D31 candidate and configured DeepSeek."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import argparse
import json
import logging
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import User, Chapter
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg, skills

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('chapter', choices=['personnel', 'overview'])
    parser.add_argument('--candidate', choices=['1.5.18', '1.5.19', '1.5.29', '1.5.30'], default='1.5.18')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    candidate = json.loads((OUT / ('candidate-' + args.candidate + '.json')).read_text('utf-8'))
    assert skills.load_skill(root=candidate['root'])['content_hash'] == candidate['content_hash']
    assert AnthropicCompatClient().model == 'deepseek-v4.1-flash'
    assert settings.database_url.endswith('/bid_poc'), 'Use the explicit local development database'
    settings.style_defensive_rewrite = False
    if args.chapter == 'overview':
        settings.research_cache_minutes = 0  # Scoped fresh research; no deletion of evidence.
    run = OUT / ('d31-' + args.chapter + '-' + args.candidate.replace('.', '') + '-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    chapter_id = '19de9c7c-ead8-482e-b0e0-767f3979020f' if args.chapter == 'personnel' else '91d4ff88-f6c4-453e-bb19-cb604c83932a'
    print('START', run, flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        chapter = db.get(Chapter, UUID(chapter_id))
        guidance = skills.select_chapter_guidance(chapter.title, skill=skills.load_skill(root=candidate['root']), section_key=chapter.section_key)
        assert guidance['key'] == args.chapter
        result = cg.generate_chapter(db, user, chapter, as_of='2026-01-14', evaluation_skill_root=Path(candidate['root']), diagnostic_dir=run / 'diagnostics')
        db.commit()
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    revision = result['revision']
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(block) for block in revision['blocks']), encoding='utf-8')
    print('DONE', revision['revision'], revision['id'], 'business_accepted=False', flush=True)


if __name__ == '__main__':
    main()

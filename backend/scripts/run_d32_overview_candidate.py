"""D32 complete overview; no one-off business prose or hand-edited generated body."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import argparse, json, logging, sys, hashlib
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import User, Chapter
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg, skills


def main():
    logging.basicConfig(level=logging.INFO)
    parser=argparse.ArgumentParser();parser.add_argument('--candidate',choices=['1.5.20','1.5.21','1.5.22','1.5.23','1.5.24','1.5.25','1.5.26','1.5.27','1.5.28','1.5.31','1.5.32','1.5.33'],default='1.5.24');parser.add_argument('--active',action='store_true');parser.add_argument('--refresh-research',action='store_true');args=parser.parse_args()
    out = Path('var/quality/s2-implementation-2026-10-29')
    candidate = json.loads((out/('candidate-'+args.candidate+'.json')).read_text('utf-8'))
    assert skills.load_skill(root=candidate['root'])['content_hash'] == candidate['content_hash']
    if args.active:
        assert skills.load_skill()['content_hash']==candidate['content_hash']
    assert AnthropicCompatClient().model == 'deepseek-v4.1-flash'
    assert settings.database_url.endswith('/bid_poc')
    settings.style_defensive_rewrite = False
    if args.refresh_research:
        settings.research_cache_minutes = 0
    run = out / ('d32-overview-'+args.candidate.replace('.','')+'-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    (run/'run-metadata.json').write_text(json.dumps({
        'skill_version':args.candidate,'skill_hash':candidate['content_hash'],
        'research_cache_minutes':settings.research_cache_minutes,
        'program_hashes':{name:hashlib.sha256((Path(__file__).resolve().parents[1]/'app/services'/name).read_bytes()).hexdigest()
            for name in ('regional_indicators.py','chapter_generation.py','chapter_repair.py','professional_repair.py')},
    },ensure_ascii=False,indent=2),encoding='utf-8')
    print('START', run, flush=True)
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        chapter = db.get(Chapter, UUID('91d4ff88-f6c4-453e-bb19-cb604c83932a'))
        result = cg.generate_chapter(db,user,chapter,as_of='2026-01-14',evaluation_skill_root=None if args.active else Path(candidate['root']),diagnostic_dir=run/'diagnostics')
        db.commit()
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    revision=result['revision']
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in revision['blocks']),encoding='utf-8')
    print('DONE',revision['revision'],revision['id'],'business_accepted=False',flush=True)


if __name__ == '__main__':
    main()

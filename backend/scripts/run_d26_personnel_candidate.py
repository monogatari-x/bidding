"""Full next-chapter candidate generation, not a manual edit of the previous body."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,Chapter
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg,skills
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    logging.basicConfig(level=logging.INFO)
    c=json.loads((OUT/'candidate-1.5.15.json').read_text('utf-8'))
    assert skills.load_skill(root=c['root'])['content_hash']==c['content_hash']
    assert AnthropicCompatClient().model=='deepseek-v4.1-flash'
    run=OUT/('d26-personnel-1515-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir();print('START',run,flush=True)
    with SessionLocal()as db:
        u=db.query(User).filter_by(account='alice').one();chapter=db.get(Chapter,UUID('19de9c7c-ead8-482e-b0e0-767f3979020f'))
        result=cg.generate_chapter(db,u,chapter,as_of='2026-01-14',evaluation_skill_root=Path(c['root']),diagnostic_dir=run/'diagnostics');db.commit()
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');r=result['revision']
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in r['blocks']),encoding='utf-8')
    (OUT/'personnel-latest.json').write_text(json.dumps({'run':str(run),'revision':r['revision'],'revision_id':r['id'],'business_accepted':False},ensure_ascii=False,indent=2),encoding='utf-8')
    print('DONE',r['revision'],r['id'],flush=True)

if __name__=='__main__':main()

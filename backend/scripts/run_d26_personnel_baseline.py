"""Run the next real chapter through the default active Skill and configured DeepSeek."""
from pathlib import Path
from datetime import datetime
from uuid import UUID
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,Chapter
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg,skills
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    logging.basicConfig(level=logging.INFO)
    skill=skills.load_skill();assert skill['version']=='1.5.14' and skill['content_hash']=='a93f3533e85cee5ef4d7346ce5b60f9ea3fad490afa3e04c587021dcb07a354e'
    assert AnthropicCompatClient().model=='deepseek-v4.1-flash'
    run=OUT/('d26-personnel-baseline-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    print('PERSONNEL_BASELINE_START',run,flush=True)
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one();chapter=db.get(Chapter,UUID('19de9c7c-ead8-482e-b0e0-767f3979020f'))
        result=cg.generate_chapter(db,user,chapter,as_of='2026-01-14');db.commit()
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    rev=result['revision'];(run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in rev['blocks']),encoding='utf-8')
    (OUT/'personnel-latest.json').write_text(json.dumps({'run':str(run),'revision':rev['revision'],'revision_id':rev['id'],'business_accepted':False},ensure_ascii=False,indent=2),encoding='utf-8')
    print('PERSONNEL_BASELINE_DONE',rev['revision'],rev['id'],run,flush=True)

if __name__=='__main__':main()

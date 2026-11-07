"""保持最终DeepSeek正文不动，重新审阅待确认项和要求响应。"""
from pathlib import Path
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg,sidecar_review
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run=OUT/('d25-sidecars-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        rev=sidecar_review.review(db,user,'a957c22c-a874-4bcf-8de5-1344c4a35bd6')
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'body_origin_revision':22,'business_accepted':False},indent=2),encoding='utf-8')
    print('SIDECAR_REVIEW_DONE',rev.revision,rev.id,run,flush=True)


if __name__=='__main__':main()

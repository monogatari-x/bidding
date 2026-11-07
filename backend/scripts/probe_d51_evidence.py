"""Read-only real-model probe on the already reviewed 1.5.48 difficulty draft."""
from pathlib import Path
from uuid import UUID
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, Chapter, FactRevision
from app.llm import AnthropicCompatClient
from app.services import generation_evidence_review, skills
from app.services.professional_repair import review_evidence
from app.services.chapter_generation import _document_titles

assert settings.database_url.split('?')[0].endswith('/bid_poc')
root=Path('var/quality/s2-implementation-2026-10-29')
client=AnthropicCompatClient();assert client.model=='deepseek-v4.1-flash'
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    r=db.get(ChapterRevision,UUID('1149c7b3-9045-4bda-81f4-016961caffec'))
    ch=db.get(Chapter,r.chapter_id);snap=r.input_snapshot
    facts=db.query(FactRevision).filter(FactRevision.id.in_([UUID(i)for i in snap['fact_revision_ids']])).all()
    evidence,_=review_evidence(db,ch.project_id,snap['source_block_ids'],[],snap['as_of'])
    result,usage=generation_evidence_review.audit(client,r.content_json['blocks'],facts,evidence,
        _document_titles(db,evidence),skill=skills.load_skill(root=root/'candidate-1.5.49'))
    record={'revision_id':str(r.id),'model':client.model,'result':result,'usage':usage,'database_changed':False}
    (root/'d51-review/evidence-probe-after.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(record,ensure_ascii=False,indent=2))
    db.rollback()

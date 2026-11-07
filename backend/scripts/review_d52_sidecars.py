"""Re-review all org questions/responses using configured DeepSeek, leaving body intact."""
from pathlib import Path
from uuid import UUID
import argparse
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, User, RequirementRevision
from app.services import sidecar_review, chapter_generation as cg
p = argparse.ArgumentParser(); p.add_argument('run', type=Path); p.add_argument('--revision-id')
args = p.parse_args(); out = args.run / 'sidecar-review'; out.mkdir(exist_ok=False)
assert settings.database_url.split('?')[0].endswith('/bid_poc')
result = json.loads((args.run / 'result.json').read_text('utf-8'))
rid = args.revision_id or result['revision']['id']
with SessionLocal() as db:
    base = db.get(ChapterRevision, UUID(rid)); user = db.query(User).filter_by(account='alice').one()
    reviewed = sidecar_review.review(db, user, rid, artifact_dir=out / 'model')
    assert reviewed.content_json['blocks'] == base.content_json['blocks']
    assert reviewed.content_json.get('claims') == base.content_json.get('claims')
    db.commit()
    record = {'revision': cg.serialize_revision(reviewed), 'body_unchanged': True, 'claims_unchanged': True,
              'base_revision_id': rid, 'requirements': [{'id': str(r.id), 'quote': r.quote} for r in
                db.query(RequirementRevision).filter(RequirementRevision.id.in_([UUID(x) for x in base.input_snapshot['requirement_revision_ids']])).all()]}
    (out / 'result.json').write_text(json.dumps(record, ensure_ascii=False, indent=2, default=str), 'utf-8')
    (out / 'final-selection.json').write_text(json.dumps({str(reviewed.chapter_id): str(reviewed.id)}, indent=2), 'utf-8')
    print('REVIEW', reviewed.id, reviewed.revision, flush=True)

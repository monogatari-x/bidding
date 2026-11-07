"""Create a metadata-only revision; preserve DeepSeek business body byte for byte."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
from copy import deepcopy
import json
import hashlib
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision, User
from app.services import chapter_generation as cg, audit, review_sidecars

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    with SessionLocal() as db:
        base = db.get(ChapterRevision, UUID('1d659a15-6207-463a-b811-78e9b6ede7d8'))
        latest = db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
        if latest.id != base.id:
            raise RuntimeError('Baseline changed; preserve existing revisions')
        user = db.query(User).filter_by(account='alice').one()
        snapshot = deepcopy(base.input_snapshot)
        reviews = snapshot.get('professional_review_history', []) + [snapshot['professional_review']]
        changed = sorted({bid for review in reviews for bid in review['changed']})
        content, questions, issues, counts = review_sidecars.invalidate(
            base.content_json, base.open_questions, base.issues, changed, reviews[0]['base_revision_id'])
        assert content['blocks'] == base.content_json['blocks']
        assert content['claims'] == base.content_json['claims']
        snapshot['review_metadata_sync'] = {'base_revision_id': str(base.id), 'changed_body': False,
            'affected': counts, 'related_repaired_blocks': changed,
            'reason': 'Old sidecar conclusions are retained for review, not asserted against rewritten body',
            'body_sha256': hashlib.sha256(json.dumps(content['blocks'], ensure_ascii=False, sort_keys=True).encode()).hexdigest()}
        rev = ChapterRevision(tenant_id=base.tenant_id, chapter_id=base.chapter_id, revision=17, base_revision=16,
            content_json=content, input_snapshot=snapshot, model=base.model, prompt_version='review-metadata-sync-v1',
            status=base.status, source_state=base.source_state, issues=issues, open_questions=questions,
            sub_outline=deepcopy(base.sub_outline), created_by=user.id, input_tokens=0, output_tokens=0)
        db.add(rev); db.flush()
        audit.record(db,user,'chapter.review_metadata_sync','chapter',base.chapter_id,snapshot['review_metadata_sync'])
        db.commit()
        result = {'revision': cg.serialize_revision(rev)}
    run = OUT / ('metadata-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in content['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':17,'revision_id':str(rev.id),
            'body_origin_revision':16,'business_accepted':False},indent=2),encoding='utf-8')
    print('METADATA_SYNC_DONE',str(rev.id),str(run),counts)


if __name__ == '__main__':
    main()

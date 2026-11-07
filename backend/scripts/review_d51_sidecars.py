"""Refresh stale requirement responses on the new validated drafts with DeepSeek.

Only review metadata changes; business text/claims must stay byte-for-byte identical.
"""
from pathlib import Path
from uuid import UUID
import argparse
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, User
from app.services import sidecar_review

def main():
    parser=argparse.ArgumentParser();parser.add_argument('run',type=Path);parser.add_argument('--all',action='store_true');args=parser.parse_args()
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    out=args.run/'sidecar-review';out.mkdir(exist_ok=False)
    final={};records=[]
    for directory in sorted(args.run.glob('chapter-*')):
        result=json.loads((directory/'result.json').read_text('utf-8'))
        with SessionLocal() as db:
            r=db.get(ChapterRevision,UUID(result['revision']['id']));current=r
            stale=[s for s in r.content_json.get('requirement_responses',[])if s.get('review_basis_stale')]
            refresh=args.all or bool(stale) or any(q.get('review_basis_stale') for q in r.open_questions or [])
            if refresh:
                user=db.query(User).filter_by(account='alice').one()
                current=sidecar_review.review(db,user,r.id,artifact_dir=out/directory.name)
                assert current.content_json['blocks']==r.content_json['blocks']
                assert current.content_json.get('claims')==r.content_json.get('claims')
                db.commit()
            final[str(current.chapter_id)]=str(current.id)
            record={'chapter_id':str(current.chapter_id),'base_id':str(r.id),'id':str(current.id),
                'revision':current.revision,'refreshed':refresh,'body_unchanged':True,
                'requirement_responses':current.content_json.get('requirement_responses'),
                'questions':current.open_questions}
            records.append(record)
            (out/'reviews.json').write_text(json.dumps(records,ensure_ascii=False,indent=2,default=str),'utf-8')
            print('REVIEW',directory.name,current.id,current.revision,'refreshed',refresh,flush=True)
    (out/'final-selection.json').write_text(json.dumps(final,ensure_ascii=False,indent=2),'utf-8')

if __name__=='__main__':main()

"""Apply recorded professional findings with configured DeepSeek; preserve raw runs."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import argparse
import json
import shutil
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, User
from app.services import chapter_generation as cg, professional_repair


def main():
    parser=argparse.ArgumentParser();parser.add_argument('run',type=Path);parser.add_argument('findings',type=Path)
    parser.add_argument('--constraints',type=Path)
    parser.add_argument('--selection',type=Path)
    args=parser.parse_args()
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    findings=json.loads(args.findings.read_text('utf-8'))
    constraints=json.loads(args.constraints.read_text('utf-8')) if args.constraints else {}
    selection=json.loads(args.selection.read_text('utf-8')) if args.selection else {}
    meta=json.loads((args.run/'metadata.json').read_text('utf-8'))
    skill_root=Path('var/quality/s2-implementation-2026-10-29')/('candidate-'+meta['version'])
    out=args.run.parent/('professionally-repaired-'+datetime.now().strftime('%Y%m%dT%H%M%S'))
    out.mkdir();meta.update(full_regeneration=False,base_run=str(args.run),findings_file=str(args.findings))
    (out/'metadata.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),'utf-8')
    shutil.copyfile(args.findings,out/'findings.json')
    for directory in sorted(args.run.glob('chapter-*')):
        result=json.loads((directory/'result.json').read_text('utf-8'))
        target=out/directory.name;target.mkdir()
        with SessionLocal() as db:
            rid=selection.get(result['revision']['chapter_id'],result['revision']['id'])
            base=db.get(ChapterRevision,UUID(rid));current=base
            assert str(base.chapter_id)==result['revision']['chapter_id']
            if directory.name in findings:
                user=db.query(User).filter_by(account='alice').one()
                guards=constraints.get(directory.name,{})
                current=professional_repair.repair(db,user,base.id,skill_root,findings[directory.name],
                    guards.get('forbidden_by_block'),editable_table_cells=guards.get('editable_table_cells'),
                    checkpoint_dir=target/'checkpoints')
                if guards.get('require_changes'):
                    assert set(findings[directory.name]) <= set(current.input_snapshot['professional_review']['changed']), 'Reviewed target remained unchanged'
                db.commit()
            saved={'revision':cg.serialize_revision(current),'base_run_revision_id':str(base.id),
                   'professional_repair':directory.name in findings,'full_regeneration':False}
            (target/'result.json').write_text(json.dumps(saved,ensure_ascii=False,indent=2,default=str),'utf-8')
            (target/'final.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}"
                for b in current.content_json['blocks']),'utf-8')
            print(directory.name,str(current.id),current.revision,flush=True)
    print('OUTPUT',out,flush=True)


if __name__=='__main__':main()

"""Read-only chapter structure and cross-chapter comparison on pinned final bodies."""
from difflib import SequenceMatcher
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import re
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, ExportJob
from app.services import chapter_generation as cg, skills

parser=argparse.ArgumentParser();parser.add_argument('run',type=Path);args=parser.parse_args()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
meta=json.loads((args.run/'metadata.json').read_text('utf-8'))
skill=skills.load_skill(root=Path('var/quality/s2-implementation-2026-10-29')/('candidate-'+meta['version']))
targets={};records=[];paragraphs=[]
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    old=db.get(ExportJob,UUID('110fc147-278f-4926-8081-fb87acfb7c62'))
    selection=dict(old.coverage_manifest['revision_selection'])
    for directory in args.run.glob('chapter-*'):
        r=json.loads((directory/'result.json').read_text('utf-8'))['revision']
        selection[r['chapter_id']]=r['id'];targets[r['chapter_id']]=r
    for cid,rid in selection.items():
        rev=db.get(ChapterRevision,UUID(rid));chapter=db.get(Chapter,UUID(cid))
        assert str(rev.chapter_id)==cid and not chapter.archived
        blocks=rev.content_json['blocks']
        for b in blocks:
            if b['type']=='paragraph':
                value=re.sub(r'\s+','',b.get('text',''))
                if len(value)>=60:paragraphs.append((chapter.order_no,b['id'],value))
        if cid not in targets:continue
        guidance=skills.select_chapter_guidance(chapter.title,skill=skill,section_key=chapter.section_key)
        section=guidance['content'].split('## 推荐二级结构',1)[1].split('\n## ',1)[0]
        expected=[m.group(1).strip() for line in section.splitlines() if (m:=re.match(r'^\d+\.\s+(.+)$',line))]
        actual=[b['text'] for b in blocks if b['type']=='heading' and int(b.get('level',2))==2]
        records.append({'order':chapter.order_no,'chapter_id':cid,'revision_id':rid,'revision':rev.revision,
            'skill_version':rev.input_snapshot['skill_versions'],'guidance_key':guidance['key'],
            'expected_headings':expected,'actual_headings':actual,'structure_matches':expected==actual,
            'body_sha256':hashlib.sha256(json.dumps(blocks,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),
            'body_chars':sum(len(cg._block_search_text(b)) for b in blocks),
            'claim_count':len(rev.content_json.get('claims',[])),
            'responses':rev.content_json.get('requirement_responses',[]),
            'active_issues':[i for i in rev.issues or [] if not i.get('review_basis_stale') and i.get('status')!='verified']})
    db.rollback()
pairs=[]
for i,(order,bid,value) in enumerate(paragraphs):
    for other,oid,other_value in paragraphs[i+1:]:
        if order==other or not ({order,other}&{7,9,10,11}):continue
        ratio=SequenceMatcher(None,value,other_value,autojunk=False).ratio()
        if ratio>=0.8:pairs.append({'chapter':order,'block':bid,'other_chapter':other,'other_block':oid,
            'ratio':round(ratio,4),'text':value,'other_text':other_value})
record={'chapters':sorted(records,key=lambda x:x['order']), 'cross_chapter_pairs_ge_080':pairs,
        'comparison_baseline_export':'110fc147-278f-4926-8081-fb87acfb7c62',
        'whole_project_approved':False,'mapping_coverage_is_not_body_acceptance':True}
(args.run/'alignment-audit.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps(record,ensure_ascii=False,indent=2))

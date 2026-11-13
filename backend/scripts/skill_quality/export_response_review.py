"""Read back actual latest drafts and contract checks after the live run."""
from pathlib import Path
import json
import subprocess

BASE=Path(__file__).resolve().parents[3];OUT=BASE/'workbench/data/response-20261112'
code='''
from app.main import app
from app.db import SessionLocal
from app.models import Chapter,ChapterRevision
from app.services.chapter_generation import serialize_revision
from app.services.generation_jobs import GenerationJob
from uuid import UUID
import json
pid=UUID('81e06bd6-9fb5-49ec-b06e-c7d6e85719d7')
with SessionLocal() as db:
 rows=db.query(Chapter).filter(Chapter.project_id==pid,Chapter.archived.is_(False)).order_by(Chapter.order_no).all()
 chapters=[]
 for c in rows[:5]:
  r=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==c.id).order_by(ChapterRevision.revision.desc()).first()
  chapters.append({'id':str(c.id),'title':c.title,'mapped_requirements':c.requirement_revision_ids,'latest':serialize_revision(r) if r else None})
 job=db.query(GenerationJob).filter(GenerationJob.project_id==pid).order_by(GenerationJob.created_at.desc()).first()
 print(json.dumps({'chapters':chapters,'job':{'id':str(job.id),'status':job.status,'results':job.results}},ensure_ascii=False,default=str))
'''
host='import subprocess\np=subprocess.run(["docker","exec","-i","bidpoc-app","python","-"],input='+repr(code)+',capture_output=True,text=True,timeout=45)\nprint(p.stdout)\nprint(p.stderr if p.returncode else "")\nraise SystemExit(p.returncode)\n'
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256',
    'zk@100.67.247.46','python3 -'],input=host,text=True,encoding='utf-8',capture_output=True,timeout=80)
p.check_returncode();data=json.loads(p.stdout);(OUT/'after-generation.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf-8')
for c in data['chapters']:
 r=c['latest'];s=r['input_snapshot'];issues=r['issues']
 print(json.dumps({'title':c['title'],'revision':r['revision'],'skill':s['skill_versions'],'words':r['word_count'],
   'citations':r['citation_count'],'facts':r['fact_ref_count'],'contract_issues':s.get('contract_response',{}).get('issues'),
   'issue_codes':sorted({i['code'] for i in issues if i.get('status')!='verified'}),
   'numeric_repair':s.get('numeric_repair'),'materials':s.get('business_materials')},ensure_ascii=False))

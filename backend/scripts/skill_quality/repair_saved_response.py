"""Durable, idempotent application of acceptance controls to the three drafts."""
from pathlib import Path
import argparse,json,subprocess

parser=argparse.ArgumentParser();parser.add_argument('--start',action='store_true');args=parser.parse_args()
BASE=Path(__file__).resolve().parents[3];OUT=BASE/'workbench/data/response-20261112'
record=json.loads((OUT/'current-release.json').read_text('utf-8'))
remote='/home/zk/apps/techbid/backend/releases/'+record['release_id']
inner='''
import sys
sys.path.insert(0,'/app/backend')
from app.main import app
from app.db import SessionLocal
from app.models import Chapter,ChapterRevision,User
from app.services import proposal_acceptance as controls
from app.services.chapter_generation import serialize_revision
from app.services.generation_jobs import GenerationJob
from pathlib import Path
from uuid import UUID
import os,json,traceback,hashlib,time
root=Path(STAGE);target=root/'acceptance-result.json';marker=root/'acceptance-running'
fd=os.open(marker,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
assert hashlib.sha256(Path(controls.__file__).read_bytes()).hexdigest()==EXPECTED_SHA
result={'status':'running','chapters':[],'started_at':time.time()}
def save():
 p=target.with_suffix('.tmp');p.write_text(json.dumps(result,ensure_ascii=False,indent=2));os.chmod(p,0o600);p.replace(target)
save()
try:
 for title in ['项目总体方案','质量安全保障方案','进度保障方案']:
  with SessionLocal() as db:
   if db.query(GenerationJob).filter(GenerationJob.status.in_(['queued','running'])).count():raise RuntimeError('Generation active; correction was not started')
   actor=db.get(User,UUID('99224adf-8fb4-51eb-ad9a-09c8e47fcb99'));assert actor and actor.enabled
   c=db.query(Chapter).filter(Chapter.project_id==UUID('81e06bd6-9fb5-49ec-b06e-c7d6e85719d7'),Chapter.title==title,Chapter.archived.is_(False)).one()
   base=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==c.id).order_by(ChapterRevision.revision.desc()).first()
   rev,changed=controls.repair_saved(db,actor,base.id);db.commit();data=serialize_revision(rev)
   result['chapters'].append({'title':title,'changed':changed,'revision_id':str(rev.id),'revision':rev.revision,
       'contract_issues':data['input_snapshot'].get('contract_response',{}).get('issues'),
       'acceptance':data['input_snapshot'].get('acceptance_controls'),
       'word_count':data['word_count'],'issue_count':data['issue_count']})
   save()
 result['status']='completed';save()
except Exception as exc:
 result['status']='failed';result['error_code']=type(exc).__name__;result['error']=str(exc)[:2000];save();raise
finally:
 marker.unlink(missing_ok=True)
'''.replace('STAGE',repr('/app/backend/releases/'+record['release_id'])).replace('EXPECTED_SHA',repr(record['app_files']['app/services/proposal_acceptance.py']))
code='from pathlib import Path\nimport subprocess,json,os\np=Path('+repr(remote)+')\n'
read_code="from pathlib import Path;p=Path("+repr('/app/backend/releases/'+record['release_id'])+");print((p/'acceptance-result.json').read_text() if (p/'acceptance-result.json').exists() else '{\"status\":\"not_started\"}')"
read_command='subprocess.run(["docker","exec","bidpoc-app","python","-c",'+repr(read_code)+'],check=True)\n'
if args.start:
    code+='p.joinpath("repair-current.py").write_text('+repr(inner)+')\n'
    code+='''
assert not (p/'acceptance-running').exists(), 'Correction already running'
if (p/'acceptance-result.json').exists():
 READ_RESULT
else:
 f=(p/'acceptance.log').open('ab');os.chmod(p/'acceptance.log',0o600)
 subprocess.run(['docker','exec','-d','bidpoc-app','sh','-c',"python "+str(Path('/app/backend/releases')/p.name/'repair-current.py')+" > "+str(Path('/app/backend/releases')/p.name/'acceptance.log')+" 2>&1"],check=True)
 print(json.dumps({'status':'started'}))
'''
    code=code.replace('READ_RESULT',read_command.strip())
else:
    code+=read_command
r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256','zk@100.67.247.46','python3 -'],
                 input=code,text=True,encoding='utf-8',capture_output=True,timeout=50)
print(r.stdout);print(r.stderr[-1600:] if r.returncode else '');r.check_returncode()
if not args.start:
    data=json.loads(r.stdout);(OUT/'acceptance-result.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf-8')

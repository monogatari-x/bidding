"""Read-only source baseline for the response repair release. No env/secrets."""
from pathlib import Path
import json
import subprocess
import hashlib
import argparse

parser=argparse.ArgumentParser();parser.add_argument('--label',default='before');args=parser.parse_args()
assert args.label in ('before','before-165','before-controls')

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT/'workbench/data/response-20261112'/args.label
FILES = ['app/services/outline_plan.py','app/services/blueprint.py','app/services/chapter_generation.py',
         'app/services/proposal_quality.py','app/services/skills.py','app/services/style_lint.py',
         'app/services/generation_jobs.py','app/routers/chapters.py',
         'app/services/method_assets.py','app/services/chapter_repair.py','app/services/generation_evidence_review.py',
         'app/services/proposal_requirements.py','app/services/proposed_schedule.py',
         'app/services/standards_gateway.py','app/services/standards_lookup.py','app/services/proposal_acceptance.py']
code = f'''
from pathlib import Path
import json,hashlib,subprocess
root=Path('/home/zk/apps/techbid/backend')
files={{r: (root/r).read_text('utf-8') if (root/r).exists() else None for r in {FILES!r}}}
probe="""from app.main import app
from app.services import skills,research_tools
from app.db import SessionLocal
from app.services.generation_jobs import GenerationJob
from app.config import settings
import json
s=skills.load_skill()
with SessionLocal() as db:
 jobs=db.query(GenerationJob.id).filter(GenerationJob.status.in_(['queued','running'])).all()
print(json.dumps({{'skill_version':s['version'],'skill_hash':s['content_hash'],'skill_files':s['files'],
 'active_jobs':[str(x[0]) for x in jobs],'research_allowlist':research_tools.load_allowlist(),
 'research_allowlist_path':str(research_tools.ALLOWLIST_PATH),
 'quality_model':settings.llm_quality_model,'quality_expected_model':settings.llm_quality_expected_model}}))
"""
p=subprocess.run(['docker','exec','-i','bidpoc-app','python','-'],input=probe,text=True,capture_output=True,check=True)
runtime=json.loads(p.stdout.strip().splitlines()[-1])
import urllib.request
request=urllib.request.Request('http://127.0.0.1/apps/techbid/',headers={{'Host':'192.168.17.200'}})
with urllib.request.urlopen(request,timeout=10) as r: index=r.read()
print(json.dumps({{'files':files,'file_hashes':{{r:hashlib.sha256((root/r).read_bytes()).hexdigest() if (root/r).exists() else None for r in files}},'runtime':runtime,'served_index_sha256':hashlib.sha256(index).hexdigest()}},ensure_ascii=False))
'''
result = subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256',
    'zk@100.67.247.46','python3 -'],input=code,text=True,encoding='utf-8',capture_output=True,timeout=100)
if result.returncode:
    raise RuntimeError(result.stderr[-2000:])
data=json.loads(result.stdout)
OUT.mkdir(parents=True,exist_ok=True)
for rel,text in data.pop('files').items():
    if text is None:continue
    p=OUT/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text,'utf-8',newline='\n')
data['files']=data.pop('file_hashes')  # raw production bytes, including CRLF
(OUT/'baseline.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps({k:v for k,v in data['runtime'].items() if k!='skill_files'},ensure_ascii=False))
print('served_index_sha256',data['served_index_sha256'])

"""Monitor this repair validation job to completion, without restarting it."""
from pathlib import Path
import json
import subprocess
import argparse

parser=argparse.ArgumentParser();parser.add_argument('--once',action='store_true');args=parser.parse_args()

BASE=Path(__file__).resolve().parents[3]
OUT=BASE/'workbench/data/response-20261112'
job=json.loads((OUT/'production-job-submission.json').read_text('utf-8'))['job']
code='''
from app.main import app
from app.db import SessionLocal
from app.services.generation_jobs import GenerationJob
from uuid import UUID
import json,time
last=None
for attempt in range(POLL_LIMIT):
 with SessionLocal() as db:
  row=db.get(GenerationJob,UUID(JOB_ID));assert row
  result={'status':row.status,'progress':row.progress,'chapters':[{k:r.get(k) for k in ('title','status','acceptance','revision','word_count','issue_count','error_code','elapsed_seconds')} for r in row.results or []]}
  message=json.dumps(result,ensure_ascii=False,default=str)
  if message!=last:print(message,flush=True);last=message
  if row.status not in ('queued','running'):break
 if attempt==POLL_LIMIT-1:break
 time.sleep(20)
'''.replace('JOB_ID',repr(job['id'])).replace('POLL_LIMIT',str(1 if args.once else 100))
host='import subprocess\nr=subprocess.run(["docker","exec","-i","bidpoc-app","python","-"],input='+repr(code)+',text=True)\nraise SystemExit(r.returncode)\n'
log=OUT/'production-job-monitor.jsonl'
with subprocess.Popen(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=20','-o','ServerAliveInterval=15',
    '-o','KexAlgorithms=curve25519-sha256','zk@100.67.247.46','python3 -'],stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8') as process:
    process.stdin.write(host);process.stdin.close()
    with log.open('a',encoding='utf-8') as stream:
        for line in process.stdout:
            stream.write(line);stream.flush();print(line,end='',flush=True)
    raise SystemExit(process.wait())

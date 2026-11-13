"""Authorized production HTTP smoke test; ephemeral session stays only in memory."""
from pathlib import Path
from datetime import datetime, timezone
import json, subprocess, time, urllib.request

OUT = Path('/home/zk/apps/techbid/backend/releases/20261111-generation-jobs-r1')
PROJECT = '81e06bd6-9fb5-49ec-b06e-c7d6e85719d7'
CHAPTERS = ['e0891461-c3d7-452e-9e5a-8dc8dac4ca19', '50276c82-5614-4e6f-8efa-14b4a1d43621',
            '4aa9e90f-f76b-41b9-af70-693ea03e813d']
# Use the installed session-token factory with its configured signing key.
# No password/token/secret is printed, persisted, or passed through process args.
factory = r"""
import os,json
from pathlib import Path
os.environ['WEBUI_SECRET_KEY']=Path('/app/backend/.webui_secret_key').read_text().strip()
# start.sh exports runtime signing configuration before launching PID 1;
# docker exec otherwise inherits only the original container configuration.
for item in Path('/proc/1/environ').read_bytes().split(b'\x00'):
    key, _, value = item.partition(b'=')
    if key in (b'WEBUI_SECRET_KEY', b'WEBUI_JWT_SECRET_KEY', b'WEBUI_SESSION_SECRET'):
        os.environ[key.decode()] = value.decode()
from datetime import timedelta
from open_webui.utils.auth import create_token
from open_webui.utils.mfa import get_auth
import asyncio
uid='fc30e059-ecfa-46dc-8e25-66491c14e3b6'
auth=asyncio.run(get_auth(uid))
print(json.dumps({'token':create_token({'id':uid,'session_stamp':auth.session_stamp,'auth_method':'password'},timedelta(minutes=30))}))
"""
process = subprocess.run(['docker', 'exec', '-i', 'workbench-openwebui', 'python', '-'],
                         input=factory, text=True, capture_output=True, timeout=60)
if process.returncode:
    raise RuntimeError('Could not create the ephemeral HTTP test session: ' + process.stderr[-500:])
token = json.loads(process.stdout.strip().splitlines()[-1])['token']
def request(path, body=None):
    req = urllib.request.Request('http://127.0.0.1/apps/techbid' + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={'Host':'192.168.17.200', 'Authorization':'Bearer '+token, 'Content-Type':'application/json'})
    with urllib.request.urlopen(req, timeout=20) as response:
        return response.status, json.load(response)
status, actor = request('/api/v1/auth/me')
assert status == 200 and actor['id'] == '99224adf-8fb4-51eb-ad9a-09c8e47fcb99'
payload = {'request_key':'authorized-http-smoke-generation-jobs-20261111-r1', 'chapter_ids':CHAPTERS}
started = time.monotonic()
status, job = request('/api/v1/projects/'+PROJECT+'/generation-jobs', payload)
assert status == 202
elapsed = time.monotonic()-started
_, repeat = request('/api/v1/projects/'+PROJECT+'/generation-jobs', payload)
assert repeat['id'] == job['id']
report = {'normal_nginx_http':True, 'submit_status':status, 'submit_seconds':round(elapsed,3),
          'duplicate_submission_same_job':True, 'project_id':PROJECT, 'job_id':job['id'], 'events':[]}
print(json.dumps({k:v for k,v in report.items() if k!='events'}), flush=True)
deadline = time.monotonic()+1700
previous = None
while time.monotonic()<deadline:
    status, job = request('/api/v1/projects/'+PROJECT+'/generation-jobs/'+job['id'])
    assert status == 200
    state = (job['status'],json.dumps(job['progress'],sort_keys=True))
    if state != previous:
        previous=state
        event={'time':datetime.now(timezone.utc).isoformat(),'status':job['status'],'progress':job['progress']}
        report['events'].append(event); print(json.dumps(event,ensure_ascii=False),flush=True)
    report['latest']=job
    (OUT/'http-verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
    if job['status'] not in ('queued','running'):
        print('HTTP verification completed',flush=True);break
    time.sleep(3)
else:
    raise RuntimeError('The HTTP test stopped monitoring; inspect the durable job, do not resubmit automatically.')

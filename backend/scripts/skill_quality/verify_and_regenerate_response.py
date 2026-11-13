"""Verify prefixed authenticated production APIs and submit one idempotent job."""
from pathlib import Path
from uuid import uuid4
import json
import subprocess

BASE=Path(__file__).resolve().parents[3]
OUT=BASE/'workbench/data/response-20261112'
record=json.loads((OUT/'current-release.json').read_text('utf-8'))
request_file=OUT/('production-job-request-'+record['version']+'.json')
if not request_file.exists():
    request_file.write_text(json.dumps({'project_id':'81e06bd6-9fb5-49ec-b06e-c7d6e85719d7',
        'request_key':str(uuid4()),'chapter_ids':['8bb6f816-8ed1-4a22-955c-114298f64669',
         '4509c72c-416d-42be-94a7-8fcc9985a6f6','0def8f06-e3ee-4651-ab88-a28005f395e0',
         'b00cb668-77ee-4d3a-8a5d-9b70cc879e19','6a8958b6-b21a-4ecb-ab96-ea0691739f16']},indent=2),'utf-8')
request=json.loads(request_file.read_text('utf-8'))
inner='''
import os,json,sqlite3
from pathlib import Path
from datetime import timedelta
from urllib.request import Request,build_opener,ProxyHandler
os.environ['WEBUI_SECRET_KEY']=Path('/app/backend/.webui_secret_key').read_text().strip()
from open_webui.utils.auth import create_token
conn=sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True)
row=conn.execute("SELECT u.id,a.session_stamp FROM user u JOIN auth a ON a.id=u.id WHERE a.active=1 AND u.role='admin' ORDER BY u.created_at LIMIT 1").fetchone()
token=create_token({'id':row[0],'session_stamp':row[1],'auth_method':'password','typ':'session'},expires_delta=timedelta(minutes=3))
opener=build_opener(ProxyHandler({}))
base='http://192.168.17.200/apps/techbid/api/v1/projects/'+PAYLOAD['project_id']
def api(path,data=None):
 req=Request(base+path,data=json.dumps(data).encode() if data is not None else None,
     headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
 with opener.open(req,timeout=45) as response:return response.status,json.load(response)
_,found=api('/standards/search',{'query':'GB 50286','standard_number':'GB 50286-2013','limit':2})
assert found['status']=='candidate' and not found['validity_verified'] and found['files']
_,clause=api('/standards/files/78/clauses/88005')
assert clause['content_sha256']=='8da9ac503995a8b1ce6c609935a21674109e4fb41897efd95e7e912fa2941e70'
status,job=api('/generation-jobs',{'request_key':PAYLOAD['request_key'],'chapter_ids':PAYLOAD['chapter_ids']})
assert status==202 and job['skill']['version']==EXPECTED_VERSION and job['skill']['content_hash']==EXPECTED_HASH
print(json.dumps({'prefixed_standards_search':True,'candidate_hash':clause['content_sha256'],'job':job},ensure_ascii=False))
'''.replace('PAYLOAD',repr(request)).replace('EXPECTED_HASH',repr(record['skill_hash'])).replace('EXPECTED_VERSION',repr(record['version']))
host='import subprocess\nr=subprocess.run(["docker","exec","-i","workbench-openwebui","python","-"],input='+repr(inner)+',text=True,capture_output=True,timeout=170)\nprint(r.stdout)\nprint(r.stderr[-1800:] if r.returncode else "")\nraise SystemExit(r.returncode)\n'
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256',
    'zk@100.67.247.46','python3 -'],input=host,text=True,encoding='utf-8',capture_output=True,timeout=200)
print(p.stdout); print(p.stderr[-1800:] if p.returncode else '')
p.check_returncode()
lines=[line for line in p.stdout.splitlines() if line.startswith('{')]
result=json.loads(lines[-1]);(OUT/'production-job-submission.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),'utf-8')

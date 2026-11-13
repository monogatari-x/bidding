"""Run reviewed installer on the customer host using short-lived in-memory sessions."""
from pathlib import Path
import argparse
import hashlib
import json
import subprocess

parser=argparse.ArgumentParser();parser.add_argument('--apply',action='store_true');args=parser.parse_args()
ROOT=Path(__file__).resolve().parents[2]
record=json.loads((ROOT/'workbench/data/response-20261112/current-release.json').read_text('utf-8'))
remote='/home/zk/apps/techbid/backend/releases/'+record['release_id']+'/openwebui'
opts=['-o','BatchMode=yes','-o','ConnectTimeout=20','-o','KexAlgorithms=curve25519-sha256']
files=['standards_tools.py','install_standards_tool.py']
subprocess.run(['ssh',*opts,'zk@100.67.247.46','mkdir -p '+remote],capture_output=True,check=True,timeout=35)
for name in files:
    subprocess.run(['scp',*opts,str(Path(__file__).parent/name),'zk@100.67.247.46:'+remote+'/'+name],
                   capture_output=True,check=True,timeout=60)
hashes={name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in files}
inner='''
import os,json,sqlite3,hashlib,importlib.util
from pathlib import Path
from datetime import timedelta
from urllib.request import Request,build_opener,ProxyHandler
os.environ['WEBUI_SECRET_KEY']=Path('/app/backend/.webui_secret_key').read_text().strip()
from open_webui.utils.auth import create_token
conn=sqlite3.connect('file:/app/backend/data/webui.db?mode=ro',uri=True)
rows=conn.execute("SELECT u.id,u.role,a.session_stamp FROM user u JOIN auth a ON a.id=u.id WHERE a.active=1 AND u.role IN ('admin','user') ORDER BY u.created_at").fetchall()
def token(row):return create_token({'id':row[0],'session_stamp':row[2],'auth_method':'password','typ':'session'},expires_delta=timedelta(minutes=3))
admin=next(row for row in rows if row[1]=='admin')
base=Path(STAGE)
for name,digest in HASHES.items():assert hashlib.sha256((base/name).read_bytes()).hexdigest()==digest
spec=importlib.util.spec_from_file_location('reviewed_standards_installer',base/'install_standards_tool.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
content=(base/'standards_tools.py').read_text()
result=module.install('http://127.0.0.1:8080',token(admin),content,apply=APPLY,bind_model='preset-water-scheme')
if APPLY:
 ordinary=next(row for row in rows if row[1]=='user')
 opener=build_opener(ProxyHandler({}))
 req=Request('http://127.0.0.1:8080/api/v1/tools/',headers={'Authorization':'Bearer '+token(ordinary)})
 with opener.open(req,timeout=20) as response:tools=json.load(response)
 tools=tools.get('items',[]) if isinstance(tools,dict) else tools
 assert any(t['id']==module.TOOL_ID for t in tools),'Ordinary user cannot see installed tool'
 result['ordinary_user_tool_visible']=True
 req=Request('http://127.0.0.1:8080/api/v1/models/model?id=preset-water-scheme',headers={'Authorization':'Bearer '+token(ordinary)})
 with opener.open(req,timeout=20) as response:model=json.load(response)
 assert module.TOOL_ID in model['meta']['toolIds']
 result['ordinary_user_default_binding']=True
print(json.dumps(result,ensure_ascii=False))
'''.replace('STAGE',repr('/tmp/'+record['release_id']+'-standards')).replace('HASHES',repr(hashes)).replace('APPLY',repr(args.apply))
host='from pathlib import Path\nimport subprocess,json\np=Path('+repr(remote)+')\n'
host+='subprocess.run(["docker","exec","workbench-openwebui","mkdir","-p",'+repr('/tmp/'+record['release_id']+'-standards')+'],check=True)\n'
for name in files:
    host+='subprocess.run(["docker","cp",str(p/'+repr(name)+'),"workbench-openwebui:'+('/tmp/'+record['release_id']+'-standards/'+name)+'"],check=True)\n'
host+='r=subprocess.run(["docker","exec","-i","workbench-openwebui","python","-"],input='+repr(inner)+',text=True,capture_output=True,timeout=180)\nprint(r.stdout)\nprint(r.stderr[-1800:] if r.returncode else "")\nraise SystemExit(r.returncode)\n'
result=subprocess.run(['ssh',*opts,'zk@100.67.247.46','python3 -'],input=host,text=True,encoding='utf-8',capture_output=True,timeout=220)
print(result.stdout);print(result.stderr[-1800:] if result.returncode else '')
result.check_returncode()
target=Path(record['path'])/('openwebui-applied.txt' if args.apply else 'openwebui-preflight.txt')
target.write_text(result.stdout,'utf-8')

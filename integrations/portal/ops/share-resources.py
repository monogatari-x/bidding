import sqlite3,json,uuid,time,os
from pathlib import Path
from datetime import timedelta
import urllib.request,urllib.error
ROOT=Path('/app/backend/data'); out=ROOT/'portal-backups'/'20261110'
out.mkdir(parents=True,exist_ok=True);os.chmod(out,0o700)
c=sqlite3.connect(ROOT/'webui.db');c.row_factory=sqlite3.Row
backup=out/'before-sharing.db'
if not backup.exists():
 d=sqlite3.connect(backup);c.backup(d);d.close();os.chmod(backup,0o600)
def api(path,body=None,auth=None):
 headers={'Content-Type':'application/json'}
 if auth:headers['Authorization']='Bearer '+auth
 req=urllib.request.Request('http://127.0.0.1:8080'+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
 try:
  with urllib.request.urlopen(req,timeout=40) as res:return res.status,json.load(res)
 except urllib.error.HTTPError as e:return e.code,None
credentials = globals().get('ADMIN_CREDENTIALS') or {'email': os.environ['PORTAL_ADMIN_EMAIL'], 'password': os.environ['PORTAL_ADMIN_PASSWORD']}
status,session=api('/api/v1/auths/signin',credentials);assert status==200,('signin',status)
token=session['token']
raw_api=api
def api(path,body=None,auth=token):return raw_api(path,body,auth)
allowed=['团队共享库','院内经验库','水工规范资料库（版本待核）']
for row in c.execute('select id,name from knowledge').fetchall():
 if row['name'] not in allowed:continue
 status,data=api('/api/v1/knowledge/'+row['id']);assert status==200,('knowledge_read',status)
 grants=[{k:g[k] for k in ['principal_type','principal_id','permission']} for g in data.get('access_grants',[])]
 new={'principal_type':'user','principal_id':'*','permission':'read'}
 if new not in grants:grants.append(new)
 status,_=api('/api/v1/knowledge/'+row['id']+'/access/update',{'access_grants':grants});assert status==200,(row['name'],status)
 print('SHARED',row['name'])
status,data=api('/api/v1/models/model?id=deepseek-chat');assert status==200,status
model=data
grants=[{k:g[k] for k in ['principal_type','principal_id','permission']} for g in model.get('access_grants',[])]
new={'principal_type':'user','principal_id':'*','permission':'read'}
if new not in grants:grants.append(new)
status,_=api('/api/v1/models/model/access/update',{'id':'deepseek-chat','name':model['name'],'access_grants':grants});assert status==200,status
status,config=api('/api/v1/configs/models');assert status==200,status
if not (out/'model-defaults-before.json').exists():
 (out/'model-defaults-before.json').write_text(json.dumps(config));os.chmod(out/'model-defaults-before.json',0o600)
config['DEFAULT_MODELS']='deepseek-chat'
status,_=api('/api/v1/configs/models',config);assert status==200,status
print('DEFAULT deepseek-chat')
print('DONE sharing configured; no chat completions invoked')

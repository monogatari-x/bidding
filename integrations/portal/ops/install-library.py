"""Install reviewed resource bundle via native authenticated APIs. BUNDLE and CREDENTIALS supplied privately."""
import json,urllib.request,urllib.error,sqlite3,os
from pathlib import Path
out=Path('/app/backend/data/portal-backups/20261110-library');out.mkdir(parents=True,exist_ok=True);os.chmod(out,0o700)
c=sqlite3.connect('/app/backend/data/webui.db')
if not (out/'before-library.db').exists():
 d=sqlite3.connect(out/'before-library.db');c.backup(d);d.close();os.chmod(out/'before-library.db',0o600)
def api(path,body=None,token=None):
 h={'Content-Type':'application/json'}
 if token:h['Authorization']='Bearer '+token
 req=urllib.request.Request('http://127.0.0.1:8080'+path,data=json.dumps(body).encode() if body is not None else None,headers=h)
 try:
  with urllib.request.urlopen(req,timeout=60) as r:return r.status,json.load(r)
 except urllib.error.HTTPError as e:return e.code,e.read().decode()[:300]
status,session=api('/api/v1/auths/signin',CREDENTIALS);assert status==200,status
token=session['token']
for kind in ['prompts','skills','tools']:
 status,existing=api('/api/v1/'+kind+'/',token=token);assert status==200,(kind,status)
 items=existing.get('items',[]) if isinstance(existing,dict) else existing
 for item in BUNDLE[kind]:
  key='command' if kind=='prompts' else 'id'
  if any(x.get(key)==item[key] for x in items):print('EXISTS',kind,item[key]);continue
  status,result=api('/api/v1/'+kind+'/create',item,token)
  assert status==200,(kind,item[key],status,result)
  print('CREATED',kind,item[key])
# Shared resources remain read-only; do not grant Python tool authoring to ordinary accounts.
status,permissions=api('/api/v1/users/default/permissions',token=token);assert status==200,status
if not (out/'permissions-before.json').exists():(out/'permissions-before.json').write_text(json.dumps(permissions))
permissions['workspace']['prompts']=True
permissions['workspace']['skills']=True
status,_=api('/api/v1/users/default/permissions',permissions,token);assert status==200,status
print('ENABLED prompt/skill workspace access; tool authoring unchanged')

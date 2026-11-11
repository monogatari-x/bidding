"""Execute on production after supplying BASELINE; keeps concurrent OCR edits."""
from pathlib import Path
import subprocess, hashlib, shutil, os, ast
from uuid import uuid5, NAMESPACE_DNS
root=Path('/home/zk/apps/techbid/backend')
stage=Path('/home/zk/apps/workbench/releases/20261110-portal-r2')
backup=Path('/home/zk/apps/workbench/backups/20261110-portal-r2')
backup.mkdir(parents=True,exist_ok=True)
for f,digest in BASELINE.items():
 assert hashlib.sha256((root/'app'/f).read_bytes()).hexdigest()==digest, 'Concurrent change: '+f
 ast.parse((stage/'backend/app'/f).read_text())
count=subprocess.check_output(['docker','exec','bidpoc-pg','psql','-U','bid_poc','-d','bid_poc','-At','-c',"select count(*) from processing_tasks where status in ('queued','running');"]).decode().strip()
assert count=='0', 'Active tasks; restart deferred'
with (backup/'techbid-before-auth.sql').open('wb') as f:
 subprocess.run(['docker','exec','bidpoc-pg','pg_dump','-U','bid_poc','-d','bid_poc'],stdout=f,check=True)
os.chmod(backup/'techbid-before-auth.sql',0o600)
shutil.copy2(root/'.env',backup/'backend.env');os.chmod(backup/'backend.env',0o600)
for f in ['auth.py','config.py','main.py']:
 shutil.copy2(root/'app'/f,backup/f);shutil.copy2(stage/'backend/app'/f,root/'app'/f)
shutil.copy2(stage/'backend/app/workbench_auth.py',root/'app/workbench_auth.py')
updates={'BIDPOC_AUTH_MODE':'workbench','BIDPOC_WORKBENCH_TENANT_ID':str(uuid5(NAMESPACE_DNS,'techbid.workbench.design-institute')),'BIDPOC_WORKBENCH_TENANT_NAME':'设计院','BIDPOC_WORKBENCH_IDENTITY_URL':'http://127.0.0.1:8081/api/v1/auths/'}
lines=[l for l in (root/'.env').read_text().splitlines() if l.split('=',1)[0] not in updates]
lines += [k+'='+v for k,v in updates.items()]
(root/'.env').write_text(chr(10).join(lines)+chr(10));os.chmod(root/'.env',0o600)
subprocess.run(['tar','-czf',str(backup/'techbid-frontend-before-auth.tar.gz'),'-C','/www/wwwroot','techbid-dist'],check=True)
subprocess.run(['cp','-a',str(stage/'techbid-dist')+'/.','/www/wwwroot/techbid-dist/'],check=True)
subprocess.run(['chown','-R','www:www','/www/wwwroot/techbid-dist'],check=True)
subprocess.run(['docker','restart','bidpoc-app'],check=True)
print('auth deployed; OCR files preserved')

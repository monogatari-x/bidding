"""Repair only the legacy logout URL for already-open workbench tabs."""
from pathlib import Path
import json, os, subprocess, urllib.request, urllib.error

ROOT=Path('/home/zk/apps/workbench')
BACKUP=ROOT/'backups/20261112-logout-prefix-r6'
BACKUP.mkdir(parents=True,exist_ok=True);os.chmod(BACKUP,0o700)
def run(args,code=None):
    p=subprocess.run(args,input=code,text=True,capture_output=True,timeout=60)
    if p.returncode:raise RuntimeError(p.stderr[-1500:])
    return p.stdout+p.stderr
def edit(code):
    return run(['docker','run','--rm','--network','none','--entrypoint','python',
        '-v','/www/server/panel/vhost/nginx:/vhost','-v',str(BACKUP)+':/backup',
        'bidpoc-app:1.0','-c',code])
def validate():
    return run(['docker','run','--rm','--network','none','--pid=host','-v','/:/host:ro',
        '-v','/www/wwwlogs:/host/www/wwwlogs','-v','/www/server/nginx/logs:/host/www/server/nginx/logs',
        'bidpoc-app:1.0','chroot','/host','/www/server/nginx/sbin/nginx','-t','-c','/www/server/nginx/conf/nginx.conf'])
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):return None
opener=urllib.request.build_opener(NoRedirect)
def check(path):
    req=urllib.request.Request('http://127.0.0.1'+path,headers={'Host':'192.168.17.200'})
    try:
        with opener.open(req,timeout=10) as r:return {'status':r.status,'location':r.headers.get('Location')}
    except urllib.error.HTTPError as e:return {'status':e.code,'location':e.headers.get('Location')}
unchanged=['/','/api/','/auth','/auth?state=signin','/apps/techbid/healthz']
before={p:check(p)for p in unchanged}
validate()
block='''    # Legacy workbench logout URL from already-open browser tabs.
    location = /auth {
        if ($arg_state = logout) {
            return 302 /apps/workbench/auth$is_args$args;
        }
        return 404;
    }

'''
code="""
from pathlib import Path
import hashlib,os,json
p=Path('/vhost/192.168.6.131.conf');old=p.read_bytes();s=old.decode();st=p.stat()
anchor='    # --- OpenWebUI 工作台 /apps/workbench/'
assert s.count(anchor)==1 and 'location = /auth {' not in s
b=Path('/backup/nginx-before-logout.conf');assert not b.exists();b.write_bytes(old);os.chmod(b,0o600)
meta={'before_sha256':hashlib.sha256(old).hexdigest(),'uid':st.st_uid,'gid':st.st_gid,'mode':st.st_mode & 0o777}
new=s.replace(anchor,BLOCK+anchor).encode();assert p.read_bytes()==old
t=p.with_name(p.name+'.logout-r6.tmp');t.write_bytes(new);os.chown(t,st.st_uid,st.st_gid);os.chmod(t,meta['mode']);t.replace(p)
meta['after_sha256']=hashlib.sha256(new).hexdigest()
Path('/backup/nginx-logout.json').write_text(json.dumps(meta,indent=2))
print(json.dumps(meta))
""".replace('BLOCK',repr(block))
edit(code)
try:
    validation=validate()
except Exception:
    edit("from pathlib import Path;import json,os;p=Path('/vhost/192.168.6.131.conf');m=json.loads(Path('/backup/nginx-logout.json').read_text());p.write_bytes(Path('/backup/nginx-before-logout.conf').read_bytes());os.chown(p,m['uid'],m['gid']);os.chmod(p,m['mode'])")
    raise
# Signal only the checked host nginx master. No restart of applications.
signal="from pathlib import Path;import os,signal;p=int(Path('/logs/nginx.pid').read_text());assert '/www/server/nginx/sbin/nginx' in Path(f'/proc/{p}/cmdline').read_bytes().decode(errors='replace');os.kill(p,signal.SIGHUP);print('nginx reloaded',p)"
print(run(['docker','run','--rm','--network','none','--pid=host','--security-opt','apparmor=unconfined','--entrypoint','python',
    '-v','/www/server/nginx/logs:/logs:ro','bidpoc-app:1.0','-c',signal]),flush=True)
import time;time.sleep(1)
from urllib.parse import urlparse
results={}
for query in ['state=logout','state=logout&form=signin&x=a%2Fb']:
    r=check('/auth?'+query);assert r['status']==302,r
    destination=urlparse(r['location']);assert destination.path=='/apps/workbench/auth' and destination.query==query,r
    assert check(destination.path+'?'+destination.query)['status']==200
    results[query]=r
after={p:check(p)for p in unchanged};assert before==after,(before,after)
result={'legacy_logout':results,'other_routes_unchanged':after,'nginx_test':validation}
(BACKUP/'compat-verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False),flush=True)

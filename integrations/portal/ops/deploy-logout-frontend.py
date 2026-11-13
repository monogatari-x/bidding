"""Publish the isolated logout fix, preserving r5 and existing static chunks."""
from pathlib import Path
import hashlib,json,shutil,subprocess,tarfile,urllib.request

ROOT=Path('/home/zk/apps/workbench');STAGE=ROOT/'releases/20261112-logout-prefix-r6';BACKUP=ROOT/'backups/20261112-logout-prefix-r6'
source=ROOT/'build-src/src/lib/apis/auths/index.ts';new_source=STAGE/'src/src/lib/apis/auths/index.ts'
sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
baseline=json.loads((STAGE/'baseline.json').read_text())
assert sha(source)==baseline['source_before']
assert sha(ROOT/'frontend-build/index.html')==baseline['index_before']
log=(STAGE/'build.log').read_text(errors='replace')
assert 'Wrote site to "build"' in log and '✔ done' in log
build=STAGE/'src/build';assert (build/'index.html').is_file()
assert 'WEBUI_BASE_URL.replace' in new_source.read_text()
BACKUP.mkdir(parents=True,exist_ok=True)
assert not (BACKUP/'frontend-before-logout.tar.gz').exists()
with tarfile.open(BACKUP/'frontend-before-logout.tar.gz','w:gz') as t:t.add(ROOT/'frontend-build',arcname='frontend-build')
shutil.copy2(source,BACKUP/'auths-before.ts')
assert sha(source)==baseline['source_before'] and sha(ROOT/'frontend-build/index.html')==baseline['index_before']
files=[p for p in build.rglob('*') if p.is_file()]
# Resources first; switch entry HTML last. Preserve the bind-mounted directory
# inode and old immutable chunks used by tabs that are already open.
for p in sorted(files,key=lambda p:p.name.endswith('.html')):
    dest=ROOT/'frontend-build'/p.relative_to(build);dest.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dest)
shutil.copy2(new_source,source)
assert all(sha(ROOT/'frontend-build'/p.relative_to(build))==sha(p)for p in files)
req=urllib.request.Request('http://127.0.0.1/apps/workbench/',headers={'Host':'192.168.17.200','Cache-Control':'no-cache'})
with urllib.request.urlopen(req,timeout=15) as r:served=r.read()
assert hashlib.sha256(served).hexdigest()==sha(build/'index.html')
result={**baseline,'source_after':sha(source),'index_after':sha(build/'index.html'),'files_verified':len(files),
        'nginx_served_index_verified':True,'source_synced':True,'backup':str(BACKUP),'frontend_directory_inode_preserved':True}
(STAGE/'activation-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
print(json.dumps(result,ensure_ascii=False),flush=True)

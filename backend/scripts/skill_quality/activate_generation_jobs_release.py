"""Selective authorized release. No schema rollback or business-data replacement."""
from pathlib import Path
import argparse, ast, hashlib, json, os, shutil, subprocess, time, urllib.request

p = argparse.ArgumentParser(); p.add_argument('stage'); p.add_argument('--apply', action='store_true'); args = p.parse_args()
ROOT = Path('/home/zk/apps/techbid/backend'); STAGE = Path(args.stage).resolve()
assert STAGE.parent == ROOT / 'releases' and STAGE.name == '20261111-generation-jobs-r1'
r = json.loads((STAGE / 'release.json').read_text()); BACKUP = ROOT.parent / 'backups' / STAGE.name
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
emit = lambda event, **kw: print(json.dumps({'event': event, **kw}, ensure_ascii=False), flush=True)
def command(argv, input=None):
    result = subprocess.run(argv, input=input, text=True, capture_output=True, timeout=180)
    if result.returncode: raise RuntimeError(result.stderr[-2000:])
    return result.stdout
def python(code): return command(['docker', 'exec', '-i', 'bidpoc-app', 'python', '-'], code)
def sql(query): return command(['docker','exec','-i','bidpoc-pg','psql','-X','-q','-At','-v','ON_ERROR_STOP=1','-U','bid_poc','-d','bid_poc'], query).strip()
def digest(): return sql("SELECT count(*)::text||'|'||coalesce(md5(string_agg(id::text||md5(content_json::text||input_snapshot::text),'' ORDER BY id)),'') FROM chapter_revisions;")
def check_baseline():
    for rel, h in r['baseline_app'].items():
        assert (sha(ROOT / rel) if (ROOT / rel).exists() else None) == h, 'Concurrent change ' + rel
def web(code, writable=False):
    return command(['docker','run','--rm','--network','none','--entrypoint','python',
        '-v','/www/wwwroot/techbid-dist:/web'+('' if writable else ':ro'),
        '-v',str(STAGE)+':/stage:ro','-v',str(BACKUP)+':/backup', 'bidpoc-app:1.0','-c',code])
check_baseline()
for rel, h in r['app_files'].items():
    assert sha(STAGE/'release/backend'/rel)==h; ast.parse((STAGE/'release/backend'/rel).read_bytes())
for rel, h in r['frontend_files'].items(): assert sha(STAGE/'release/frontend/dist'/rel)==h
assert sql("SELECT count(*) FROM processing_tasks WHERE status IN ('queued','running');") == '0'
assert sql("SELECT count(*) FROM pg_stat_activity WHERE datname=current_database() AND pid<>pg_backend_pid() AND state IN ('active','idle in transaction');") == '0', 'A business request is still executing'
probe=json.loads(python("from app.services import skills;import json;s=skills.load_skill();print(json.dumps({'version':s['version'],'hash':s['content_hash']}))").strip().splitlines()[-1])
assert probe['hash']==r['skill_hash']
emit('preflight_ok', skill=probe, files=len(r['app_files']), apply=args.apply)
if not args.apply: raise SystemExit(0)
BACKUP.mkdir(parents=True, exist_ok=False); os.chmod(BACKUP, 0o700)
with (BACKUP/'database.sql').open('wb') as f:
    os.chmod(BACKUP/'database.sql', 0o600)
    subprocess.run(['docker','exec','bidpoc-pg','pg_dump','-U','bid_poc','-d','bid_poc'], stdout=f, check=True)
before_digest=digest()
protected_names=['.env','app/auth.py','app/workbench_auth.py','app/config.py','app/db.py','app/models.py',
    'app/services/processing.py','app/services/ocr_client.py','app/services/parse_docx.py',
    'app/services/docx_export.py','app/services/fonts.py','app/services/method_asset_render.py']
protected={rel:sha(ROOT/rel) for rel in protected_names if (ROOT/rel).exists()}
for rel in r['app_files']:
    if (ROOT/rel).exists():
        target=BACKUP/rel; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(ROOT/rel,target)
web("from pathlib import Path;import tarfile,hashlib,os; p=Path('/web/index.html');assert hashlib.sha256(p.read_bytes()).hexdigest()=="+repr(r['served_index_before'])+";t=tarfile.open('/backup/frontend-before.tar.gz','w:gz');t.add('/web',arcname='dist');t.close();os.chmod('/backup/frontend-before.tar.gz',0o600);os.chown('/backup/frontend-before.tar.gz',"+str(os.getuid())+','+str(os.getgid())+")")
check_baseline(); emit('backup_complete', backup=str(BACKUP), revision_digest=before_digest)
changed=False; frontend_changed=False
try:
    command(['docker','stop','--time','30','bidpoc-app']); check_baseline(); changed=True
    for rel in r['app_files']:
        target=ROOT/rel; target.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(STAGE/'release/backend'/rel,target)
    command(['docker','start','bidpoc-app'])
    for attempt in range(60):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8901/healthz',timeout=2) as f: health=json.load(f)
            if health['status']=='ok': break
        except Exception: time.sleep(.5)
    else: raise RuntimeError('Service did not become healthy')
    assert sql("SELECT count(*) FROM information_schema.tables WHERE table_schema='public' AND table_name='chapter_generation_jobs';")=='1'
    assert sql("SELECT count(*) FROM pg_indexes WHERE tablename='chapter_generation_jobs' AND indexname IN ('uq_generation_job_active','uq_generation_job_request');")=='2'
    check=json.loads(python("from app.main import app;from app.services import skills;import json;s=skills.load_skill();print(json.dumps({'hash':s['content_hash'],'routes':[p for p in app.openapi()['paths'] if 'generation-jobs' in p]}))").strip().splitlines()[-1])
    assert check['hash']==r['skill_hash'] and len(check['routes'])==3
    # Publish hashed assets before index; old chunks and directory inode stay intact.
    frontend_changed=True
    web("from pathlib import Path;import hashlib,json,shutil,os;root=Path('/web');owner=(root/'index.html').stat();r=json.loads(Path('/stage/release.json').read_text());assert hashlib.sha256((root/'index.html').read_bytes()).hexdigest()==r['served_index_before'];\nfor rel,h in sorted(r['frontend_files'].items(),key=lambda x:x[0]=='index.html'):\n src=Path('/stage/release/frontend/dist')/rel;dst=root/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst);os.chown(dst,owner.st_uid,owner.st_gid);os.chmod(dst,0o644)\n", True)
    req=urllib.request.Request('http://127.0.0.1/apps/techbid/',headers={'Host':'192.168.17.200','Cache-Control':'no-cache'})
    with urllib.request.urlopen(req,timeout=10) as f: served=f.read()
    assert hashlib.sha256(served).hexdigest()==r['frontend_files']['index.html'], 'Nginx served a different frontend'
    assert all(sha(ROOT/rel)==h for rel,h in r['app_files'].items())
    assert all(sha(ROOT/rel)==h for rel,h in protected.items())
    assert digest()==before_digest, 'Existing chapter revisions changed during activation'
    result={**r,'health':health,'backup':str(BACKUP),'runtime':check,'revision_digest_unchanged':before_digest,
            'protected_files_unchanged':list(protected),'actual_served_index_verified':True,'deployed':True}
    (STAGE/'activation-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    emit('activation_complete', files=len(r['app_files']), served_index=r['frontend_files']['index.html'], backup=str(BACKUP))
except Exception as exc:
    emit('activation_failed', error=str(exc))
    if frontend_changed:
        web("import tarfile;t=tarfile.open('/backup/frontend-before.tar.gz');\nfor m in t.getmembers():\n if m.isfile():m.name=m.name.removeprefix('dist/');t.extract(m,'/web',filter='data')", True)
    if changed:
        command(['docker','stop','--time','30','bidpoc-app'])
        for rel in r['app_files']:
            if (BACKUP/rel).exists(): shutil.copy2(BACKUP/rel,ROOT/rel)
            elif (ROOT/rel).exists(): (ROOT/rel).unlink()
        command(['docker','start','bidpoc-app'])
    raise

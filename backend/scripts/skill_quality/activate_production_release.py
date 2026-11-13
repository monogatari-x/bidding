"""Run on the authorized customer host; selective activation with narrow rollback."""
from pathlib import Path
import argparse
import ast
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import time
import urllib.request

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('release_dir')
parser.add_argument('--apply', action='store_true')
args = parser.parse_args()
ROOT = Path('/home/zk/apps/techbid/backend').resolve()
STAGE = Path(args.release_dir).resolve()
assert STAGE.parent == ROOT / 'releases', 'Unexpected release directory'
record = json.loads((STAGE / 'release.json').read_text())
assert STAGE.name == record['release_id']
BINDINGS = record.get('expected_bindings', {'项目总体方案': 'overall', '质量安全保障方案': 'quality_safety',
                                        '进度保障方案': 'schedule', '团队人员配置': 'personnel', '履约能力': 'capability'})
LEGACY_HASH = record.get('legacy_skill_hash', record['old_skill_hash'])
PAYLOAD = STAGE / 'payload'
BACKUP = ROOT.parent / 'backups' / record['release_id']
SKILL = ROOT / 'skills/water_design_v1'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
emit = lambda event, **values: print(json.dumps({'event': event, **values}, ensure_ascii=False), flush=True)


def run_python(code):
    result = subprocess.run(['docker', 'exec', '-i', 'bidpoc-app', 'python', '-'],
                            input=code, text=True, capture_output=True, timeout=340)
    if result.returncode:
        raise RuntimeError('Container verification failed: ' + result.stderr[-1600:])
    return json.loads(result.stdout.strip().splitlines()[-1])


def sql(text):
    result = subprocess.run(['docker', 'exec', '-i', 'bidpoc-pg', 'psql', '-X', '-q', '-At',
                             '-v', 'ON_ERROR_STOP=1', '-U', 'bid_poc', '-d', 'bid_poc'],
                            input=text, text=True, capture_output=True, check=True)
    return result.stdout.strip()


def revision_digest():
    return sql("BEGIN READ ONLY; SELECT count(*)::text||'|'||coalesce(md5(string_agg(id::text||md5(content_json::text||input_snapshot::text),'' ORDER BY id)),'') FROM chapter_revisions; COMMIT;")


def baseline_unchanged():
    for rel, expected in record['baseline_app'].items():
        path = ROOT / rel
        assert (sha(path) if path.exists() else None) == expected, 'Concurrent code change: ' + rel


def frontend_python(code, writable=False):
    result = subprocess.run(['docker', 'run', '--rm', '--network', 'none', '--entrypoint', 'python',
        '-v', '/www/wwwroot/techbid-dist:/web' + ('' if writable else ':ro'),
        '-v', str(STAGE) + ':/stage:ro', '-v', str(BACKUP) + ':/backup',
        'bidpoc-app:1.0', '-c', code], text=True, capture_output=True, timeout=120)
    if result.returncode:
        raise RuntimeError('Frontend activation failed: ' + result.stderr[-1400:])


def publish_frontend():
    if not record.get('frontend_files'):
        return
    frontend_python("from pathlib import Path;import tarfile,hashlib,os; p=Path('/web/index.html');"
        "assert hashlib.sha256(p.read_bytes()).hexdigest()==" + repr(record['served_index_before']) + ";"
        "t=tarfile.open('/backup/frontend-before.tar.gz','w:gz');t.add('/web',arcname='dist');t.close();"
        "os.chmod('/backup/frontend-before.tar.gz',0o600);os.chown('/backup/frontend-before.tar.gz',"
        + str(os.getuid()) + ',' + str(os.getgid()) + ")")
    frontend_python("from pathlib import Path;import hashlib,json,shutil,os;root=Path('/web');owner=(root/'index.html').stat();"
        "r=json.loads(Path('/stage/release.json').read_text());assert hashlib.sha256((root/'index.html').read_bytes()).hexdigest()==r['served_index_before'];\n"
        "for rel,h in sorted(r['frontend_files'].items(),key=lambda x:x[0]=='index.html'):\n"
        " src=Path('/stage/payload/frontend/dist')/rel;assert hashlib.sha256(src.read_bytes()).hexdigest()==h;"
        "dst=root/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(src,dst);os.chown(dst,owner.st_uid,owner.st_gid);os.chmod(dst,0o644)\n", True)
    request = urllib.request.Request('http://127.0.0.1/apps/techbid/', headers={'Host': '192.168.17.200', 'Cache-Control': 'no-cache'})
    with urllib.request.urlopen(request, timeout=10) as response:
        assert hashlib.sha256(response.read()).hexdigest() == record['frontend_files']['index.html']


baseline_unchanged()
for rel, expected in record['app_files'].items():
    assert sha(PAYLOAD / rel) == expected
    ast.parse((PAYLOAD / rel).read_bytes(), filename=rel)
for rel, expected in record['skill_files'].items():
    assert sha(PAYLOAD / 'skills/water_design_v1' / rel) == expected
if record.get('loader_hash'):
    assert sha(PAYLOAD / 'app/services/skills.py') == record['loader_hash']
container_stage = '/app/backend/' + STAGE.relative_to(ROOT).as_posix()
preflight = run_python(f'''
from pathlib import Path
import importlib.util, json
from app.services import skills as old
before=old.load_skill()
assert before['content_hash']=={record['old_skill_hash']!r}
archive=before['root']/'versions'/{record['old_version']!r}
assert old.hash_file_index(old.file_index({{'root':archive}}))=={record['old_skill_hash']!r}
spec=importlib.util.spec_from_file_location('release_skill_probe', {container_stage!r}+'/payload/app/services/skills.py')
module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
new=module.load_skill()
assert new['content_hash']=={record['skill_hash']!r}
expected={BINDINGS!r}
for title,key in expected.items():
 assert module.select_chapter_guidance(title,skill=new,section_key='scoring:4')['key']==key
 assert module.generation_for_chapter(new,title)['generation_brief']
from app.db import SessionLocal
from app.models import Chapter
from app.services import document_policy
from uuid import UUID
with SessionLocal() as db:
 for pid,count in {record.get('expected_live_projects',{})!r}.items():
  rows=db.query(Chapter).filter(Chapter.project_id==UUID(pid),Chapter.archived.is_(False),Chapter.level==1).all()
  assert len(rows)==count
  for c in rows:
   assert document_policy.kind(c.title,c.section_key)=='form' or module.select_chapter_guidance(c.title,skill=new,section_key=c.section_key), c.title
print(json.dumps({{'old_hash':before['content_hash'],'new_hash':new['content_hash'],'bindings':len(expected)}}))
''')
assert sql("SELECT count(*) FROM processing_tasks WHERE status IN ('queued','running');") == '0', 'Active parsing tasks'
if record.get('require_generation_jobs_idle'):
    assert sql("SELECT count(*) FROM chapter_generation_jobs WHERE status IN ('queued','running');") == '0', 'Active generation tasks'
if not record.get('code_only'):
    assert sql(f"SELECT count(*) FROM skill_versions WHERE skill_name='water_design_v1' AND version='{record['version']}';") == '0', 'Version already exists; inspect before replacing'
    assert not (SKILL / 'versions' / record['version']).exists(), 'Version archive already exists'
else:
    assert record['version']==record['old_version'] and record['skill_hash']==record['old_skill_hash']
emit('preflight_ok', **preflight, apply=args.apply)
if not args.apply:
    raise SystemExit(0)

protected_names = ['app/config.py', 'app/auth.py', 'app/main.py', 'app/db.py', 'app/models.py',
                   'app/services/processing.py', 'app/services/parse_docx.py', 'app/services/ocr_client.py',
                   'app/services/fonts.py', 'app/services/docx_export.py', 'app/services/method_asset_render.py',
                   'app/services/org_diagram.py', 'app/routers/chapters.py', 'app/routers/documents.py', '.env']
protected_names.extend(['app/services/chapter_research.py', 'app/services/research_tools.py'])
protected_names = [rel for rel in protected_names if rel not in record['app_files']]
protected = {rel: sha(ROOT / rel) for rel in protected_names if (ROOT / rel).exists()}
BACKUP.mkdir(parents=True, exist_ok=False)
os.chmod(BACKUP, 0o700)
with (BACKUP / 'database-before.sql').open('wb') as stream:
    os.chmod(BACKUP / 'database-before.sql', 0o600)
    subprocess.run(['docker', 'exec', 'bidpoc-pg', 'pg_dump', '-U', 'bid_poc', '-d', 'bid_poc'], stdout=stream, check=True)
before_revision = revision_digest()
old_skill_files = run_python("from app.services import skills;import json;print(json.dumps(skills.load_skill()['files']))")
assert set(old_skill_files) <= set(record['skill_files']), 'Release unexpectedly removes existing package files'
with tarfile.open(BACKUP / 'skill-before.tar.gz', 'w:gz') as archive:
    archive.add(SKILL, arcname='water_design_v1')
old_modes = {}
for rel in record['app_files']:
    path = ROOT / rel
    if path.exists():
        target = BACKUP / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        old_modes[rel] = path.stat().st_mode & 0o777
(BACKUP / 'before.json').write_text(json.dumps({'old_skill_files': old_skill_files, 'revision_digest': before_revision,
                                               'protected_files': protected, 'app_modes': old_modes}, indent=2))
baseline_unchanged()
assert sql("SELECT count(*) FROM processing_tasks WHERE status IN ('queued','running');") == '0'
if record.get('require_generation_jobs_idle'):
    assert sql("SELECT count(*) FROM chapter_generation_jobs WHERE status IN ('queued','running');") == '0', 'Active generation tasks'
emit('backup_complete', path=str(BACKUP), revision_digest=before_revision)
changed, stopped = False, False
try:
    subprocess.run(['docker', 'stop', '--time', '20', 'bidpoc-app'], check=True, capture_output=True)
    stopped = True
    baseline_unchanged()
    changed = True
    for rel in record['app_files']:
        target = ROOT / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PAYLOAD / rel, target)
        os.chmod(target, old_modes.get(rel, 0o644))
    for rel in record['skill_files']:
        target = SKILL / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(PAYLOAD / 'skills/water_design_v1' / rel, target)
    subprocess.run(['docker', 'start', 'bidpoc-app'], check=True, capture_output=True)
    stopped = False
    for attempt in range(40):
        try:
            with urllib.request.urlopen('http://127.0.0.1:8901/healthz', timeout=3) as response:
                health = json.load(response)
            if health.get('status') == 'ok':
                break
        except Exception:
            time.sleep(0.5)
    else:
        raise RuntimeError('Application did not become healthy')
    emit('service_healthy', health=health)

    verify = run_python(f'''
from pathlib import Path
from types import SimpleNamespace as S
from uuid import UUID
import hashlib,json
from app.services import skills,document_policy
from app.services.section_generation import professional_sections
from app.llm import quality_client
skill=skills.load_skill()
assert skill['content_hash']=={record['skill_hash']!r} and skill['version']=={record['version']!r}
for rel,digest in {record['app_files']!r}.items():
 assert hashlib.sha256((Path('/app/backend')/rel).read_bytes()).hexdigest()==digest
expected={BINDINGS!r}
for title,key in expected.items():
 assert skills.select_chapter_guidance(title,skill=skill,section_key='scoring:4')['key']==key
 fragment=skills.build_prompt_fragment(skill,title,section_key='scoring:4')
 assert '【本章专业指引：' in fragment and '【成稿要求】' in fragment
parts=professional_sections(skill,S(engineering_type='river'),S(title='项目总体方案',section_key='content:1'))
assert len(parts)==4 and len(parts[1]['subtopics'])==6 and parts[1]['guide']
legacy,error=skills.try_load_skill(engineering_type='water_supply')
assert error is None and legacy['content_hash']=={LEGACY_HASH!r}
assert skills.try_load_skill(engineering_type='river')[0]['content_hash']==skill['content_hash']
from app.db import SessionLocal
from app.models import Chapter
with SessionLocal() as db:
 rows=db.query(Chapter).filter(Chapter.project_id==UUID('81e06bd6-9fb5-49ec-b06e-c7d6e85719d7'),Chapter.archived.is_(False)).all()
 forms=[c for c in rows if document_policy.kind(c.title,c.section_key)=='form']
 assert len(rows)=={record.get('expected_project_chapters',15)!r} and len(forms)=={record.get('expected_project_forms',10)!r}
client=quality_client();result=client.chat('按用户要求简短回答。',[{{'role':'user','content':'请原样输出两个英文字母OK，除此之外不要输出其他内容。'}}],max_tokens=32)
assert result.model==client.expected_model
print(json.dumps({{'version':skill['version'],'status':skill['status'],'skill_hash':skill['content_hash'],
 'bindings':len(expected),'method_sections':len(parts[1]['subtopics']),'forms_excluded':len(forms),
 'water_supply_version':legacy['version'],'requested_model':client.model,'reported_model':result.model,
 'reply':result.text,'model_tokens':[result.input_tokens,result.output_tokens]}},ensure_ascii=False))
''')
    emit('runtime_verified', **verify)
    if record.get('response_verification'):
        response_check = run_python('''
from app.main import app
from app.services import proposal_requirements as p, skills
from app.services.standards_gateway import StandardsGateway
from app.db import SessionLocal
from app.models import Chapter
from app.services.chapter_generation import current_requirements
from uuid import UUID
import json
s=skills.load_skill();pid=UUID('81e06bd6-9fb5-49ec-b06e-c7d6e85719d7')
with SessionLocal() as db:
 pool=current_requirements(db,pid)
 rows=db.query(Chapter).filter(Chapter.project_id==pid,Chapter.archived.is_(False)).all()
 routed={c.title:[r.quote for r in p.select(c.title,pool,skill=s)] for c in rows if c.title in ('项目总体方案','质量安全保障方案','进度保障方案','团队人员配置','履约能力')}
 assert len(routed)==5
 assert any('24小时' in quote for quote in routed['项目总体方案'])
 assert any('顺延' in quote for quote in routed['进度保障方案'])
 assert any('在职证明' in quote for quote in routed['团队人员配置'])
 assert any('2023年1月1日' in quote for quote in routed['履约能力'])
paths=app.openapi()['paths'];assert '/api/v1/projects/{project_id}/standards/search' in paths
clause=StandardsGateway(timeout=12).get_clause(78,88005)
assert clause['status']=='candidate' and not clause['validity_verified'] and clause['text']
print(json.dumps({'routes':True,'requirements':{t:len(r) for t,r in routed.items()},'candidate_clause_hash':clause['content_sha256']}))
''')
        verify['response_check'] = response_check
    publish_frontend()
    registration = run_python(f'''
import json
from uuid import UUID
from app.db import SessionLocal
from app.models import User
from app.services import skills,audit
skill=skills.load_skill();assert skill['content_hash']=={record['skill_hash']!r}
with SessionLocal() as db:
 actor=db.get(User,UUID('99224adf-8fb4-51eb-ad9a-09c8e47fcb99'));assert actor and actor.enabled
 row=skills.ensure_initial_version(db,skill,actor)
 assert row.content_hash==skill['content_hash']
 if not {bool(record.get('code_only'))!r}:row.change_summary={record.get('change_summary','用户授权生产启用专业包；供水保留原包，不重生成既有章节。')!r}
 archive=skills.snapshot_current(skill)
 assert skills.hash_file_index(skills.file_index({{'root':archive}}))==skill['content_hash']
 event=audit.record(db,actor,{'code.acceptance_activation' if record.get('code_only') else 'skill.production_activation'!r},'skill_version',row.id,{{'release_id':{record['release_id']!r},'old_hash':{record['old_skill_hash']!r},'new_hash':skill['content_hash'],'source_candidate_hash':{record['source_candidate_hash']!r},'business_content_approved':False,'existing_chapters_regenerated':False}})
 db.flush();result={{'skill_version_id':str(row.id),'audit_id':str(event.id)}};db.commit()
 print(json.dumps(result))
''')
    assert revision_digest() == before_revision, 'Existing chapter revision set changed during activation'
    for rel, digest in protected.items():
        assert sha(ROOT / rel) == digest, 'Protected file changed: ' + rel
    result = {**record, 'verification': verify, 'registration': registration, 'health': health,
              'backup': str(BACKUP), 'existing_revision_digest_unchanged': before_revision,
              'protected_files_unchanged': list(protected), 'deployed': True}
    (STAGE / 'activation-result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2))
    emit('activation_complete', version=verify['version'], hash=verify['skill_hash'], backup=str(BACKUP))
except Exception as exc:
    emit('activation_failed', error=str(exc))
    if (BACKUP / 'frontend-before.tar.gz').exists():
        frontend_python("import tarfile;t=tarfile.open('/backup/frontend-before.tar.gz');\n"
            "for m in t.getmembers():\n if m.isfile():m.name=m.name.removeprefix('dist/');t.extract(m,'/web',filter='data')", True)
    if changed:
        subprocess.run(['docker', 'stop', '--time', '20', 'bidpoc-app'], capture_output=True)
        for rel in record['app_files']:
            saved = BACKUP / rel
            if saved.exists():
                shutil.copy2(saved, ROOT / rel)
            elif (ROOT / rel).exists():
                (ROOT / rel).unlink()
        with tarfile.open(BACKUP / 'skill-before.tar.gz') as archive:
            for rel in record['skill_files']:
                if rel not in old_skill_files and (SKILL / rel).exists():
                    (SKILL / rel).unlink()
            # This archive was created locally from this exact checked package.
            archive.extractall(SKILL.parent, filter='data')
        sql(f"BEGIN; UPDATE skill_versions SET status='retired' WHERE skill_name='water_design_v1' AND version='{record['version']}'; UPDATE skill_versions SET status='active' WHERE skill_name='water_design_v1' AND version='{record['old_version']}'; COMMIT;")
        subprocess.run(['docker', 'start', 'bidpoc-app'], check=True, capture_output=True)
        emit('rolled_back', version=record['old_version'], backup=str(BACKUP))
    elif stopped:
        subprocess.run(['docker', 'start', 'bidpoc-app'], check=True, capture_output=True)
    raise

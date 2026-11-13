"""Freeze the 1.6.2 service/deliverables fix; never writes production."""
from pathlib import Path
from datetime import datetime
import ast
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import yaml

BASE = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(BASE / 'backend'))
from app.services import skills

OUT = BASE / 'workbench/data/skill-fix-service-deliverables-20261111'
previous = json.loads((BASE / 'workbench/data/skill-deploy-20261111/production-activation-result.json').read_text('utf-8'))
release_id = datetime.now().strftime('20261111-skill162-%H%M%S')
release = OUT / release_id
payload = release / 'payload'
payload.mkdir(parents=True)
sha = lambda data: hashlib.sha256(data).hexdigest()
names = ['skills', 'document_policy', 'chapter_generation', 'outline_plan', 'tender_structure']
files = {'app/services/' + name + '.py': (BASE / ('backend/app/services/' + name + '.py')).read_bytes() for name in names}
baseline = {p: previous['app_files'][p] for p in files if p in previous['app_files']}
# This file was unchanged in 1.6.1; its inspected production bytes equal this exact commit.
baseline['app/services/tender_structure.py'] = sha(subprocess.check_output(
    ['git', 'show', 'db8800b4142749618c6aabfc979f7652c65707f4:backend/app/services/tender_structure.py'], cwd=BASE))
assert baseline['app/services/tender_structure.py'] == 'e6efa8ab73a7d0746a56aa55d5d0039784727353fad0dd8b69632c939e0843f6'
for rel, data in files.items():
    ast.parse(data, filename=rel)
    target = payload / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
candidate = skills.load_skill(root=BASE / 'backend/skill_candidates/20261111-service-deliverables-v162')
assert candidate['version'] == '1.6.2'
dest = payload / 'skills/water_design_v1'
for rel in candidate['files']:
    target = dest / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(candidate['root'] / rel, target)
manifest = yaml.safe_load((dest / 'manifest.yaml').read_text('utf-8'))
manifest.update(status='released', release_name='服务内容与成果要求生成修复1.6.2', release_date='2026-11-11',
                source_candidate_hash=candidate['content_hash'],
                release_notes='修正采购条款与目录混淆，补齐现有服务范围、成果及安全指引；目录保存前预检，不覆盖其他章节。')
(dest / 'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), 'utf-8')
staged = skills.load_skill(root=payload / 'skills')
assert [p for p in candidate['files'] if candidate['files'][p] != staged['files'][p]] == ['manifest.yaml']
record = dict(release_id=release_id, old_version='1.6.1', old_skill_hash=previous['skill_hash'],
              version='1.6.2', skill_hash=staged['content_hash'], source_candidate_hash=candidate['content_hash'],
              legacy_skill_hash='14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d',
              baseline_app=baseline, app_files={p: sha(data) for p, data in files.items()}, skill_files=staged['files'],
              expected_bindings={'项目总体方案': 'overall', '质量安全保障方案': 'quality_safety',
                                 '进度保障方案': 'schedule', '团队人员配置': 'personnel', '履约能力': 'capability',
                                 '服务内容': 'service_scope', '成果要求': 'deliverables', '安全责任要求': 'safety'},
              expected_project_chapters=18, expected_project_forms=10,
              change_summary='服务内容/成果要求422修复；采购条款分类、评分及格式文书来源抽取、保存前指引预检、分类篇幅。',
              source_scope='Five service files and river Skill only; no existing chapter mutation during activation.',
              user_deploy_authorized=True, business_content_approved=False, existing_chapters_regenerated=False,
              local_test_result='790 passed; complete backend suite')
operator = BASE / 'backend/scripts/skill_quality/activate_production_release.py'
ast.parse(operator.read_bytes())
record['operator_sha256'] = sha(operator.read_bytes())
shutil.copy2(operator, release / 'activate.py')
(release / 'release.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
with tarfile.open(release / 'payload.tar.gz', 'w:gz') as archive:
    for rel in ['payload', 'release.json', 'activate.py']:
        archive.add(release / rel, arcname=rel)
(OUT / 'current-release.json').write_text(json.dumps({'path': str(release), **record}, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'release_id': release_id, 'skill_hash': staged['content_hash'], 'candidate_hash': candidate['content_hash']}, ensure_ascii=False))

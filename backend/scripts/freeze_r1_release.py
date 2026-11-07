"""Freeze user-approved R1 release metadata; preserve all 1.5.56 business rules."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'r1-release'
assert not out.exists()
parent = skills.load_skill()
assert parent['version'] == '1.5.56' and parent['content_hash'] == '7b99ab44cc04fb77d39d556d226d8992582edcaa070757a081ff6d05ded2aedb'
original = skills.load_skill(root=base / 'candidate-1.5.56')
assert original['content_hash'] == parent['content_hash']
assert skills.hash_file_index(skills.file_index({'root': parent['root'] / 'versions/1.5.56'})) == parent['content_hash']
out.mkdir()
target = out / 'package'
shutil.copytree(parent['root'], target / parent['name'], ignore=shutil.ignore_patterns('versions', '__pycache__', '.pytest_cache'))
root = target / parent['name']
m = yaml.safe_load((root / 'manifest.yaml').read_text('utf-8'))
m.update(version='1.6.0', status='released', updated_at='2026-11-05',
    description='首个正式可用版本 R1：院内水利勘察设计技术标辅助编制，按项目资料生成并经专业校审使用。',
    description_notes='用户于2026-11-05明确将当前已采纳1.5.56登记为首个正式可用版本。R1保留该版本全部章节规则；本次只变更发布信息，不新增业务生成能力、不并入未验收安全候选57/58。已验证范围和后续工作见docs中的R1发布记录。',
    release_name='首个正式可用版本 R1', release_date='2026-11-05', release_base_version='1.5.56')
(root / 'manifest.yaml').write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
release = skills.load_skill(root=target)
diff = [n for n in set(parent['files']) | set(release['files']) if parent['files'].get(n) != release['files'].get(n)]
assert diff == ['manifest.yaml']
for field in ('system', 'generation_brief', 'generation_brief_chapters', 'generation_review_phrases', 'generation_evidence_review', 'chapters', 'rules', 'terminology', 'sources'):
    assert parent[field] == release[field], field
assert not (root / 'safety_sections.yaml').exists() and 'safety' not in release['chapters']
record = {'frozen_at': datetime.now(timezone.utc).isoformat(), 'release_name': 'R1', 'version': '1.6.0',
    'status': 'released', 'base_version': parent['version'], 'base_hash': parent['content_hash'],
    'content_hash': release['content_hash'], 'files': release['files'], 'changed_files': diff,
    'business_rules_byte_identical': True, 'business_generation_rerun': False,
    'model_required_for_business_content': 'deepseek-v4.1-flash', 'unaccepted_safety_candidates_included': False,
    'authorization': '用户明确要求将当前版本记录成正式的第一个可用版本，不是draft；已授权正式状态登记，不等于审批所有历史样稿可直接投标。',
    'consumer_service_sha256': {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path('app/services').glob('*.py'))}}
(out / 'release-manifest.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('FROZEN', release['version'], release['status'], release['content_hash'], 'only manifest changed')

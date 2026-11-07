"""D54: build candidate 1.6.1 from released R1 (1.6.0) plus the verified safety increment.

The increment is taken from the frozen 1.5.58 candidate, but only the files proven by the
58-vs-56 diff: chapters/11-safety.md and safety_sections.yaml, plus the manifest safety card
and its pre-writing brief scope.  All other chapters stay byte-identical to R1; the frozen
R1 root, R1 snapshot, 57 and 58 are never written.
"""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

R1_HASH = '14f97bc655ccf3ff04f16d090a7cd683d771c89c4b02a79a5b448f2767d57c6d'
C58_HASH = 'f13832e697ec73487e0a04f0d69a329ecb9dbf93ab090b47482ce3dd5380b1b4'
base = Path('var/quality/s2-implementation-2026-10-29')
r1_dir = Path('skills/water_design_v1/versions/1.6.0')
assert skills.hash_file_index(skills.file_index({'root': r1_dir})) == R1_HASH
assert skills.load_skill()['content_hash'] == R1_HASH
source58 = skills.load_skill(root=base / 'candidate-1.5.58')
assert source58['content_hash'] == C58_HASH

target = base / 'candidate-1.6.1'
assert not target.exists()
shutil.copytree(r1_dir, target / 'water_design_v1',
                ignore=shutil.ignore_patterns('versions', '__pycache__', '.pytest_cache'))
root = target / 'water_design_v1'

# Step 1: write the two proven increment files verbatim from frozen 58.
for rel in ('chapters/11-safety.md', 'safety_sections.yaml'):
    shutil.copyfile(base / 'candidate-1.5.58/water_design_v1' / rel, root / rel)

# Step 2: manifest - version/status/lineage plus the safety card and brief scope.
m = yaml.safe_load((root / 'manifest.yaml').read_text('utf-8'))
assert m['version'] == '1.6.0' and m['status'] == 'released'
for key in ('release_name', 'release_date', 'release_base_version'):
    m.pop(key, None)  # R1 release claims stay with the immutable 1.6.0 package
m.update(version='1.6.1', status='draft', updated_at='2026-11-05',
    description='Candidate: R1 released package plus the verified safety increment (draft, not adopted)',
    description_notes='D54: copied from R1/1.6.0 (released, content_hash '
        + R1_HASH + ') and merged only the safety increment proven by the 58-vs-56 diff: '
        'chapters/11-safety.md, safety_sections.yaml, the safety card and its pre-writing brief scope. '
        'The other 11 cards are byte-identical to R1. Draft; not adopted. Requires the fresh independent '
        'generation, professional review and export verification recorded in docs/transfer/2026-11-05-D54-*.')
assert all(c['key'] != 'safety' for c in m['chapters'])
m['chapters'].append({'key': 'safety', 'title': '勘察设计安全保证措施', 'file': 'chapters/11-safety.md',
    'keywords': ['勘察设计安全保证', '安全保证措施', '勘察作业安全', '勘测作业安全', '外业作业安全'],
    'outline_policy': 'refine_only'})
m['generation_brief_chapters'] = list(dict.fromkeys(list(m['generation_brief_chapters']) + ['safety']))
(root / 'manifest.yaml').write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')

# Step 3: verify the candidate is exactly R1 + increment, nothing else.
candidate = skills.load_skill(root=target)
r1 = skills.load_skill(root=Path('skills/water_design_v1/versions/1.6.0').parent.parent.parent)
assert r1['content_hash'] == R1_HASH and r1['root'].resolve() == Path('skills/water_design_v1').resolve()
changed = sorted(n for n in set(r1['files']) | set(candidate['files'])
                 if r1['files'].get(n) != candidate['files'].get(n))
assert changed == ['chapters/11-safety.md', 'manifest.yaml', 'safety_sections.yaml'], changed
assert set(candidate['files']) - set(r1['files']) == {'chapters/11-safety.md', 'safety_sections.yaml'}
for key, entry in r1['chapters'].items():
    assert candidate['chapters'][key]['content'] == entry['content'], key
    assert candidate['chapters'][key]['keywords'] == entry['keywords'], key
assert candidate['system'] == r1['system']
assert candidate['generation_brief'] == r1['generation_brief']
assert candidate['generation_review_phrases'] == r1['generation_review_phrases']
assert candidate['rules'] == r1['rules']
assert candidate['terminology'] == r1['terminology'] and candidate['sources'] == r1['sources']
assert candidate['generation_brief_chapters'] == list(r1['generation_brief_chapters']) + ['safety']
assert candidate['chapters']['safety']['content'] == (
    base / 'candidate-1.5.58/water_design_v1/chapters/11-safety.md').read_text('utf-8')
assert (root / 'safety_sections.yaml').read_bytes() == (
    base / 'candidate-1.5.58/water_design_v1/safety_sections.yaml').read_bytes()
assert candidate['version'] == '1.6.1' and candidate['status'] == 'draft'
assert len(candidate['chapters']) == 12

record = {'version': candidate['version'], 'status': candidate['status'], 'root': str(target.resolve()),
    'content_hash': candidate['content_hash'], 'parent_version': '1.6.0', 'parent_hash': r1['content_hash'],
    'parent_status': 'released', 'increment_source': 'candidate-1.5.58', 'increment_source_hash': C58_HASH,
    'changed_files_vs_r1': changed, 'added_files_vs_r1': sorted(set(candidate['files']) - set(r1['files'])),
    'chapter_cards': len(candidate['chapters']), 'files': candidate['files'],
    'adopted': False, 'business_accepted': False}
(base / 'candidate-1.6.1.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print('FROZEN', candidate['version'], candidate['status'], candidate['content_hash'])
print('changed', changed)

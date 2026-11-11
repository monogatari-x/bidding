import shutil
from pathlib import Path

import yaml

from app.services import skills


def test_declared_type_fallback_preserves_exact_legacy_package(tmp_path, monkeypatch):
    legacy = skills.load_skill()
    candidate_root = Path(__file__).resolve().parents[1] / 'skill_candidates/20261111-proposal-v161'
    root = tmp_path / 'skills'
    target = root / 'water_design_v1'
    shutil.copytree(candidate_root / 'water_design_v1', target)
    shutil.copytree(legacy['root'], target / 'versions' / legacy['version'],
                    ignore=shutil.ignore_patterns('versions', '__pycache__', '.pytest_cache'))
    path = target / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text('utf-8'))
    manifest['fallback_versions'] = {'water_supply': {'version': legacy['version'], 'content_hash': legacy['content_hash']}}
    path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), 'utf-8')
    monkeypatch.setattr(skills, 'SKILLS_DIR', root)

    river, error = skills.try_load_skill(engineering_type='river')
    assert error is None and river['version'] == '1.6.1'
    supply, error = skills.try_load_skill(engineering_type='water_supply')
    assert error is None and supply['content_hash'] == legacy['content_hash']
    assert supply['version'] == legacy['version']
    assert supply['fallback_from']['version'] == '1.6.1'
    assert '【本章适用的专业方法卡：' not in skills.build_prompt_fragment(supply, '项目总体方案')

    # An explicit candidate evaluation must not silently switch to a different pack.
    evaluated, error = skills.try_load_skill(root=root, engineering_type='water_supply')
    assert error is None and evaluated['version'] == '1.6.1' and not evaluated.get('fallback_from')

    # A changed archive must stop, not masquerade as the declared legacy package.
    old_system = target / 'versions' / legacy['version'] / 'system.md'
    old_system.write_text(old_system.read_text('utf-8') + '\nchanged archive\n', 'utf-8')
    refused, error = skills.try_load_skill(engineering_type='water_supply')
    assert refused is None and 'SKILL_FALLBACK_HASH_MISMATCH' in error

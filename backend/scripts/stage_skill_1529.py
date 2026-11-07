"""D40: overlay the personnel increment of 1.5.19 onto active 1.5.28 -> candidate 1.5.29.

Only personnel semantics are merged; 1.5.28's writing style/overview remains untouched.
"""
from pathlib import Path
import json
import shutil
import sys
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
BASE_HASH = '15f89239ab53d5984b309344879cdb8d5d3d4bbf45635f6f863748929d49b9ae'
PERSONNEL_HASH = 'fb75982ff75e08569528a7c2e61acff91101b6320be133c167ec50429d557fdf'
ORG_OLD = '矩阵式项目组织：公司技术委员会—项目组—专业组三级支撑。'
ORG_NEW = '矩阵式项目组织：可拟设技术咨询支撑、项目组与专业组；仅在单位资料支持时写已有公司技术委员会。'


def main():
    base = json.loads((OUT / 'candidate-1.5.28.json').read_text('utf-8'))
    assert base['content_hash'] == BASE_HASH
    assert skills.load_skill(root=base['root'])['content_hash'] == BASE_HASH
    source = OUT / 'candidate-1.5.19' / 'water_design_v1'
    assert skills.load_skill(root=OUT / 'candidate-1.5.19')['files']['chapters/06-personnel.md'] == PERSONNEL_HASH

    target = OUT / 'candidate-1.5.29'
    if target.exists():
        raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(OUT / 'candidate-1.5.28' / 'water_design_v1', target / 'water_design_v1')
    package = target / 'water_design_v1'

    # 1) standalone personnel card (verbatim 1.5.19 increment; no project/person/cert data)
    personnel = (source / 'chapters' / '06-personnel.md').read_text('utf-8')
    (package / 'chapters' / '06-personnel.md').write_text(personnel, encoding='utf-8')

    # 2) org card: only the D31 unsupported-technical-committee correction
    org_path = package / 'chapters' / '01-org.md'
    org = org_path.read_text('utf-8')
    assert org.count(ORG_OLD) == 1
    org = org.replace(ORG_OLD, ORG_NEW)
    org_path.write_text(org, encoding='utf-8')

    # 3) manifest: register the personnel card with refine_only
    manifest_path = package / 'manifest.yaml'
    manifest = yaml.safe_load(manifest_path.read_text('utf-8'))
    manifest.update(
        version='1.5.29',
        updated_at='2026-11-02',
        description_notes=(
            'D40 personnel incremental merge: standalone personnel card with refine-only '
            'outline, complete named table first, hierarchical headcount and contract-scope '
            'discipline; retains 1.5.28 overview and writing rules'
        ),
    )
    assert not any(c['key'] == 'personnel' for c in manifest['chapters'])
    manifest['chapters'].append(dict(
        key='personnel',
        title='拟投入的勘察设计人员',
        file='chapters/06-personnel.md',
        keywords=['拟投入的勘察设计人员', '勘察设计人员', '人员安排', '人员配置', '设计人员', '人员'],
        outline_policy='refine_only',
    ))
    manifest_path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')

    skill = skills.load_skill(root=target)
    guidance = skills.select_chapter_guidance('拟投入的勘察设计人员', skill=skill)
    assert guidance['key'] == 'personnel', guidance
    assert guidance['outline_policy'] == 'refine_only'
    record = dict(
        root=str(target.resolve()),
        version=skill['version'],
        content_hash=skill['content_hash'],
        files=skill['files'],
        parent='1.5.28',
        business_accepted=False,
        basis=(
            'D40 personnel incremental merge: standalone personnel card (complete named '
            '7-column table first, disjoint hierarchical headcount, professional background vs '
            'planned work, contract-scope discipline, refine_only outline) plus D31 '
            'unsupported-technical-committee correction in org card. Frozen candidate, not applied.'
        ),
    )
    (OUT / 'candidate-1.5.29.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'version': record['version'], 'content_hash': record['content_hash'],
                      'files': len(record['files']), 'guidance': guidance['key'],
                      'outline_policy': guidance['outline_policy']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

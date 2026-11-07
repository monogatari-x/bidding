"""D41: fork frozen candidate 1.5.29 -> candidate 1.5.30 (service-period stage separation).

Only the personnel card and the manifest change. 1.5.29 stays frozen as the in-chain
intermediate candidate; 1.5.28 stays the active root and is not touched. Nothing is applied.
"""
from pathlib import Path
import json
import shutil
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
PARENT_VERSION = '1.5.29'
PARENT_HASH = '8148bebf6b69db230359f32322426e4b40ab7534670f558304be16b1e18e35ab'
ROOT_HASH = '15f89239ab53d5984b309344879cdb8d5d3d4bbf45635f6f863748929d49b9ae'

OLD_RULE = '设计提交阶段与后续施工服务分列。'
NEW_SECTION = """
## 服务期限与阶段分列

招标给定的勘察设计文件提交期限只约束准备、勘察、设计到文件提交这一段，不得写成覆盖准备、勘察、设计、现场服务的全过程期限。施工配合与现场服务是独立阶段：另起句或另起段写明投入人员、启动条件和到岗方式，不并入勘察设计投入计划，不写成“服务期内保持稳定在岗”，也不写“现场服务不占用……期限之外的其他阶段”这类语义倒置句。

通用句式（按招标事实替换方括号内容；两句各自绑定来源，不共用一条期限依据）：
- 期限句只写文件提交：“本项目勘察设计服务期为〔招标给定天数〕日，自〔开始勘察设计通知载明的日期〕起算，用于完成勘察设计文件编制与提交。”
- 施工配合句独立成句：“设计文件提交后进入施工配合阶段，由〔岗位〕按发包人〔书面通知〕组织〔专业〕人员到场，配合设计交底、施工和验收。”

期限条款与施工配合的启动条件分别引用合同或招标文件对应条款；一条条款只支撑一个阶段，不把期限条款同时当作两阶段的依据。
"""


def main():
    parent = json.loads((OUT / ('candidate-' + PARENT_VERSION + '.json')).read_text('utf-8'))
    assert parent['content_hash'] == PARENT_HASH
    assert skills.load_skill(root=parent['root'])['content_hash'] == PARENT_HASH
    assert skills.load_skill()['content_hash'] == ROOT_HASH, 'active root changed'

    target = OUT / 'candidate-1.5.30'
    if target.exists():
        raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(OUT / 'candidate-1.5.29' / 'water_design_v1', target / 'water_design_v1')
    package = target / 'water_design_v1'

    # 1) personnel card: add executable service-period stage separation rule + generic patterns
    personnel_path = package / 'chapters' / '06-personnel.md'
    personnel = personnel_path.read_text('utf-8')
    assert personnel.count(OLD_RULE) == 1
    anchor = '## 完整骨架与人数核对'
    assert personnel.count(anchor) == 1
    personnel = personnel.replace(anchor, NEW_SECTION.strip() + '\n\n' + anchor)
    personnel_path.write_text(personnel, encoding='utf-8')

    # 2) manifest: neutral description, same chapter registration
    manifest_path = package / 'manifest.yaml'
    manifest = yaml.safe_load(manifest_path.read_text('utf-8'))
    manifest.update(
        version='1.5.30',
        updated_at='2026-11-02',
        description_notes=(
            'D41 personnel card service-period stage separation: the tender design-submission '
            'deadline covers document submission only; construction support / on-site service is '
            'expressed as an independent stage with its own staffing, start condition and source, '
            'with two generic pattern sentences and no whole-process or inverted wording. '
            'Retains the 1.5.29 personnel increment and 1.5.28 overview and writing rules'
        ),
    )
    assert manifest['chapters'][-1]['key'] == 'personnel'
    assert manifest['chapters'][-1]['outline_policy'] == 'refine_only'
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
        parent=PARENT_VERSION,
        business_accepted=False,
        basis=(
            'D41 service-period stage separation for the personnel card: the design-submission '
            'deadline is confined to document submission; construction support / on-site service '
            'is a separate stage with its own staffing arrangement, start condition and source; '
            'generic pattern sentences included; manifest description kept neutral. '
            'Frozen candidate, not applied. 1.5.29 remains a frozen in-chain candidate.'
        ),
    )
    (OUT / 'candidate-1.5.30.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'version': record['version'], 'content_hash': record['content_hash'],
                      'files': len(record['files']), 'guidance': guidance['key'],
                      'outline_policy': guidance['outline_policy']}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

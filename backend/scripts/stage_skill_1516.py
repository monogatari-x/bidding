"""D28 candidate 1.5.16: defensive-wording ban + expanded regional background guidance.

Copies frozen 1.5.14, never overwrites an existing candidate or the active skill.
"""
from pathlib import Path
import json
import shutil
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent = OUT / 'candidate-1.5.16'
    if parent.exists():
        raise RuntimeError('Frozen candidate exists')
    source = Path(skills.SKILLS_DIR) / 'water_design_v1'
    target = parent / 'water_design_v1'
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns('versions', '__pycache__', '.pytest_cache'),
    )

    # ---- manifest ----
    path = target / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text('utf-8'))
    manifest.update(
        version='1.5.16',
        updated_at='2026-10-30',
        description_notes=(
            'D28 style repair: ban defensive/hedging statements (STYLE_DEFENSIVE) and '
            'expand regional background themes (history/culture, natural resources, '
            'industry, policy, livelihood, social-economic data); candidate only'
        ),
    )
    path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')

    # ---- 00-overview.md ----
    path = target / 'chapters' / '00-overview.md'
    text = path.read_text('utf-8')
    text = text.replace(
        '1. 区域背景：概述区域特点及与项目的联系。',
        '1. 区域背景：先用一段综述县域位置、面积、人口和民族构成，再分主题写历史文化'
        '（建置沿革、红色文化）、自然资源（矿产、水能、生态）、产业特色（特色农业、文旅品牌）、'
        '政府政策（水利投入、乡村振兴、流域治理规划）、政绩民生（近年建设成就、脱贫巩固、'
        '城乡面貌、民生投入）和社会经济数据（地区生产总值、财政收入、城乡居民收入，注明统计年度）。'
        '历史文化与政绩民生只取与工程区相关的要点，不整段搬运统计公报。',
    )
    text = text.replace(
        '8. 工程规模：位置、治理起止、分段、建设内容和规模，以当前有效招标及澄清文件为准。',
        '8. 工程规模：直接写建设地点、治理河长、疏浚平整河道、新建堤防、基础加固及分段数值。'
        '总量与分段合计不一致时，如实并列并写清相差数值；不写“按招标文件载明”“以澄清为准”'
        '“须结合…确认”“不以任一口径替代”等防御性套话。',
    )
    text = text.replace(
        '9. 工程区现状及问题：按资料描述现有河道、堤岸、建筑物和防洪条件，区分既有调查结论与拟开展的核实工作；没有踏勘不得声称已现场查明。',
        '9. 工程区现状及问题：按资料正面描述现有河道、堤岸、建筑物和防洪条件；'
        '尚未掌握的内容写成实施阶段拟开展的调查、测量、地质勘察与水文复核工作，'
        '不写“尚缺乏”“现阶段不…判定”“资料依据不足”“需以…为依据”等防御性废话。',
    )
    text = text.replace(
        '## 文风规则（v1.1.0）',
        '## 文风规则（v1.1.1）',
    )
    text += (
        '\n\n## 防御性表述禁令（v1.1.1）\n\n'
        '- 不写“按招标文件载明”“须结合…确认”“以…为准”“不在本节预设”“系末位精度舍入所致”'
        '“以澄清为准”“不以任一…替代”“尚缺乏”“现阶段不…判定”“资料依据不足”“需以…为依据”。\n'
        '- 确定的信息直接陈述；不确定的不写进正文，列入内部待确认事项。评标人核对数据，不需要知道'
        '数据来自哪份文件；不要用来源声明代替事实。\n'
        '- 工程规模直接写数据与分段；工程区现状未掌握的内容写成实施阶段拟做的调查与复核。\n'
        '- 删掉防御性表述后，句子必须仍完整通顺；不能留下残句、空段或只有主语的碎片。\n'
    )
    path.write_text(text, encoding='utf-8')

    # ---- overview_sections.yaml ----
    path = target / 'overview_sections.yaml'
    sections = yaml.safe_load(path.read_text('utf-8'))
    for section in sections:
        if section['title'] == '区域背景':
            section['target_length'] = '4500—6500'
            section['point'] = (
                '以唯一二级标题“区域背景”起首：先用一段县域综述（位置、面积、人口、民族），'
                '再写历史文化、自然资源、产业特色、政府政策、政绩民生；随后以三级标题展开'
                '位置境域、地形地貌、气候、水文、资源及社会经济概况。社会经济写地区生产总值、'
                '财政收入、城乡居民收入等有统计年度和发布机构的数据。工程规模直接陈述数据与分段，'
                '不写防御性括号或“以…为准”。'
            )
            section['guide'] = (
                '每个主题应有实质内容，不能只有标题或“资料依据不足”。历史文化写建置沿革、'
                '红色文化中与工程区相关的要点；自然资源写矿产、水能、生态；产业特色写特色农业'
                '与文旅品牌；政府政策写水利投入、乡村振兴和流域治理；政绩民生写近年建设成就、'
                '城乡面貌和民生投入。社会经济数据必须有统计年度和来源，县域数据不得写成工程区实测。'
                '确定的信息直接陈述，不写“按招标文件载明/须结合…确认/以…为准/尚缺乏/现阶段不…判定”'
                '等防御性套话。'
            )
        if section['title'] == '工程概况':
            section['point'] = (
                '写工程位置、治理起止、分段及各建设内容规模。直接陈述数据：综合治理河长、'
                '疏浚平整河道、新建堤防、基础加固与分段值；总量与分段合计不一致时如实写明相差数值，'
                '不写“以澄清为准”“按招标文件载明”“须结合…确认”等套话。'
            )
        if section['title'] == '工程区现状':
            section['point'] = (
                '按已有资料正面说明河道、堤岸、既有建筑物、现有防洪能力和问题；未掌握的内容'
                '写成实施阶段拟开展的调查、测量、地质勘察与水文复核，不写“尚缺乏系统量化记录”'
                '“现阶段不…作出判定”“需以…为依据”等防御性废话。'
            )
    path.write_text(
        yaml.safe_dump(sections, allow_unicode=True, sort_keys=False, width=110), encoding='utf-8'
    )

    # ---- system.md ----
    path = target / 'system.md'
    text = path.read_text('utf-8')
    text = text.replace(
        '实质冲突保留两种口径并注明“以澄清为准”，只有末位精度内的差异才可称可能舍入，'
        '且已采用总控口径不等于算术闭合。',
        '实质冲突如实并列两种口径并写明相差数值，不写“以澄清为准/须结合…确认”等套话；'
        '末位精度内的差异直接按总量口径书写，不解释舍入原因。',
    )
    text = text.replace('## 七、文风规则（v1.1.0）', '## 七、文风规则（v1.1.1）')
    text = text.replace(
        '6. **呼应前情**：不重复前序章节已写过的表述与要点；确需呼应时用一句话点明所在章，不再展开。',
        '6. **呼应前情**：不重复前序章节已写过的表述与要点；确需呼应时用一句话点明所在章，不再展开。\n'
        '7. **禁防御性表述**：不写“按招标文件载明”“须结合…确认”“以…为准”“不在本节预设”'
        '“系末位精度舍入所致”“以澄清为准”“不以任一…替代”“尚缺乏”“现阶段不…判定”'
        '“资料依据不足”“需以…为依据”。确定的信息直接陈述，不确定的不写进正文；'
        '删掉这些表述后句子必须仍完整通顺。',
    )
    path.write_text(text, encoding='utf-8')

    # ---- record ----
    skill = skills.load_skill(root=parent)
    record = {
        'root': str(parent.resolve()),
        'version': skill['version'],
        'content_hash': skill['content_hash'],
        'files': skill['files'],
        'business_accepted': False,
        'purpose': 'D28 defensive style + expanded regional background acceptance candidate',
    }
    (OUT / 'candidate-1.5.16.json').write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    print(skill['version'], skill['content_hash'])


if __name__ == '__main__':
    main()

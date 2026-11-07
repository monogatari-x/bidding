"""Freeze candidate 1.5.40 for independent review; never change active/frozen roots."""
from pathlib import Path
import json
import shutil
import sys
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT = Path('var/quality/s2-implementation-2026-10-29')
VERSION = '1.5.40'


def replace(path, before, after):
    value = path.read_text('utf-8')
    assert value.count(before) == 1, (path, before)
    path.write_text(value.replace(before, after), 'utf-8')


def main():
    parent = skills.load_skill(root=OUT/'candidate-1.5.39')
    assert parent['content_hash'] == 'e27d16f9aee146da8b949645e641e463c9f3068d85c5d63c76c9b5d6761933bc'
    active = skills.load_skill()
    target = OUT/f'candidate-{VERSION}'
    assert not target.exists(), 'Frozen candidates cannot be overwritten'
    shutil.copytree(parent['root'], target/'water_design_v1')
    root = target/'water_design_v1'
    manifest = yaml.safe_load((root/'manifest.yaml').read_text('utf-8'))
    manifest.update(version=VERSION, updated_at='2026-11-04',
        description='Candidate: source-grounded site conditions, direct proposal prose, contract-specific stage boundaries and concrete suggestions',
        description_notes='D51 independent review candidate; not adopted. Same eleven cards and routing keywords as 1.5.39. Adds upfront writing and evidence rules; no source facts or names embedded.')
    (root/'manifest.yaml').write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), 'utf-8')
    with (root/'system.md').open('a', encoding='utf-8') as f:
        f.write('''

## 独立复核补充：现场条件、工作计划与成稿文风（1.5.40候选）

- 将已核实的项目现状与履约拟开展的工作分开。只有来源载明调查结论时，才写“已踏勘掌握”“资料复核表明”等完成时。计划调查直接写组织踏勘、核对断面、查明地下水条件及其提资用途。
- 区域的一般特点不能证明工程沿线每一处条件；没有现场依据时，用需要研究的具体问题和对应工作写实质内容，例如“勘探点沿堤线布置，查明地下水埋深及其对成孔、堤基渗流的影响”。不能断言地下水浅、成孔困难、软基存在，也不要再接“尚待核实”“不预设结论”来免责。
- 正文写工程事实或拟采取的动作。不要复述内部检查规则，不写“按招标文件载明”“按原始来源保留”“属来源口径差异，以澄清为准”“不编造数字”“不新增未经载明的部门”“不承诺未购买成果”等自证句。删去无实质信息的整句；有用部分改为具体做法、责任和成果。必要的合同接口、保密审批和真实数量冲突仍须准确交代。
- 合同数量冲突完整表述一次，保留总量、分段、差额及已确认的控制办法；后文只说明如何安排工作，不重抄整组工程量，不杜撰澄清，不以“以澄清为准”代替已经确认的控制办法。
- 交代其他章的接口时写具体岗位、提资和校审动作，不用“人员章”“接口指向某章”等内部称谓；需要正式交叉引用时用实际章节标题。不能为避免重复而把本章应回答的实质内容全推给其他章。
- 各项目的服务期与后续服务边界从本次合同和已核实事实确定。不得把某一项目的“提交期限与施工配合分列”照搬成所有合同的默认规定，也不得新增排除阶段。确已分列时，两阶段分别组织、按合同触发后续服务。
''')
    replace(root/'chapters/05-difficulty.md',
        '- 识别与分析节：写识别依据（招标文件、现场踏勘、资料复核）、分级方法与判定标准，不重复前三节已列条目。',
        '- 识别与分析节：区分已取得的招标资料与拟开展的现场踏勘、资料复核；有实际调查成果才陈述已完成。写分级方法与判定标准，不重复前三节已列条目。')
    replace(root/'chapters/05-difficulty.md',
        '- 不得编造地质条件、地层结构、地下水位、不良地质现象；没有勘察资料时只能写“待查明”。',
        '- 不得编造地质条件、地层结构、地下水位、不良地质现象。无现场资料时，正文写查明对象、勘探测试方法、对设计的影响与提资成果；具体资料疑点列内部问题清单，不用“地下水位浅、成孔困难”等通用经验冒充已知现状，不写“不预设结论”等免责声明。')
    replace(root/'chapters/08-measures.md',
        '- 期限口径：招标服务期只约束本单位完成勘察设计文件编制与提交的阶段；施工配合和现场服务是独立阶段，另写投入人员、启动条件和到岗方式，不并入服务期，也不写成覆盖全过程。',
        '- 期限与阶段：先核对本项目合同期限约束的是成果提交还是全过程服务。合同将文件提交期限与施工配合分列时，计划覆盖到成果提交，后续服务另写岗位、启动条件和到岗方式；合同另有规定时依其实际边界安排，不把其他项目的阶段划分套入。正文直接写期限与工作安排，不写取数过程。')
    with (root/'chapters/09-suggestions.md').open('a', encoding='utf-8') as f:
        f.write('''

## 建议的实质与表达（1.5.40候选）

- 每条建议围绕一个可改进环节，写清问题或约束、相对常规做法的具体改进、实施条件、责任岗位及对应效益。优先从分段接边、跨专业提资、测勘与设计协同、工程量核对中选择有资料依据的切入点。
- 常规的“按规范勘察、加强管理、建立台账”不足以单独构成合理化建议。说明如何减少重复采集、怎样前置交叉核验、哪一类接口返工可因此减少。只对这些可解释的作用作定性分析，不写未经测算的节约金额或压缩天数。
- 效益跟随相应建议逐条说明，末节只概括实施顺序、条件和核对办法；不再用一段抽象的质量、进度、安全、投资口号替代。
- 不编造已完成踏勘认识、现场问题或承诺发包人安排。以现有项目约束提出拟开展的改进，不用“按原始来源保留”“以澄清为准”“不编造数值”等编写过程句收尾。
''')
    replace(root/'chapters/10-followup.md',
        '人员章已把设计文件提交期限与施工配合阶段分开：招标给定的勘察设计文件提交期限只约束准备、勘察、设计到文件提交这一段；设计文件提交后进入施工配合阶段，由相应岗位按发包人通知组织专业人员到场并保持相对固定。本章沿用这一阶段划分与启动条件，只展开“服务事项如何组织、问题如何响应、变更与审查意见如何流转”，不改写阶段边界，不把施工配合并入设计提交期，也不写“服务期内保持稳定在岗”这类把两段合一的表述。',
        '先从当前项目有效合同和已核实的人员投入安排核对阶段边界。合同把成果提交期限与施工配合分列时，文件提交后按合同触发条件组织相关岗位到场并保持相对固定，后续服务围绕组织到场、现场问题、变更与审查意见处理展开；合同另有安排时使用其实际边界，不把某一样本的阶段划分作为所有项目通则。')
    with (root/'chapters/10-followup.md').open('a', encoding='utf-8') as f:
        f.write('''

## 直接写服务安排（1.5.40候选）

- 写由谁受理、何时触发、怎样组织、留下何种记录。用“现场人员由项目负责人从已列专业岗位中调度”说明衔接，不再接“不新增名单外人员、不新增未经载明部门”等防御句。
- 技术交底、施工现场服务、施工过程验收、竣工验收及试车试运行配合，逐项核对本次合同要求；合同已要求的事项按触发条件安排。不得漏掉条件性试运行义务，也不得将合同没有排除的工作自行判为未购买。
- 具体到场时间有合同数字就准确写；没有数字时写接到通知后的确认、调度与按通知节点到场，不写无所指的“约定时间”，不编小时数。
- 正文可直接陈述相关义务，条款编号只有确需定位且有准确来源时才引用，并将该定位句绑定source_ids及normative_requirement claim；纯工作方法不强制挂claim。
''')
    candidate = skills.load_skill(root=target)
    changed = sorted(p for p in candidate['files'] if candidate['files'][p] != parent['files'].get(p))
    assert set(changed) == {'manifest.yaml', 'system.md', 'chapters/05-difficulty.md',
                            'chapters/08-measures.md', 'chapters/09-suggestions.md', 'chapters/10-followup.md'}
    assert skills.load_skill()['content_hash'] == active['content_hash']
    record = {'version': VERSION, 'root': str(target.resolve()), 'content_hash': candidate['content_hash'],
              'parent_hash': parent['content_hash'], 'changed_files': changed,
              'adopted': False, 'business_accepted': False, 'active_unchanged': True,
              'files': candidate['files']}
    (OUT/f'candidate-{VERSION}.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
    print(json.dumps({k:v for k,v in record.items() if k!='files'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

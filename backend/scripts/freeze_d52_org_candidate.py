"""Freeze reusable org/discipline/production-control rules; no sample prose or names."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.52')
assert parent['content_hash'] == 'b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013'
target = base / 'candidate-1.5.53'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
p = root / 'manifest.yaml'
m = yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.53', updated_at='2026-11-05',
    description='Candidate: evidence-bound project organization, discipline responsibilities and production controls',
    description_notes='D52: source-derived organization/discipline/production workflow rules; project-adopted role projection remains separate from named personnel CVs and current availability. Frozen candidate; independent generation and export review pending.')
next(c for c in m['chapters'] if c['key'] == 'org')['outline_policy'] = 'refine_only'
p.write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
(root / 'chapters/01-org.md').write_text('''# 01 组织机构与岗位职责

## 本章目标与评委关注点

说明本项目怎样组织勘察设计，各专业具体承担什么、向谁提资、交什么成果，如何从任务策划走到校审交付。组织关系图、岗位职责、专业接口、人员安排应互相对应。内容深度体现在实际作业与责任接口，不能以通用管理口号、表态和几张空表代替专业职责。

## 推荐二级结构

1. 勘察设计机构设置与岗位关系
2. 项目负责人与专业岗位职责
3. 项目策划与专业协同
4. 设计输入与成果控制
5. 成果校审与验证确认
6. 问题纠正与后续衔接
7. 人员配置与保密管理

以上标题已覆盖本章职责，按题逐项补要点，不再追加机构框图、人员职责等近义小节。图和岗位表放首节；后面直接展开工作，不重复介绍图表会如何提交。

## 组织图和岗位表

- 优先使用本项目已采用的岗位清单。区分项目负责人、设计负责人、勘察负责人、各独立专业负责人及技术人员。专业不可因没有出现在泛化模板里就被合并省略。
- 实际输出表头含“岗位、上级岗位、职责”的组织关系表供程序绘图，每岗位一个节点；根岗位上级写“无”，其他上级必须逐字等于本表另一行的岗位。不能用“设计/勘察负责人”“各专业负责人”等组合或集合充当父节点，不得循环或自指。
- 管理层级按父子关系描述。质量、安全、进度、保密是职能，可由本项目相应岗位兼任，职能分类不是新增上下级，也不是凭空增加若干人。原图关系有明确来源时保留其专业分支，不把所有负责人机械挂到同一层。
- 姓名、职称和资格明细在专门人员章列示，本章写岗位和职责，不重复整份人员表，不编造谁兼何职或技术人员分组人数。已采用的历史表用于相应编制时点；当前在岗、资格有效、今天能投入，不能自动推定。
- 图、表与文字实际一致即可；不写“确保评委核对”“将编制正式图”“图表人一致”等编写者自证和交付打算。已经输出的图表不再列为“未编”。

## 岗位职责必须展开的实质内容

按项目类型、合同任务和输入的独立专业安排适配，逐专业写具体动作、向谁取得/交付什么及成果复核责任。用自然段或清楚的三级标题展开，不能只在组织表列岗位后就视为职责齐全。

- 项目负责人：任务组织、整体质量与安全责任、进度与资源调配、专业争议协调、对外联系、成果签发及履约交接；不把对外设计变更批准权包给本单位。
- 设计负责人：编制/组织专业设计大纲、输入评审、方案与技术标准协调、专业提资与会签、成果校审和外部意见落实。
- 勘察负责人：勘察工作统筹、外业组织与作业安全、记录/取样/试验质量、勘察成果汇总和向设计提资，配合基础验收。与地质专业负责人分清组织统筹和专业技术责任。
- 水工：针对工程的布置、挡水/护岸结构、基础与衔接设计，接收测量、地质、水文条件，比较适用结构，提交图纸、计算和工程量；河道防洪不带入供水管网等其他工程任务。
- 水文：水位/流量/降雨等资料复核、设计洪水及适用工况分析与合理性复核，向水工提供有基准和条件的水文成果；不在职责章虚构计算数值或承诺无关专题。
- 地质：地形地质调查、岸坡/堤基问题识别、勘探取样与参数建议、地下水及材料条件分析；未知现状写调查任务，不当作已证实地层。参数成果与勘察负责人、水工接口明确。
- 测量：控制资料与坐标高程基准、地形和河道断面、原始记录、独立检查及测量图/数据移交；保留原清单岗位称谓，“测量”与“测绘”不得写成两个无据人头。
- 水土保持：扰动范围和水土流失调查、措施布置、土石方/植被恢复等专业配合、图表与工程量、施工期技术服务及资料归档；有独立岗位时不能吞进泛称环境工作。
- 环境：现状资料收集、施工与工程布置的环境影响分析、环保措施和专业接口、审查答复及技术服务；不把主体工程等级确定交给环境专业，不自动新增独立环评服务采购。
- 造价：基础价格资料、专业工程量复核、方案投资比较、编制依据/定额取费及概算编制衔接；原任务可含投资估算原则，不能一见“估算”就判越界，也不擅自承诺额外阶段独立报告。
- 技术人员：按专业任务完成调查、计算、绘图和文本，自校后送独立校审，逐条落实意见，配合汇报答疑、后续服务及归档。不得由编制人兼作同一成果的独立校核人。

## 工作机制的完整路径

1. 策划启动：合同任务/阶段资料接收后，项目负责人组织踏勘和策划，形成工作大纲、专业分工、输入需求、质量控制点和交付计划，经适当技术评审后执行；修改按原职责复核发布。
2. 输入控制：合同及附件、既有成果、技术依据、测量/勘察/水文资料等分类核验，登记版本、基准、适用阶段及专业接收人；矛盾由提供方与接收专业协商并留下确认记录。
3. 成果评审：关键方案、参数及接口在成果审定前评审，形成意见、责任人、修改与复核记录；不凭空说公司已有某名称委员会、总监办或管理制度。
4. 输出控制：计算书、图纸、文本等与输入和同版专业条件一致，专业间会签，编制、校核、审核、审定分开，签署后发布与版本回收。
5. 验证和确认分开：不同人员/方法的复算、图表核对等是内部验证；外部审查/发包人确认按合同由有权主体组织。内部校审不当作发包人已批准。
6. 纠错闭合：问题登记、原因分析、责任分派、修改、复核、重新签发和归档；审查意见逐条回复，技术变更提交有权方按程序处理。本章交代组织衔接，不重复后续服务整章。

## 文风与边界

- 开头直接说明项目怎样组织，不写“本章将”“按某口径”“为满足评审”“依据不足”等过程说明。资料缺口入问题清单，正文不给免责段。
- 每段围绕具体岗位或流程动作展开，写出作业对象、交接和成果；不反复套“确保高效/闭环可追溯”等段尾，不将角色/记录字段变成没有谓语的长串名词。
- 项目既有公司部门、认证、资质、检查频次和数值承诺均须有依据；拟定内部岗位安排可以明确提出，但不得写成公司现有架构事实。
- 保密写授权、载体登记、对外传输、人员交接等本章管理动作，不扩写整段重复的保证措施；必要定密权限与技术限制仍应准确表达。
- 问题清单与当前正文一致：没有当前投入证明就保留该项，但不能无视已授权的人员输入而说“本项目没有人员资料”；已绘图、已纠正的文字不得继续当未处理缺口。
''', 'utf-8')
frozen = skills.load_skill(root=target)
assert frozen['chapters']['org']['outline_policy'] == 'refine_only'
for key in parent['chapters']:
    if key != 'org': assert frozen['chapters'][key]['content'] == parent['chapters'][key]['content']
assert frozen['generation_brief'] == parent['generation_brief'] and frozen['system'] == parent['system']
record = {'version': frozen['version'], 'root': str(target.resolve()), 'content_hash': frozen['content_hash'],
          'parent_hash': parent['content_hash'], 'files': frozen['files'], 'adopted': False, 'business_accepted': False}
(base / 'candidate-1.5.53.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), 'utf-8')
print(frozen['version'], frozen['content_hash'])

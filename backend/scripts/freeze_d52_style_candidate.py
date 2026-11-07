"""Freeze positive task instructions for the now-expanded org chapter."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills
base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.54')
assert parent['content_hash'] == '9456267930413e6e86ea08a4068c0793f5b27af7bc7a7ebca1d62f55ca271006'
target = base / 'candidate-1.5.55'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
p = root / 'manifest.yaml'; m = yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.55', description='Candidate: positive task wording for sectional organizational responsibilities',
    description_notes='D52: early 1.5.54 review found negative editorial constraints copied into professional duties. Rewrites section requirements as positive tasks and applies the existing upfront task-writing brief to org only in addition to its prior four chapter types. Overview/personnel remain excluded. Generation and acceptance pending.')
m['generation_brief_chapters'].append('org')
p.write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
p = root / 'organization_sections.yaml'; sections = yaml.safe_load(p.read_text('utf-8'))
sections[0]['point'] = '直接说明项目机构，项目负责人统筹设计与勘察两条专业主线。输出完整岗位、上级岗位、职责表覆盖输入的独立专业；根上级写无，其余父节点逐字对应独立行。技术人员是共享队伍，按设计/勘察任务划分作业组表示时，节点名称须唯一，文字说明按任务调配。正文以专业职责和交接结束，人员明细另由专门人员章给出。'
positive_duties = [
    '整体履约、策划、质量安全、进度资源、专业争议和对外联系，组织校审交付；设计变更经内部论证后提交合同有权主体处理。',
    '设计大纲、输入审查、技术标准协调、专业提资会签、成果校审和外部意见落实，向项目负责人汇报。',
    '勘察统筹、外业组织、安全与记录取样试验控制、成果汇总和向设计提资，地质专业承担调查解释与参数复核。',
    '防洪治理布置、堤防护岸及基础衔接，接收测量水文地质成果，形成结构图纸、计算书与工程量等交付。',
    '水文资料质量复核、适用工况分析、洪水成果计算与合理性检查，向水工提交带频率与基准条件的水位流量成果。',
    '调查堤基岸坡、安排勘探试验、分析地下水和材料条件，解释试验数据并形成附适用条件的岩土参数和处理建议。',
    '核验控制基准、组织地形与河道断面测量、保留原始记录、安排独立检查，将同基准同版的图形和数据交给设计。',
    '扰动范围和流失风险调查、土石方与防护恢复措施衔接、图表工程量、施工技术服务和资料归档，说明向相关专业的提资。',
    '环境现状资料、施工与布置影响分析、措施方案、向水工和施工组织专业提资，审查答复及技术服务。',
    '收集价格资料、复核工程量、比较方案投资、确定编制依据与定额取费，形成合同任务内的设计概算及相应接口成果。',
    '按专业任务调查计算绘图编文、自校、提交独立校核、落实修改、配合答疑与归档；由专业负责人安排与检查具体作业。',
]
for topic, point in zip(sections[1]['subtopics'], positive_duties): topic['point'] = point
sections[1]['point'] = '逐个三级标题展开实质自然段。每岗写本项目实物任务、输入或提资对象、成果及复核责任。各专业约150至250字，统筹岗位按实际职责展开；专业间职责和提资关系比空泛的质量表态更重要，岗位表仅作概览，详细职责在这里说明。'
sections[2]['point'] = '写任务启动、踏勘策划、工作大纲和交付计划形成、技术评审与发布、调整再审。按测量地质水文向水工提资、水工向造价提供工程量的实际接口说明先后与会签，例会用于解决具体问题。'
sections[3]['point'] = '各流程明确接收岗位、检核内容、专业交接和记录成果。发包人移交资料由项目组核验，合同任务内应取得的数据由相应专业调查、测量、勘探、试验或计算形成。'
sections[4]['point'] = '分别说明评审、分级校核、内部验证和外部确认的责任及记录。编制人自校后交独立人员校核，外部确认由合同有权主体组织；按实际流程正面表述。'
sections[5]['point'] = '按问题登记、原因分析、岗位分派、修改复核、重新签发和归档写实际流程。区分专业内、跨专业和涉及合同的升级处理，将施工配合及设计变更提交合同有权主体的衔接写清。'
sections[6]['point'] = '按工作阶段说明岗位投入、专业任务调配、替补与交接，项目负责人安排兼任管理职能。保密具体写岗位授权、载体登记、审批传输和离场交接。当前投入和资格证明的核验事项进入问题单，正文直接说明本项目拟定工作安排。'
lengths = ['600—900', '2200—3000', '600—900', '700—1000', '650—950', '450—750', '450—700']
for section, length in zip(sections, lengths):
    section['target_length'] = length
    section['writing_mode'] = '正文按岗位和工作流程直接展开，具体条件落实为调查、提资、计算和复核动作。提示里的编辑禁令、资料可信度判断及编写过程只在内部检查，输出给评标人的文字只保留工作安排和真实技术条件。'
    section['forbidden_phrases'] = ['按招标文件载明', '不另设无据', '不预设', '不在本岗位职责中', '不另行承诺', '不对尚未查明', '不固定归属', '本章不', '无据编制', '不单独设置固定']
p.write_text(yaml.safe_dump(sections, allow_unicode=True, sort_keys=False), 'utf-8')
frozen = skills.load_skill(root=target)
assert frozen['generation_brief'] == parent['generation_brief'] and frozen['system'] == parent['system']
(base / 'candidate-1.5.55.json').write_text(json.dumps({'version': frozen['version'], 'root': str(target.resolve()),
    'content_hash': frozen['content_hash'], 'parent_hash': parent['content_hash'], 'files': frozen['files'],
    'adopted': False, 'business_accepted': False}, ensure_ascii=False, indent=2), 'utf-8')
print(frozen['version'], frozen['content_hash'])

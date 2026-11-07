"""Extract the actual 1.5.55 professional review into reusable org rules."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills
base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.55')
assert parent['content_hash'] == 'c780446a98d6e8592c2d7e0fe53edbeb12da76774430d7c5612be861e82d8c7b'
target = base / 'candidate-1.5.56'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
p = root / 'manifest.yaml'; m = yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.56', description='Candidate: organizational responsibilities with contract and field-service boundaries',
    description_notes='D52: extracted from independent 1.5.55 human review: technical-input decisions versus contractual scope, design surveys versus construction staking, verified facilities versus interface investigation, qualified handover and emergency escalation. Requires a fresh independent chapter; not adopted.')
p.write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
p = root / 'organization_sections.yaml'; sections = yaml.safe_load(p.read_text('utf-8'))
sections[0]['point'] += ' 组织关系和职责是本项目拟定的工作安排，按proposed_method表达；采用清单中已给定岗位名称或数量时用实际source_id和historical_reference，不把拟定组织表标成公司已有能力的corporate_capability事实。表内技术人员的主报告关系与跨专业任务调配在文字中分别说明。'
sections[1]['subtopics'][3]['point'] += ' 衔接设施先以调查核实保护对象和影响条件的任务表达，确定建设内容以已有合同工程为对象。'
sections[1]['subtopics'][6]['point'] = '核验控制基准、组织设计所需地形和河道断面测量、保留原始记录并独立检查，提交同基准同版图形数据；施工阶段向相应责任单位移交控制资料、作技术交底并配合核对放样数据。'
sections[3]['subtopics'][0]['point'] += ' 技术资料差异由接收专业评估适用性并复核；涉及合同数量、范围或质量标准的实质差异，项目负责人组织核对和书面报送合同有权主体确认，保留已有效采用决定。'
sections[5]['point'] += ' 紧急安全或工程连续性事项先报告并协调有权主体处理，及时补齐登记记录；现场施工与监理的处置权限和设计人的技术配合分清，登记表用于统一跟踪。'
sections[6]['point'] += ' 岗位接替按资格、授权和在办任务书面交接，技术结论改变仍由当前承担责任的专业复核与审定人员按正常程序办理，明确谁接替、谁校核。'
for section in sections:
    section['forbidden_phrases'] += ['根岗位', '总控节点', '唯一发起载体', '仍由原专业负责人复核确认']
p.write_text(yaml.safe_dump(sections, allow_unicode=True, sort_keys=False), 'utf-8')
with (root / 'chapters/01-org.md').open('a', encoding='utf-8') as f:
    f.write('''
## 职责与合同权限的专业复核

- 设计测量用于本合同的控制、地形断面和设计定位，施工阶段提供控制资料、交底与放样数据复核配合。按实际责任主体分别组织，不能将施工承包人的现场放线作业直接承诺为设计单位工作。
- 技术输入的适用性选取与合同工程数量、范围、标准的改变是不同事项。前者由专业人员复核形成记录；后者核清差异后由项目负责人报送合同有权主体确认，已有有效采用决定保持。内部技术评审不替代合同变更程序。
- 未明确的建筑物和设施先作为调查、保护和衔接对象核实，工作范围据本次明确工程展开；不能从一般水利模板自动增加穿堤建筑物或其他设施建设任务。
- 人员离岗交接明确接替职责和当前复核/审定责任，按相应资格和授权办理；不把已经无法履职的原人员继续设为唯一复核人，也不杜撰替补已到位。
- 紧急安全问题先报告并协调有权主体处理，补齐记录后统一跟踪；统一登记表不能成为允许响应的唯一前置条件。
- 图形所需的根、节点、唯一等术语用于结构数据约束；正文直接写项目负责人及上下级职责，不介绍内部图形引擎或反复声明图表齐全。
''')
frozen = skills.load_skill(root=target)
assert frozen['system'] == parent['system'] and frozen['generation_brief'] == parent['generation_brief']
for key in parent['chapters']:
    if key != 'org': assert frozen['chapters'][key]['content'] == parent['chapters'][key]['content']
(base / 'candidate-1.5.56.json').write_text(json.dumps({'version': frozen['version'], 'root': str(target.resolve()),
    'content_hash': frozen['content_hash'], 'parent_hash': parent['content_hash'], 'files': frozen['files'],
    'adopted': False, 'business_accepted': False}, ensure_ascii=False, indent=2), 'utf-8')
print(frozen['version'], frozen['content_hash'])

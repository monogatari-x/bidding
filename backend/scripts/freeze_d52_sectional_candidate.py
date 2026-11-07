"""Freeze 1.5.54 with a scoped, source-derived org writing profile."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.53')
assert parent['content_hash'] == '45c3e8fca04bfbffc2b4dbce2033824e0858b9fc4c568adc5bec57d49b556072'
target = base / 'candidate-1.5.54'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
p = root / 'manifest.yaml'
m = yaml.safe_load(p.read_text('utf-8'))
m.update(version='1.5.54', updated_at='2026-11-05',
    description='Candidate: sectional organizational responsibilities and project production-control workflow',
    description_notes='D52 independent 1.5.53 failed: numeric roster labels lost the org table and all specialist responsibilities were compressed. Adds scoped org sectional profile and category-level technical-worker projection; numerical/source checks remain strict. Independent generation pending, not adopted.')
p.write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
profiles = [
    {'title': '勘察设计机构设置与岗位关系',
     'point': '直接说明项目机构和设计/勘察两条专业主线，输出完整岗位、上级岗位、职责表供绘图；覆盖输入中全部独立专业岗位。根为项目负责人，上级逐字匹配独立行。技术人员为共享作业岗位类别，按任务接受专业安排，不按原人员行号建节点，不虚构逐人专业分配或分组人数。不要写无据编制、不另设无据机构、图将绘制/提交等自证或防御句，不重列人数和姓名证号。'},
    {'title': '项目负责人与专业岗位职责', 'strict_structure': True,
     'point': '本节是专业职责主体，按下列三级标题逐岗写完整自然段，不把多个专业压成一句总述。每岗说明本项目实物任务、输入或提资对象、应形成成果和复核责任；参考章节卡逐项适配，避免只复述组织表，不计算具体设计值。各专业一般各有一段约150至250字，项目/统筹岗位可适当展开，不能靠重复管理套话增加长度。没有相应合同工作则说明其在主体设计中的接口任务，不承诺独立专题采购。',
     'subtopics': [
         {'title': '项目负责人', 'point': '整体履约、策划、质量安全、进度资源、专业争议与对外联系，组织校审交付；变更提交有权方处理，不冒称批准。'},
         {'title': '设计负责人', 'point': '设计大纲、输入审查、设计标准协调、专业提资会签、成果校审和外部意见落实，明确向项目负责人汇报。'},
         {'title': '勘察负责人', 'point': '勘察统筹、外业组织、安全与记录/取样/试验控制、成果汇总及向设计提资，与地质专业技术职责分开。'},
         {'title': '水工专业负责人', 'point': '防洪治理布置、堤防护岸及基础衔接，接收测量水文地质成果、结构与工程量等设计交付；不写供水管道任务。'},
         {'title': '水文专业负责人', 'point': '历史水文资料质量、适用工况、洪水成果和合理性复核、与水工堤顶和行洪分析接口，不造流量或频率。'},
         {'title': '地质专业负责人', 'point': '堤基岸坡调查、勘探试验与参数解释、地下水和材料调查、向水工提供带适用条件的建议，不说已发现具体地层。'},
         {'title': '测量专业负责人', 'point': '控制基准、地形和河道断面、观测原始记录和独立检查、图形/数据提资与版本基准对应，不把测量测绘当两个人头。'},
         {'title': '水土保持专业负责人', 'point': '扰动范围与流失风险调查、土石方和防护/恢复措施接口、图表工程量、技术服务与归档；与环境分别负责。'},
         {'title': '环境专业负责人', 'point': '现状资料、施工和布置的影响、措施方案和提资、审查答复及技术服务，不替水工定主体工程等级。'},
         {'title': '造价专业负责人', 'point': '价格依据、工程量复核、投资比较、定额取费与概算编制衔接，保留适用估算原则工作但不擅加独立阶段报告。'},
         {'title': '技术人员', 'point': '按专业任务调查计算绘图编文、自校、送独立校核、修改答疑和归档；不编逐人任务分配。'},
     ]},
    {'title': '项目策划与专业协同',
     'point': '写合同与任务启动、踏勘策划、工作大纲和交付计划形成/技术评审/发布，版本修改再审。专业提资先后关系和接收会签举实际例，例会只作为协调手段，不反复说明本章作用；不造已存在公司委员会或固定次数。'},
    {'title': '设计输入与成果控制', 'strict_structure': True,
     'point': '各流程明确谁接收、核什么、传给谁和留下什么记录；区分应由本单位调查计算取得的资料与发包人移交资料，不泛称资料待核。',
     'subtopics': [
         {'title': '输入资料接收与适用性核验', 'point': '合同附件、既有成果、技术依据和测量勘察水文资料，版本、阶段、坐标高程、质量与矛盾处理。'},
         {'title': '专业条件传递与会签', 'point': '测量/地质/水文向水工提资，方案与工程量向造价传递，条件变化反馈和同版复核。'},
         {'title': '成果输出与版本发布', 'point': '计算书图纸文本同版对应、签署和文件目录、发布登记及旧版回收，杜绝未经校审发布。'},
     ]},
    {'title': '成果校审与验证确认', 'strict_structure': True,
     'point': '评审、校核、验证、外部确认分别交代责任和记录，编制与独立校核分开，不以内部校审代表发包人批准。',
     'subtopics': [
         {'title': '关键成果评审与分级校审', 'point': '关键方案参数和接口在审定前审查，编制自校、独立校核、审核、审定与签发，意见逐条修改复核。'},
         {'title': '内部验证与外部确认', 'point': '异人/异法复算与图表核对属于内部验证；外部审查/发包人确认由有权主体按程序组织，本单位备齐文件并逐条答复。'},
     ]},
    {'title': '问题纠正与后续衔接',
     'point': '问题登记、原因分析、岗位分派、修改复核、重新签发和归档，说明专业内/跨专业/涉及合同的升级处理。施工配合和变更按有权方程序衔接，不重复后续服务章、不自定变更批准权。'},
    {'title': '人员配置与保密管理',
     'point': '写实际岗位的分阶段投入、专业任务调配、替补与资料交接，项目负责人组织落实兼任管理职能；资格和当前投入等真实待核事项放问题单。保密写岗位授权、载体与传输、人员离场交接等具体动作，避免本章/无据编制/不另设机构等反复自证，不重印姓名资格表。'},
]
(root / 'organization_sections.yaml').write_text(yaml.safe_dump(profiles, allow_unicode=True, sort_keys=False), 'utf-8')
with (root / 'chapters/01-org.md').open('a', encoding='utf-8') as f:
    f.write('\n## 专业正文生成与岗位类别\n\n按organization_sections逐节展开，岗位职责中的每个独立专业写成单独三级标题及实质自然段。技术人员行号不当管理节点，按岗位类别组织共享作业人员；组织关系表实际成图后不加待绘图说明。不要把“无据编制、不另设无据机构、不是当前已到位、不同阶段不可混用”等内部审阅说明写成段尾，直接写安排与实际流程。\n')
frozen = skills.load_skill(root=target)
for key in parent['chapters']:
    if key != 'org': assert frozen['chapters'][key]['content'] == parent['chapters'][key]['content']
assert frozen['system'] == parent['system'] and frozen['generation_brief'] == parent['generation_brief']
(base / 'candidate-1.5.54.json').write_text(json.dumps({'version': frozen['version'], 'root': str(target.resolve()),
    'content_hash': frozen['content_hash'], 'parent_hash': parent['content_hash'], 'files': frozen['files'],
    'adopted': False, 'business_accepted': False}, ensure_ascii=False, indent=2), 'utf-8')
print(frozen['version'], frozen['content_hash'])

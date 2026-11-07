"""Freeze safety-specific upstream rules from source comparison, not business prose."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills

base = Path('var/quality/s2-implementation-2026-10-29')
parent = skills.load_skill(root=base / 'candidate-1.5.56')
assert parent['content_hash'] == '7b99ab44cc04fb77d39d556d226d8992582edcaa070757a081ff6d05ded2aedb'
target = base / 'candidate-1.5.57'
assert not target.exists()
shutil.copytree(parent['root'], target / 'water_design_v1')
root = target / 'water_design_v1'
m = yaml.safe_load((root / 'manifest.yaml').read_text('utf-8'))
m.update(version='1.5.57', description='Candidate: safety-specific survey, design and emergency work instructions',
    description_notes='D53 source safety chapter p3044-p3327 compared with the generic current chapter. Adds safety guidance and opt-in sectional profile, with positive upfront writing rules and scope checks. Requires independent generation, professional review and export verification; not adopted.')
m['chapters'].append({'key': 'safety', 'title': '勘察设计安全保证措施', 'file': 'chapters/11-safety.md',
    'keywords': ['勘察设计安全保证', '安全保证措施', '勘察作业安全', '勘测作业安全', '外业作业安全'], 'outline_policy': 'refine_only'})
m['generation_brief_chapters'].append('safety')
(root / 'manifest.yaml').write_text(yaml.safe_dump(m, allow_unicode=True, sort_keys=False), 'utf-8')
(root / 'chapters/11-safety.md').write_text('''# 11 勘察设计安全保证措施

## 本章定位与成稿方式

针对本合同勘察测量、设计生产及现场技术服务，写能组织实施的安全措施。每项落实到作业对象、危险因素、行动步骤、责任岗位、停作或撤离条件、恢复核验和记录。正文直接写安排，先写作业和措施，再写检查记录；不能以“框架性内容、形成清单格式、按需要确定”等代替措施。已有工程范围可用于任务分区，但不重复铺陈规模数字或合同差异算式。

方法计划按proposed_method表达，不把拟采取的检查、防护和应急配置写成公司现有资质、库存或已现场落实的事实。已确定的人员和设备取实际授权资料；未知联系人、装备型号/数量、集合点及适用阈值放待确认事项。本章不重印实名资格表，不凭原稿部门名虚构本公司已有安全办或专职新增人员。

## 推荐二级结构

1. 安全责任与作业风险控制
2. 测量踏勘与临水岸坡作业安全
3. 钻探试验与作业场地安全
4. 防汛避险与应急处置
5. 勘察设计成果的安全控制
6. 办公生产与现场技术服务安全
7. 安全检查整改与文明环保

## 各主题应写的实质内容

- 责任与准备：项目负责人组织、勘察负责人落实外业、设计负责人落实成果安全、各专业负责人交底和复核；作业人员检查、报告和撤离职责明确。以实际岗位安排安全管理职能，书面落实监护人员，不把管理职能等同新增全职名额。进场风险辨识、条件检查、交底签认、联络试通及收工清点形成连续过程。
- 踏勘测量：临水观测先选安全岸上测站和路线，核水位变化与岸坡稳定；岸边防滑、隔离警示、合适的个体防护、同伴监护和救援准备写具体。水深流速不明、涨水或岸坡异常时退出危险区；需要涉水或船测时先另行落实作业方法、人员能力、防护和救援条件，不能把救生衣等同于允许下水。测杆、仪器与架空线路保持适用安全距离；具体电压/距离未核不写定值。道路交通、陡坡落石、雷雨及野外失联按实际作业场景处理。
- 钻探试验：孔位与地下/架空设施交叉核查、场地承载与排水、钻机安装稳定、防护隔离、机械回转和提升危险、停机断能后检修、用电检查、搬迁拆装及孔口防护/封孔恢复。钻探人员按岗位能力和适用资格组织；不把所有工种统一称特种作业，也不从行业模板追加坑探、爆破或水下作业。涉及特殊作业先按实际任务完成专项风险评价和作业条件确认。
- 应急：监测气象和水情预警、现场变化、上游来水信息；触发停作立即撤离到经踏勘确定的安全地点，点名、联络、警戒、报告及对外求援并行组织，不等内部审批才报警或救人。明确溺水、触电、坍塌及机械伤害的先期处置边界：救援先辨识环境和自身防护，及时联系专业力量，禁止盲目下水、入井或进入坍塌区施救。不得为抢物资让人员返回危险区。恢复先检查天气水情、场地设备与通道，责任岗位确认安全条件；行政或现场统一管制另按有权主体要求解除。合同书面补报时限不能写成允许等待的救援时限。
- 成果安全：以本次明确的堤防、疏浚和加固任务分析工程自身、施工操作和运行安全。说明调查输入、洪水/水力/地质及结构稳定与防护成果的接口复核；对施工安全重点部位在文件中标明危险因素、建议措施和交底事项，形成计算/图纸/说明对应的校审记录。未知设施作为调查与保护接口，不新增未经确认建设内容；现场安全技术服务不替代施工方施工组织和监理审批，也不把设计方写成对全工程发布停复工令的主体。
- 办公与现场服务：办公室消防、用电、疏散和设备安全；设计代表进入工地的进场教育、许可区域、防护、与现场统一管理协同及风险报告。发现与设计有关的异常，先采取人员避险和报告措施，及时组织专业核对、书面答复及受控修改；不是宣称设计人仅提建议即无安全责任。
- 检查文明环保：进场/班前/条件变化/收工和专项节点按风险组织检查，明确隐患责任、措施、完成要求、复查人与恢复确认；记录交底、检查、停作、整改、应急和成果安全校审。钻探泥浆/废水收集处置、噪声扬尘、道路及居民通行保护、撤场封孔和场地恢复；沉淀不等于取得排放许可，不能默认排河、排沟或接市政管网。按经批准的处置方式落实，不凭模板虚构当地接纳设施。

## 特殊情形与原稿取舍

有限空间不是河道项目默认既有工序。实际任务需进入时，写辨识/审批、隔离、先通风再检测、合格进入、全程监护、持续通风检测、中断后再核验、专业救援等条件；不把“通风若干分钟”当准入证明。不照搬通信机房、人孔、电磁辐射、无线天线和寻呼机操作段落，也不默认新增坑探、爆破、高塔作业。

原稿只能证明历史如何写，不能替代适用的法规/标准核验。安全规则的禁止盲目施救、危险区停作等是具体行动约束，保留；“不预设、不编造、不属于本章、以材料为准”等编辑免责不要抄入正文。公司劳动处罚、扣薪比例和未证明的企业制度不作承诺。历史样本按编制时点核标准版本，不用后来生效标准倒灌。标准号仅在已核验目录及实际适用范围内引用，不把推荐性标准整本称强制条文。

## 人工验收

- 专业审读分别核外业、钻探、成果、办公与设代及应急恢复，不以标题齐全或篇幅变长作为合格。
- 规则和资料先进入生成提示；后置短语检查只能补充，不能程序删去安全条件或业务正文来过关。
- 检查拟采取措施是否被错写为已发生事实、已具备装备或公司资质；核引用实际证明的对象，不以真实source_id代替语义核对。
- 安全具体距离、阈值、时限和作业数量如无可靠适用依据，保持在内部待核清单，不在正文捏造。
''', 'utf-8')

topics = [
    ('安全责任与作业风险控制', '落实项目、勘察、设计、各专业、现场监护与作业人员职责，写进场辨识、作业条件核验、交底、联络及收工清点，不虚构公司已有部门或已到位专职人员。'),
    ('测量踏勘与临水岸坡作业安全', '展开临水、陡坡、道路交通、架空线路和雷雨作业的路径选择、防护、监护、停止撤离与恢复核验；先选岸上安全方法，涉水/船测有专门组织条件，不把救生装备等同于允许冒险入水。'),
    ('钻探试验与作业场地安全', '展开孔位设施核查、场地稳定、钻机装拆搬迁、回转提升、断能检修、用电、孔口隔离与封孔恢复，按实际作业写检查责任和记录；不从模板追加坑探爆破或固定距离阈值。'),
    ('防汛避险与应急处置', '写预警收集、现场触发停作、撤离清点、警戒与同时报警求援，临水/触电/坍塌机械伤害先保护救援者；禁止盲目下水入井和返回险区抢物，复工前由责任岗位核实水情天气、场地设备、撤离通道及管制解除。不要等内部报告批准才急救。'),
    ('勘察设计成果的安全控制', '围绕已明确的河道堤防疏浚加固任务，写设计输入、洪水水力地质结构等接口校核、施工安全重点图文说明、独立校审和交底；不泛写条目框架，不代施工或监理审批专项方案，不授权设计方总指挥全工程停复工。'),
    ('办公生产与现场技术服务安全', '写室内消防用电疏散、设代进场许可和现场防护、遇到设计异常的人员避险报告、技术核对及受控修改。岗位协同与安全责任要实质，不写无责任的免责声明。'),
    ('安全检查整改与文明环保', '按进场班前、条件变化、收工和专项节点安排检查，隐患责任措施期限和复查恢复闭环；外业泥浆废水收集、噪尘、通行、封孔撤场恢复，不默认沉淀后可排河沟或市政管网；形成真实可执行记录。'),
]
sections = []
for title, point in topics:
    sections.append({'title': title, 'point': point + ' 每项写清风险、行动、责任、停作/恢复及记录；直接写本项目措施，不叙述生成过程或免责声明。拟定方法与已核事实分别标识，缺少联系人、装备或现场资料进open_questions，不在正文填占位。',
        'target_length': '600—1000',
        'writing_mode': '按风险实质展开，不凑篇幅，不重复工程规模和合同质量责任全文。安全禁令和技术条件保留；编辑免责不进入正文。',
        'forbidden_phrases': ['资料依据不足', '不在本节预设', '不预设无依据', '框架性内容', '形成配置清单格式', '以澄清为准', '本章不', '本节不']})
(root / 'safety_sections.yaml').write_text(yaml.safe_dump(sections, allow_unicode=True, sort_keys=False), 'utf-8')
candidate = skills.load_skill(root=target)
assert candidate['system'] == parent['system'] and candidate['generation_brief'] == parent['generation_brief']
for key in parent['chapters']:
    assert candidate['chapters'][key]['content'] == parent['chapters'][key]['content']
(base / 'candidate-1.5.57.json').write_text(json.dumps({'version': candidate['version'], 'root': str(target.resolve()), 'content_hash': candidate['content_hash'], 'parent_hash': parent['content_hash'], 'files': candidate['files'], 'adopted': False, 'business_accepted': False}, ensure_ascii=False, indent=2), 'utf-8')
print(candidate['version'], candidate['content_hash'])

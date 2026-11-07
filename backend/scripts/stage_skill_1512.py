"""由整章独立审读生成候选；不修改此前冻结候选或活动规则包。"""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent=OUT/'candidate-1.5.12'
    if parent.exists():raise RuntimeError('Frozen candidate exists')
    old=skills.load_skill(root=OUT/'candidate-1.5.11');target=parent/'water_design_v1'
    shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';manifest=yaml.safe_load(p.read_text('utf-8'))
    manifest.update(version='1.5.12',updated_at='2026-10-30',description_notes='D25 full-body review: investigation responsibility, comparison levels, hydraulic boundaries, soil conservation, software resources and qualified independent checking; awaiting DeepSeek and acceptance')
    p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    p=target/'river_methods.yaml';methods=yaml.safe_load(p.read_text('utf-8'))
    old_line='天然建材仅在合同需要时展开，说明质量、储量、运距及开采条件的调查验证，不能把疏浚料直接认定为填筑料。'
    assert old_line in methods['工程地质勘察与试验']
    methods['工程地质勘察与试验']=methods['工程地质勘察与试验'].replace(old_line,
        '设计采用天然建材或再利用料源时，按本阶段设计需求调查验证质量、可供量、运输及利用条件；不能因合同未单列就省去正常设计必需的核验，也不能把疏浚料直接认定为填筑料。独立料场勘查报告或储量专题等单独采购成果另按实际合同确认。')
    methods['疏浚与既有工程衔接']=methods['疏浚与既有工程衔接'].replace('施工单位负责施工组织、现场作业','施工单位负责实施性施工组织、现场作业').replace('独立监测或审批停复工','无合同依据的独立监测或审批停复工').replace('或独立监测。确属本合同','或无合同依据的独立监测。确属本合同')
    additions={
      '河道水力分析与水面线工作方案':'流态判别应有具体路径：按流量与断面求平均流速，按过水面积与水面宽度求水力深度，以弗劳德数结合实际控制关系判断，不只凭底坡或地貌。已知水位或可靠控制关系可以作为对应控制断面的边界；估算正常水深等边界应按流态向适用方向扩展河段并验证起算条件对研究区的影响，不能一律要求边界在控制断面之外。提资写实际专业和数据责任，不写“章节不承担职责”等内部编写纪律。',
      '结构稳定与渗流复核安排':'缺失输入按测量、水文、勘察、结构荷载等各自责任专业组织核验，不能把所有资料一律列为勘察补充。独立校核人应具备被校核专业的技术能力，跨专业会签另行落实。',
      '疏浚与既有工程衔接':'设计施工组织属于正常设计工作，与施工单位的实施性组织和现场作业分开；监测方案建议、独立监测和按约现场服务区分任务属性，按实际合同落实，不能无据承诺或绝对排除独立监测。',
      '排涝与穿堤建筑物设计':'系统排水方案与单体建筑物结构型式按层级分别比较，可在同一张表明确分组，不能混作同层互斥候选。设计内涝过程与外河水位过程应按洪雨遭遇、适用标准和资料条件选择组合，不能默认同频率即峰值同时发生。',
      '施工组织与导流设计':'导流布置、分期分段、围堰材料/结构和是否允许过水是不同决策维度，先定工况与比较层级，不把包含关系或不同维度硬凑为互斥候选。临时工程另定标准和工况，但仍须核验对永久结构和保护对象的影响；施工期兼用永久结构按相应工况验算，不能宣称永久安全不约束临时方案。未见建设控制工期资料时写接收核查及缺项处理，不断言实际尚未获批。设计施工组织应先按工程量、工艺、窗口和场地论证施工机械类型、能力及资源需求，再与承包人实施配置衔接；不等承包人报出现有机械才开展设计，也不把本单位勘察设计设备表当施工机械配置。',
      '水土保持工作方案':'按编制时点核验责任范围定义，适用GB 50433-2018时按永久征地、临时占地及其他使用与管辖区域等资料界定，不套用旧版项目建设区加直接影响区的分类；周边可能受到的影响仍需分析，不能以取消旧分类为由不管场外影响。土壤流失预测按扰动地表类型、侵蚀机理、预测单元和时段选择适用测算方法，调查参数并分析不确定性；类比用于有适用依据的参数和量级校核，不能以缺资料为由万能替代测算。SL773-2018为生产建设项目土壤流失量测算导则，GB/T51240-2018为监测与评价标准，名称编号不可互换；未核公式系数不得装作已核。',
      '工程概算与经济评价':'正常设计所需概算和技术经济比较不因独立专题归属不明而取消；经济评价报告是否独立提交按实际合同、审批阶段及既有成果明确，正文、成果表和交付说明必须一致，不在表格中又自动增加独立报告。',
      '勘察设计设备配置与使用安排':'软件授权与实体设备分开理解。软件清单数量不是硬件台数或单作业面上限，应按真实授权节点、并发和部署条件安排。原设备名型存在疑点时保留原值并核对资料后匹配任务，不按疑字或陌生型号猜测水文、桩基等具体功能；名型与任务需求、量程精度的适配须有依据，不能编出能力。',
      '专业接口与成果校审交付':'编制与校核应由不同实际人员完成，校核人须具备相应专业能力；其他专业负责人可按接口会签，但职务名称本身不证明有独立校核该专业计算的能力。共同编制成果也需明确未参与相应成果编制的合格校核人；审核审定按本单位制度及成果要求安排，不为所有项目虚设固定人数。成果矩阵对独立专题的属性与正文一致。'
    }
    for title,note in additions.items():
        if title not in methods:raise RuntimeError('Unknown method: '+title)
        methods[title]+='\n'+note+'\n'
    p.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    with (target/'system.md').open('a',encoding='utf-8')as f:
        f.write('\n## 正常设计责任与条件表达\n正常设计必需的输入核验和技术经济论证按设计需要组织；独立采购成果另按合同，不用合同不明确免除正常工作。缺少本轮输入不等于现实未取得批准或缺乏资格。不同维度分层比较，可同表分组但不混作互斥候选。原资源字段忠实保留后，新增能力解释也须有据；软件授权数量不当作硬件台数。专业校核需相应能力且独立于编制，接口会签不能代替校核。上述要求适用于正文、表格和交付清单。\n')
    catalog=json.loads(Path('../docs/transfer/2026-10-30-D25-补充规范核验数据.json').read_text('utf-8'))
    (target/'checked_standard_catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2),encoding='utf-8')
    p=target/'river_methods_sources.json';provenance=json.loads(p.read_text('utf-8'))
    provenance.update(version='1.5.12',d25_full_body_review='docs/transfer/2026-10-30-D25最终正文审读与下一候选裁定-GPT.md',
                      limited_standard_verification='docs/transfer/2026-10-30-D25-补充规范核验数据.json')
    p.write_text(json.dumps(provenance,ensure_ascii=False,indent=2),encoding='utf-8')
    skill=skills.load_skill(root=parent)
    record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True}
    (OUT/'candidate-1.5.12.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(skill['version'],skill['content_hash'])


if __name__=='__main__':main()

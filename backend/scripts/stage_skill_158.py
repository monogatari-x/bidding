"""D24：由独立裁定形成候选，保留旧候选，不生成业务正文。"""
from pathlib import Path
import sys,json,shutil,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills

OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent=OUT/'candidate-1.5.8'
    if parent.exists():raise RuntimeError('Never overwrite frozen candidate')
    previous=skills.load_skill(root=OUT/'candidate-1.5.7')
    target=parent/'water_design_v1';shutil.copytree(previous['root'],target)
    manifest=yaml.safe_load((target/'manifest.yaml').read_text('utf-8'))
    manifest.update(version='1.5.8',status='draft',verified_design_basis=True)
    (target/'manifest.yaml').write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    methods=yaml.safe_load((target/'river_methods.yaml').read_text('utf-8'))
    additions={
      '资料复核与现场踏勘':'''按资料来源、页码或成果定位、版本与形成时间、空间范围、高程基准、采用状态、取得责任、接收专业及提资节点建立资料矩阵。发包人移交、我方收集调查、外部审批前提分列取得路径，正常资料获取是履约工作而非新增委托。沿线踏勘记录河势、现状缺陷、建筑物与料场交通，形成问题位置/影像/需补测补勘/负责专业的记录。成果按河段核对，与测量、地质、水力分段衔接，经专业复核后按实际设计依赖移交，不编造具体提交日。''',
      '堤线堤型与地基处理方案比选':'''以共同防洪标准、保护目标和安全要求比较能够组成完整防洪挡水防线的候选断面。土堤配护坡、承担挡水的重力式防洪墙或堤、下部挡墙与上部土堤组合等，应说明挡水、支挡、防渗和防冲各由哪些构造完成。仅有坡脚防冲作用的护岸构件在护岸或配套措施层比较，不能只凭名称作为完整防洪断面；也不因名称含护岸就否定其经论证的挡水功能。组合断面说明上下部功能和连接，未勘察计算前不编尺寸比例、桩号或数量。占地、行洪影响、抗冲和维护优劣均取决于具体几何、地基及条件，不直接断言某类型永远更优。地基处理中的预压固结时间属于工程建设施工计划的约束，另安排本单位设计论证、试验和提资节点，不把施工预压天数混作设计服务期限。''',
      '劳动安全卫生与节能设计':'''确定任务性质后，将资料取得、设计分析、提资和交付节点列入正常履约计划，施工组织尚未细化不使本专业变成可选采购。危险源对应部位、设计防护、施工实施主体与验证方式。节能评价区分建设和运行阶段，收集工程量、料源运距、工艺设备单耗、负荷与运行条件；在功能、边界和评价期一致前提下拟计算方案能耗与可比较指标，复核单位、避免建设总能耗与年运行能耗直接相加比较。已有输入支持时开展定量，缺参写明取得人和设计节点，不预填结果，也不将设计评价一律推至施工单位或限定永远只定性。输出危险源与措施表、能耗输入/方案比较/措施表、相关图纸和费用提资。''',
      '工程概算与经济评价':'''优先查合同定义、发包人要求及实际成果清单，不能因结构化requirements暂未抽出某项就断言合同未购买，也不能把通用条款“一项或多项”当全部项目任务。按实际服务阶段和审批要求确定投资成果类型、取费/定额与价格时点的选择依据，不能预填未知价格年或把估算概算预算混写。工程量来自实际设计断面及构筑物，数量总控与分段差异保留，缺口列核验记录，不在概算中凭1.01km直接虚增一个设计分段。国民经济评价按防洪受益对象、有无项目比较、费用效益和不确定性组织，财务评价按收入/资金及运营要求判别。取得可用的既有批准评价成果后复核设计变动影响；独立前期专题的承接按合同确认，设计必要的技术经济比选正常开展。无实际核验计算不写评价已可行。''',
      '勘察设计设备配置与使用安排':'''忠实保留全部设备表的名称型号数量用途，包括用途原值勘察/设计；另用任务组或附加说明映射控制测量、断面、钻探取样、试验、计算制图等作业链，不重写原字段。关键设备的性能不因型号能猜出就作已确认数据，拟对任务要求、设备资料、计量状态、现场校核逐项核对。进场与测量/勘察节点联动，共享按作业时段和精度验证，单机不足给经核验的调拨租赁或错峰路径。不能为了丰富正文编造标称精度、数量、检定有效期或到位日。''',
      '专业接口与成果校审交付':'''按成果名称/文件构成、输入与前置依赖、编制及校核岗位、接收专业、提交节点、版本状态形成成果交付矩阵。合同任务是工作属性、资料依赖是执行前提、变更是事件处理程序，三者不可作为互斥三类成果而漏项。覆盖合同要求的勘察报告、勘察方案、外业指导、图纸计算书及设计说明等实际构成。编码用项目-专业-成果类型-流水-修订等可执行字段规则表达，不虚造项目编码数字；草稿校审发布更改状态分开，发布留签署记录，设计输入或跨专业方案更改触发升版、回收旧有效版本并通知接收岗位。错误改正、正常审查完善及发包人改变条件按有效合同归责和确认程序处理，正文直接写处理做法。'''
    }
    for name,text in additions.items():methods[name]=methods.get(name,'')+'\n'+text+'\n'
    (target/'river_methods.yaml').write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'professional_sections.yaml';profiles=yaml.safe_load(p.read_text('utf-8'))
    for section in profiles['river']:
        section['point']=section['point'].replace('分清已明确任务、条件性任务和需确认的独立专题','分别说明合同任务属性、正常提资依赖及需确认的独立专题')
        if section['title'] in additions:section['point']+=' 依照本节方法卡，把输入、取得责任、分析操作和成果接口写成实际工作路径。'
        if section['title']=='专业接口与成果校审交付':section['point']='提供成果交付矩阵：名称和构成、输入依赖、编制校审岗位、接收专业、节点及版本状态；按方法卡说明编码升版、签署发布及变更处理，任务属性与依赖、变更是不同维度。'
    p.write_text(yaml.safe_dump(profiles,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    with (target/'system.md').open('a',encoding='utf-8') as f:f.write('''\n## 经核验的规范依据与成果表达\n证据中schema为verified-standard-metadata/v1的内容，只证明标准名称、编号和适用时点，不是条文全文，不可据此编系数、限值或条号。有关专业引用适用标准时，用证据中的准确名称和完整编号版本并挂实际source_id；只选与工作相关的条目，不把所有标准表重复到每节。按给定时点选择已施行且未废止版本，发布日期不等于施行日。无条文依据不填条号；无实际依据不使用“版本待核对”占位冒充已完成查验。\n正文直接陈述工作和成果，不抄“不要写/不能笼统写”等给作者的编辑指令。技术上必要的责任区分、适用限制和否定错误方法可正常写，不能因为有“不替代”三个字就删除实质边界。\n''')
    shutil.copyfile('../docs/transfer/2026-10-29-D24-规范核验数据.json',target/'checked_standard_catalog.json')
    source=target/'river_methods_sources.json';data=json.loads(source.read_text('utf-8'));data['version']='1.5.8';data['candidate_1_5_8']={'status':'draft, not accepted','basis':'D24 independent verdict of actual rev12 and tender pp61/74/89; official metadata catalog','rules':['C158-01 input responsibility and dependencies','C158-02 comparable flood protection functions','C158-03 energy evaluation method and normal obligations','C158-04 investment/evaluation scope and measurement basis','C158-05 resource task mapping without fabricated precision','C158-06 deliverable matrix/version actions','C158-07 dated verified standard metadata is not full clauses']};source.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    skill=skills.load_skill(root=parent);record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True,'river_sections':len(profiles['river'])}
    (OUT/'candidate-1.5.8.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()

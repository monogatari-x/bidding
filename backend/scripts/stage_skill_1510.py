"""专业终审收敛规则：只创建新候选，不改已有文件。"""
from pathlib import Path
import sys,json,shutil,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent=OUT/'candidate-1.5.10'
    if parent.exists():raise RuntimeError('Frozen candidate exists')
    old=skills.load_skill(root=OUT/'candidate-1.5.9');target=parent/'water_design_v1';shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';data=yaml.safe_load(p.read_text('utf-8'));data['version']='1.5.10';p.write_text(yaml.safe_dump(data,allow_unicode=True,sort_keys=False),encoding='utf-8')
    p=target/'system.md'
    with p.open('a',encoding='utf-8')as f:f.write('''\n## 设计对象、履约资源与责任的对应\n先明确对象再写数据和责任：本单位测勘设计投入、工程建设需采购安装的设备、工程运行管理配置分别组织。安全监测设计的工程仪器进入监测设施清册/技术规格/工程概算，不由本单位勘察设计设备表替代。设计服务期与建设施工期、合同工作范围与专业客观范围同样分别界定。资料不足影响本阶段成果状态，不免除合同设计中调查、计算和提出参数/观测计划的责任。投标前必须提供的资格证明与履约前报备资料分开，不一律推迟至合同后。\n专业服务措施先核对象/任务/来源，再按具体条件写取舍；同样要求适用于文字、表格和附加说明，不能前文声明“取决于条件”后在表格预设承载力等级或占地排序。校核人与编制人分设，矩阵列明的岗位与文字制度一致；如负责人兼任编制，要另设满足专业要求的独立校核人员。\n''')
    p=target/'river_methods.yaml';methods=yaml.safe_load(p.read_text('utf-8'))
    additions={
      '水文资料分析与洪水成果复核':'河段名称不自动证明主支流、来水方向或汇流先后；无可核验水系及控制断面资料时保留招标治理对象名称，按调查确认站网、汇流与计算分区，不编主支流既定关系。',
      '堤线堤型与地基处理方案比选':'组合断面的地基承载、变形与占地由具体断面荷载、连接、防渗及地形条件决定，不预设“中等承载地基”或占地必在两种结构之间。每一表格单元同样写出条件与核算依据。',
      '安全监测与工程管理设计':'工程永久或施工期安全监测的仪器属于设计配置对象，型号性能数量由监测设计和风险条件提出，列工程监测设施清册、技术要求并向概算提资；不引用我方测勘投入设备数量代替工程监测采购设计。观测与巡查需提出常规、汛期及异常加密原则和触发条件，具体频次按适用标准与风险在设计中确定，管理制度细化执行但不能降低适用要求，也不能以缺输入排除设计提出计划的责任。',
      '劳动安全卫生与节能设计':'本单位施工组织专业应拟定的临时设施布置是内部提资，施工单位实施性布置反馈是后续配合接口，不能把本单位正常设计产出设为外部先决条件。',
      '专业接口与成果校审交付':'成果矩阵与文字制度逐项核对，编制、独立校核、审核和签发分别落实，负责人组织校审不代表同一实际人员同时编制和独立校核。',
      '资料复核与现场踏勘':'未传入当前章节的资料不直接写成实际不存在或未取得；技术资料先按接收/核验/缺项处理的条件式路径说明，内部缺口与业务正文分开。'
    }
    for name,text in additions.items():methods[name]+='\n'+text+'\n'
    p.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'river_methods_sources.json';data=json.loads(p.read_text('utf-8'));data['version']='1.5.10';data['candidate_1_5_10']={'baseline_revision':'98a78626-6b56-4dc6-9a13-7164a9a765b6','mode':'professional targeted repair followed by whole final review; not a second independent full generation','rules':list(additions),'status':'draft awaiting repair and final acceptance'};p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    skill=skills.load_skill(root=parent);record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True,'river_sections':19};(OUT/'candidate-1.5.10.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()

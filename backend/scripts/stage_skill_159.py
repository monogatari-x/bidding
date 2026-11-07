"""D24第二次优化：修复最终rev13中发现的提示词/输出缺陷。"""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    parent=OUT/'candidate-1.5.9'
    if parent.exists():raise RuntimeError('Preserve frozen candidates')
    old=skills.load_skill(root=OUT/'candidate-1.5.8');target=parent/'water_design_v1';shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';m=yaml.safe_load(p.read_text('utf-8'));m['version']='1.5.9';p.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),encoding='utf-8')
    p=target/'professional_sections.yaml';profiles=yaml.safe_load(p.read_text('utf-8'))
    for s in profiles['river']:
        if s['title']=='资料复核与现场踏勘':
            s['strict_structure']=True
            s['subtopics']=[{'title':'适用依据与资料接收','point':'给出本章主要标准依据表：从已核验元数据中选与本工程工作相关的名称、完整编号版本、控制对象及适用条件，挂实际来源；并登记资料来源与采用状态'},
                {'title':'分段踏勘与问题处置','point':'按治理段核查河势与现状建筑物，记录定位影像和需补测补勘事项，保留实际数量采用决定及差异'},
                {'title':'提资责任与成果移交','point':'资料取得责任、可用性和专业节点分开；既有批准成果可核验后用于当前阶段，不等于新增承接其形成阶段'}]
            s['point']+=' 实际输出本章主要标准依据表，不只笼统写现行标准；每条说明控制对象或适用前提，引用依据不等于新增专题服务。'
        if s['title']=='专业接口与成果校审交付':s['point']+=' 人员资料未进入本章上下文不能推断为本单位缺资格；本章按岗位写校审交付，投标前应完成的资格核查不可推迟到合同签订后。'
    p.write_text(yaml.safe_dump(profiles,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'river_methods.yaml';methods=yaml.safe_load(p.read_text('utf-8'))
    methods['资料复核与现场踏勘']+='\n首节输出主要规范依据表，列名称、完整编号版本、控制工作及适用前提，从给定已核验元数据选择，挂实际source_id。不重复搬全部元数据日期或URL入业务正文，不给未查证条号。资料形成于其他阶段不自动失去适用性，收集既有批准成果后核对其几何、基准、时效与本阶段变化；不由此承接额外阶段。\n'
    methods['专业接口与成果校审交付']+='\n本章未收到姓名或证明只表示本次上下文未提供，不得写成本单位实际缺乏资格或人员能力的事实。岗位对应拟投入人员响应，投标前核对招标要求的资格和签署权限，履约开始前落实按合同需要报备的事项，不能把投标前必备资料一律推迟到合同后。\n'
    p.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    p=target/'system.md'
    with p.open('a',encoding='utf-8')as f:f.write('\n资料未传入当前章不等于事实不存在。不得在正文无依据断言缺资质、缺人员、缺证明；缺输入列内部问题单，投标前与履约前要求分别安排。对末位精度内差异只可称可能舍入，不能把容差推成已知成因。\n')
    p=target/'river_methods_sources.json';data=json.loads(p.read_text('utf-8'));data['version']='1.5.9';data['candidate_1_5_9']={'baseline':'rev13 e1ba3abb-d313-4eec-9aae-b32f096c61dd','observed':['s1b3/s1b4 standard basis and input stage','s19b8 unsupported missing qualifications'],'rules':['C159-01 actual standard basis output','C159-02 existing inputs versus new purchased stages','C159-03 context absence versus real capability gaps','C159-04 rounding possibility versus proven cause'],'status':'draft, awaiting DeepSeek and final review'};p.write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
    skill=skills.load_skill(root=parent);record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True,'river_sections':19};(OUT/'candidate-1.5.9.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()

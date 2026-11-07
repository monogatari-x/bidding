"""D25 candidate only. Never overwrite an existing frozen candidate or active Skill."""
from pathlib import Path
from copy import deepcopy
import json, shutil, sys, yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills
OUT=Path('var/quality/s2-implementation-2026-10-29')
PREFIX='https://www.hec.usace.army.mil/confluence/rasdocs/ras1dtechref/6.3/theoretical-basis-for-one-dimensional-and-two-dimensional-hydrodynamic-calculations/1d-steady-flow-water-surface-profiles/'


def sub(a,b):return {'sub':[a,b]}
def sup(a,b):return {'sup':[a,b]}
def frac(a,b):return {'frac':[a,b]}
def velocity(side):return frac([sub('α',side),sup(sub('V',side),'2')],['2','g'])


def main():
    parent=OUT/'candidate-1.5.11'
    if parent.exists():raise RuntimeError('Frozen candidate exists')
    old=skills.load_skill(root=OUT/'candidate-1.5.10');target=parent/'water_design_v1'
    shutil.copytree(old['root'],target)
    p=target/'manifest.yaml';manifest=yaml.safe_load(p.read_text('utf-8'))
    manifest.update(version='1.5.11',updated_at='2026-10-30',method_assets=True,
                    description_notes='D25: typed frozen method equations, explicit workflow and levee-function schematic; candidate awaiting real generation and acceptance')
    p.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    assets={
      'continuity':{'type':'equation','kind':'formula','title':'断面流量与平均流速关系',
        'linear':'Q = A V','math':['Q','=','A','V'],
        'variables':'Q为断面流量（m³/s），A为有效过水面积（m²），V为断面平均流速（m/s）。',
        'conditions':'断面量相互对应，平均流速取同一断面的流量与有效过水面积；不据此判定全河段流态或行洪安全。',
        'source_title':'USACE HEC-RAS 6.3，断面平均流速定义','source':PREFIX+'equations-for-basic-profile-calculations'},
      'energy_balance':{'type':'equation','kind':'formula','title':'相邻断面能量平衡',
        'linear':'Zᵤ + αᵤVᵤ²/(2g) = Z_d + α_dV_d²/(2g) + h_f + h_l',
        'math':[sub('Z','u'),'+',velocity('u'),'=',sub('Z','d'),'+',velocity('d'),'+',sub('h','f'),'+',sub('h','l')],
        'variables':'Z为水面高程（m），V为断面平均流速（m/s），α为动能修正系数（无量纲），g为重力加速度（m/s²），h_f及h_l分别为沿程与局部水头损失（m）；下标u、d分别为上、下游断面。',
        'conditions':'适用于满足能量法假定的恒定渐变流水面线；先判流态和控制边界，水跃等急变过程另采用适用方法。水面高程与河底高程、水深符号不能混用。',
        'source_title':'USACE HEC-RAS 6.3，能量方程；以水面高程合并河底高程与水深','source':PREFIX+'equations-for-basic-profile-calculations'},
      'friction_slope':{'type':'equation','kind':'formula','title':'输水能力与摩阻坡降关系',
        'linear':'S_f = (Q/K)²','math':[sub('S','f'),'=',sup(['(',frac('Q','K'),')'],'2')],
        'variables':'S_f为摩阻坡降（无量纲），Q为断面流量（m³/s），K为同一断面的输水能力（与Q使用一致单位）。',
        'conditions':'K按断面几何、糙率及单位制求得，复式断面按适用分区计算；摩阻坡降不是无条件取河床纵坡或实测水面坡。',
        'source_title':'USACE HEC-RAS 6.3，Friction Loss Evaluation','source':PREFIX+'friction-loss-evaluation'},
      'hydraulic_workflow':{'type':'diagram','kind':'flow','title':'水面线分析与独立复核流程',
        'conditions':'明确输入、流态与控制边界、计算、校验及提资关系；无项目计算结果，仅表达拟采用的工作路线。',
        'source_title':'本方案专业工作路线','source':'按本节明确节点和关系自主绘制'},
      'levee_functions':{'type':'diagram','kind':'levee_functions','title':'同等防洪功能的候选断面功能示意',
        'conditions':'仅比较完整断面的挡水、防渗、支挡及防冲接口，不带尺寸、材料牌号、设计水位或本工程推荐结论。',
        'panels':[
          {'title':'土堤与坡面护砌','functions':'堤身承担挡水防渗；迎水坡护砌防冲，地基条件另核。'},
          {'title':'重力式防洪墙','functions':'墙体承担挡水与支挡；基础及接头防渗、防冲单独设计。'},
          {'title':'下部挡墙与上部土堤组合','functions':'上下部连接、防渗路径及防冲连续性需整体核查。'}],
        'notice':'功能示意，不按比例；不代表本工程定型断面。',
        'source_title':'本方案候选结构的功能比较','source':'按方法规则自主绘制，不沿用参考稿的工程尺寸'}
    }
    (target/'method_assets.yaml').write_text(yaml.safe_dump({'schema':'method-assets/v1','verified_at':'2026-10-30','assets':assets},allow_unicode=True,sort_keys=False,width=120),encoding='utf-8')
    p=target/'professional_sections.yaml';sections=yaml.safe_load(p.read_text('utf-8'))
    for section in sections['river']:
        if section['title']=='河道水力分析与水面线工作方案':section['required_assets']=['continuity','energy_balance','friction_slope','hydraulic_workflow']
        if section['title']=='堤线堤型与地基处理方案比选':section['required_assets']=['levee_functions']
    p.write_text(yaml.safe_dump(sections,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    with (target/'system.md').open('a',encoding='utf-8')as f:f.write('''\n## 图文方法与成果身份\n图表应解决真实论证问题。依据图文目录实际输出equation/diagram块：公式附变量单位、适用条件及方法来源，流程图按明确节点和关系表达，功能示意不带未知工程尺寸和结论。不以图名、拟交付清单冒充已生成图，也不把通用功能图称为本工程设计图。工作方法参考不替代适用中国标准，项目参数仍须当前资料支撑。\n混凝土冲洗等废水按污染物性质选择沉淀及必要调节处理，经检测核验后确定去向，不笼统认为沉淀即能达标。独立监测等任务归属按实际合同，不因当前上下文未载明就宣布排除。\n''')
    p=target/'river_methods.yaml';methods=yaml.safe_load(p.read_text('utf-8'))
    methods['河道水力分析与水面线工作方案']+='\n实际选择目录内断面连续关系、能量平衡及摩阻坡降公式，并生成拟采用的工作流程图，说明输入不足时如何补齐及复核；不填写工程计算结果。\n'
    methods['堤线堤型与地基处理方案比选']+='\n实际输出三种完整候选断面的功能示意，与表内候选逐一对应，不用示意几何代替地基、渗流及稳定核算。\n'
    methods['环境保护工作方案']+='\n混凝土废水核查悬浮物、pH等污染物特性，按标准选处理并经检测确定去向；独立监测职责按合同确认，不无据绝对排除。\n'
    p.write_text(yaml.safe_dump(methods,allow_unicode=True,sort_keys=False,width=110),encoding='utf-8')
    skill=skills.load_skill(root=parent)
    record={'version':skill['version'],'content_hash':skill['content_hash'],'root':str(parent.resolve()),'files':skill['files'],'formal_acceptance':False,'active_library_unchanged':True}
    (OUT/'candidate-1.5.11.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8')
    print(skill['version'],skill['content_hash'])


if __name__=='__main__':main()

"""D32: source-derived positive writing patterns before generation, not phrase deletion."""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills


PATTERNS='''
## 正式方案的正面段落范式
以下是从已授权正式方案提炼的表达结构，不是本项目正文；方括号表示取自本项目资料的字段，输出时必须填真实资料或省去缺依据的可选项，不得输出占位符。工程类型与分段数量按实际资料，不机械套河道项目。

区域综述：
“[县市]地处[行政位置]，幅员面积[面积]，辖[乡镇]，总人口[人口及口径]。[历史沿革与文化事件]。[已确认自然资源]。[农业、工业、文旅特色]。[政策路径与建设成就]。[教育医疗就业等民生成果]。”
各主题可独立成段。像正式原稿一样直接介绍地方本身，不在每段后加一条工程意义。社会经济另节用政府数据展开，不把空泛评价当作资料。

自然地理专题：
“[区域]地势[特征]，主要地貌为[地貌]，[有据山谷和高程]。”
“[区域]属[气候类型]，[季节特征]。年平均气温[值]，年降水量[值]，年日照[值]，无霜期[值]。”
叙述这些客观资料即告结束，来源、发布时点和统计期放在对应字段及附注。不要在段尾另加“上述数据不代表工程区实测”“与现时资料可能有差异”的资料边界声明。必要的统计年度直接写在数值前。

工程规模：
“建设规模及内容：[本工程对象、各项建设任务及总量]，主要建设内容如下：[编号逐项列分段/分区建设任务和数量]。”
“勘察设计工期：[期限]。招标范围：[阶段与任务]。”
有已经采用的实质差异时使用直接业务句式：“[指标]按[总量]控制，各分段为[原值]，合计[合计]，与总量相差[差值]。”语句写到这里即可，不再讲本条如何采用、如何披露或正文如何组织。没有分段的工程不套该句。

工程现状：
“工程河段[已有行洪、岸坡与防护情况]。部分岸段[调查已记载的问题]，对[已确认保护对象]造成[有据影响]。沿岸[基础设施和抢险通行等已有情况]。”
只写已有调查明确的对象和问题；通信电力设施受威胁，不能扩写成已查明杆塔、管线、埋深等具体型式。未提供供水结构时不推定地下水类型就是主要水源；未核空间关系不指定治理河段属于某过渡地貌。缺少现状记录时列出编辑待办，正文不换成整节调查计划。

可选区域数据取舍：
同一指标在多个材料中不一致时，按编制截止日前适用的较近政府资料统一选取；统计指标优先对应年度统计原文，县情综述可补文化、政策与民生。不要在不同小节无说明地交替使用不同县域面积，也不要并列相互矛盾的水能理论量和可开发量来增加数字数量。旧年土地资料确需使用时直接标明原年。
未核对适用时点的物种法定保护等级不写，只保留有依据的物种及生态资源描述；名录核验事项进待办。不能把旧稿中的法律分类当作现在已核实的等级。
'''


def main():
    out=Path('var/quality/s2-implementation-2026-10-29');previous=json.loads((out/'candidate-1.5.22.json').read_text('utf-8'))
    assert skills.load_skill(root=previous['root'])['content_hash']==previous['content_hash']
    target=out/'candidate-1.5.23'
    if target.exists():raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(previous['root'],target);package=target/'water_design_v1'
    path=package/'manifest.yaml';m=yaml.safe_load(path.read_text('utf-8'));m.update(version='1.5.23',description_notes='D32 reviewed source-derived positive prose patterns, coherent regional facts; passed personnel candidate remains separate');path.write_text(yaml.safe_dump(m,allow_unicode=True,sort_keys=False),encoding='utf-8')
    path=package/'chapters/00-overview.md';path.write_text(path.read_text('utf-8')+PATTERNS,encoding='utf-8')
    path=package/'system.md';s=path.read_text('utf-8');s=s.replace('推荐结构只写结构名，不复制任何历史方案正文；不得把其他项目的地名、参数、业绩带入。','推荐结构只写结构名。其他项目的人名、参数、业绩不得移植；本项目同一编制时点已授权的正式资料，可以准确承接其事实与成熟表达，不必为了改写而添加免责或推测。');path.write_text(s,encoding='utf-8')
    path=package/'overview_sections.yaml';sections=yaml.safe_load(path.read_text('utf-8'))
    for item in sections:
        item['guide']+=' 生成前遵循章节卡的正面段落范式，直接写真实资料，不把资料边界、采用过程和编辑说明写进正文。'
        if item['title']=='区域背景':item['writing_mode']='先写充分连续的区域综述，再按自然地理和社会经济主题展开，客观资料写清即可自然收束。统一同一指标的适用来源，省去冲突的可选旧值；只介绍有据的物种，不写未核名录等级。不要在段尾追加不代表实测、后续核实、存在差异等资料状态说明。'
        if item['title']=='工程概况':item['point']+=' 优先采用章节卡的规模、编号分段、工期与招标范围正面句式，实质差异只写事实及控制数量，不讲本条如何采用和披露。'
        if item['title']=='工程区现状':item['guide']+=' 设施型式、供水结构和空间定位不可凭经验补写；只用原调查明确表述，影响论述不得冒充新实勘事实。'
    path.write_text(yaml.safe_dump(sections,allow_unicode=True,sort_keys=False,width=120),encoding='utf-8')
    skill=skills.load_skill(root=target);record=dict(root=str(target.resolve()),version=skill['version'],content_hash=skill['content_hash'],files=skill['files'],parent='1.5.22',business_accepted=False,personnel_candidate='1.5.19 still unaccepted; separate line');(out/'candidate-1.5.23.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()

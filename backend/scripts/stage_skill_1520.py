"""D32: evaluate the user's overview/style requirement separately from personnel."""
from pathlib import Path
import json
import shutil
import sys
import yaml
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills


OVERVIEW = '''# 工程概况

## 章节目标
按正式勘察设计方案呈现区域、建设任务、工程现状与必要性。区域综述有内容，规模逐项完整，现状写清具体问题，不用取数说明、缺资料声明和调查承诺填篇幅。

## 推荐二级结构
1. 区域背景
2. 工程概况
3. 工程区现状
4. 工程建设必要性

## 区域背景
“区域背景”标题之后、位置境域之前先写充分的连续综述，按资料组织约六至八段：县域与人口民族、历史文化、自然资源、特色农业和工业文旅、发展政策、城乡建设和就业教育医疗等民生成果。每段由具体信息支撑；政府政策和社会经济不局限于水利。不要另设“历史文化”“政府政策”“政绩民生”小标题把综述搬走；不能只写一段县名面积人口就进入位置境域。

随后结合原稿与资料细分位置境域、地形、气候、水文、生物资源、土地资源、矿产资源、水利资源、社会经济概况。它们是内容覆盖指引，不按固定标题数量判通过。社会经济重点用截止日前可用的政府县情、统计公报、政府工作报告，写GDP与产业结构、财政与投资、城乡居民收入、就业消费、农业工业服务业及文旅等有数据的内容。统计年度明确，指标、单位与所引原句对应；同一指标重复出现时选合适年度的可靠值，不机械并列所有旧值。

综合性县情常同时支持历史、产业、民生和收入，须读到正文后半段，不能只看网页摘要。统计公报缺某项收入的绝对额时可检索政府工作报告或县情，不把其他指标充作收入。网页信息和机构留在结构化引用与出处附注，正文直接陈述，不段段以“据某网站”开头。

不要求每个自然资源小节都硬接一句“对本工程具有重要意义”。工程联系集中在现状及必要性中论述，不让同一套收尾句反复出现。资源信息没有可靠依据时省略可选内容，不补料场确认、储量待核等声明。

## 工程概况
依次写建设地点、建设规模及内容、分段明细、勘察设计工期、招标范围。总量一段写全；分段采用（1）（2）等编号，段内分别写治理河长、疏浚、堤防和加固等实际内容，不能只列堤长。总控与分段存在实质差异时一处简明列出差值及已确定采用办法，后文不反复说“口径”“最终以澄清为准”。对末位差异不无据认定舍入，不另加一段无具体内容的边界声明。

## 工程区现状
先检查本项目已有调查记录、授权正式方案中的既有调查描述、现场照片说明和其他工程区资料。对同项目、相同时点且可引用的既有调查，可直接写河道弯曲与行洪特征、自然岸坡和已建护岸、淘刷坍塌及耕地受损、沿岸基础设施、抢险通道和防护设施等具体情况，并保留其原文引用；不得声称是本次新开展的现场调查。

按“具体部位或对象—已有问题—影响”写清楚，证据没有提供位置、尺寸或等级的，不自行补数。不能用邻近治理项目代替本工程现状，也不推测两项目衔接关系。

完全没有现场或既有现状资料时，把待补的资料、照片和调查事项写入open_questions，并注明本节待补充完善；该说明只在编辑待办中显示。正文只保留有依据的内容，不输出“现阶段不作判定”“尚缺乏系统量化记录”“需以某成果为依据”等声明，也不把整个现状节改为未来调查工作安排。不可因此将该节标为验收完成。

## 必要性与文风
由前述具体问题说明防洪减灾、稳定河势与耕地保护、基础设施和城乡产业民生的需要；不虚构洪灾损失和保护人口，不大量重复背景数据。写清事实和做法，不写评审过程、资料取数过程和自我辩护。

## 技术条件的正面表达
技术方案中的必要条件保留因果和适用范围，改为动作与确定路径：例如“开展岩土参数分析和稳定计算，确定分段边坡坡比”，不写“坡比须结合资料确认，本节不预设”。事实未知时不先抛结论再加免责句。不能为去掉防御词而删去条件、冲突数字或合同义务；也不能以保留技术条件为由，在工程概况里罗列与本节无关的未知设计参数。
'''


def main():
    out = Path('var/quality/s2-implementation-2026-10-29')
    active = skills.load_skill()
    assert active['version'] == '1.5.14' and active['content_hash'] == 'a93f3533e85cee5ef4d7346ce5b60f9ea3fad490afa3e04c587021dcb07a354e'
    target = out / 'candidate-1.5.20'
    if target.exists():
        raise RuntimeError('Refusing to overwrite a frozen candidate')
    target.mkdir()
    package = target / active['name']
    for rel in active['files']:
        dest = package / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(active['root'] / rel, dest)
    (package / 'chapters/00-overview.md').write_text(OVERVIEW, encoding='utf-8')
    path = package / 'system.md'
    with path.open('a', encoding='utf-8') as stream:
        stream.write('''\n## 正式方案的直接表达（D32）
- 事实、问题、安排直接写清楚，不反复交代“按招标文件载明”“当前有效资料口径”。数字来源在结构化引用和出处附注追溯，正文保留必要统计年度。
- 无根据的料场、储量、工程接口、勘察结论不写进正文，缺项进入编辑待办；不先编一条不确定结论再用“以…为准”“须结合…确认”“本节不预设”收尾。
- 必要技术条件用调查、分析、计算、比较、核验等具体行动写清确定路径和范围，禁止通过删除条件把拟议参数写成定值。不是按禁词计数删句。
- “资料依据不足，本段需重新生成”“待核实”等内部错误与占位文字不得作为正文内容。修复失败保持未验收，不能靠清洗把空白伪装成完成。
- 区域背景综述可充分写历史文化、自然资源、产业政策与民生成果，不只收集水利信息；位置境域之前应有连贯综述，社会经济有可靠数据支撑。标题数量不作为内容通过标准。
- 工程现状优先用本项目可引用的已有调查事实，明确问题和影响；没有资料则登记本节待完善，不能用大段未来调查计划或否定声明填满正文。
''')
    path = package / 'manifest.yaml'
    manifest = yaml.safe_load(path.read_text('utf-8'))
    manifest.update(version='1.5.20', updated_at='2026-10-30', description_notes='D32 isolated overview/style candidate; developed from 1.5.14 and reviewed D29 writing intent; personnel remains a separate candidate')
    path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False), encoding='utf-8')
    sections = [
        dict(title='区域背景', content_kind='project_background', strict_structure=False, target_length='4300—6000', max_tokens=20000,
             point='先在区域背景标题和位置境域之间写六至八段连续综述，充分展开县域人口民族、历史文化、自然资源、产业特色、政策发展和城乡建设民生，约1200—1800字；随后写自然地理与社会经济专题。不得把综述中的文化、政策和民生搬成后面的独立小标题。',
             guide='按章节卡写实。社会经济写最近可用完整年度的GDP与产业、财政投资、城乡居民收入、消费就业及农工文旅的具体指标；读政府县情全文，不满足于水利信息。引用逐项正确，正文不重复加来源前缀；不强行凑满固定主题数，不每小节都套一句工程意义。',
             subtopics=[dict(title=t, point=p) for t,p in [
                 ('位置境域','县域四至、面积和本工程河流位置，县域与流域区分。'),('地形','山谷格局、地势和有据海拔，不编高差。'),('气候','气温、降雨、日照和季节特征，统计期有依据才写。'),('水文','水系归属、流向、干支流和有据流域指标。'),('生物资源','植被和保护资源，有资料就具体写。'),('土地资源','土地与耕地林地指标，旧数据写明年代。'),('矿产资源','矿种、开发及有据储量，不写未知料场。'),('水利资源','水资源和水能特征，理论量与可开发量区分。'),('社会经济概况','有年度的产业、财政、收入、投资消费就业及民生数据，不写空泛形容。')]]),
        dict(title='工程概况', content_kind='project_background', strict_structure=True, target_length='450—750',
             point='依次列建设地点、规模总量、编号分段明细、勘察设计工期、招标范围。分段各项内容写全，不只列堤长。总量与分段的实质差异一处简明交代差值及采用办法。',
             guide='按正式方案直接写数据；不加资料口径、边界待澄清或未知设计参数声明。非实质的末位差异不另起长段，不无依据断定舍入。'),
        dict(title='工程区现状', content_kind='project_background', strict_structure=True, target_length='650—1100',
             point='优先读给定授权参考中的本项目既有调查原文，按河道行洪、岸坡及护岸、耕地与基础设施、抢险通道及安全设施写具体问题和影响。',
             guide='有既有调查即据其写事实并保留historical_reference，不冒称本次实勘，不整节改成未来调查计划。没有资料的对象不先下结论再免责，缺项写open_questions，编辑待办注明本节待完善。不要引入未证实的邻近治理项目接口。'),
        dict(title='工程建设必要性', content_kind='project_background', strict_structure=True, target_length='1000—1500',
             point='依据已写明的现状问题，展开防洪减灾、岸坡稳定与耕地保护、基础设施、生态及城乡产业民生发展的必要性。',
             guide='论据接具体对象和问题，不虚构损失、保护人口和已批规划关系，不复述每个背景小节。')
    ]
    (package / 'overview_sections.yaml').write_text(yaml.safe_dump(sections, allow_unicode=True, sort_keys=False, width=120), encoding='utf-8')
    skill = skills.load_skill(root=target)
    record = dict(root=str(target.resolve()), version=skill['version'], content_hash=skill['content_hash'], files=skill['files'], business_accepted=False, active_parent='1.5.14', reviewed_intent='1.5.17 overview and direct writing', personnel_candidate='1.5.19 remains separate')
    (out / 'candidate-1.5.20.json').write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding='utf-8')
    print(record['version'], record['content_hash'])


if __name__ == '__main__':
    main()

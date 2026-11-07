"""D32: apply the user's writing feedback as checked section policy."""
from pathlib import Path
import json,shutil,sys,yaml
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills


def main():
    out=Path('var/quality/s2-implementation-2026-10-29');prior=json.loads((out/'candidate-1.5.21.json').read_text('utf-8'))
    assert skills.load_skill(root=prior['root'])['content_hash']==prior['content_hash']
    target=out/'candidate-1.5.22'
    if target.exists():raise RuntimeError('Refusing to overwrite a frozen candidate')
    shutil.copytree(prior['root'],target);package=target/'water_design_v1'
    path=package/'manifest.yaml';manifest=yaml.safe_load(path.read_text('utf-8'));manifest.update(version='1.5.22',description_notes='D32 positive regional narrative, direct scale and model-regenerated style policy; personnel remains separate');path.write_text(yaml.safe_dump(manifest,allow_unicode=True,sort_keys=False),encoding='utf-8')
    path=package/'chapters/00-overview.md'
    with path.open('a',encoding='utf-8')as stream:
        stream.write('\n## 段落收束与规模简洁\n区域综述段落止于本主题的具体事实，不在每段末推导财力支撑、需求牵引或对工程的意义；必要性另节论证。分段规模只陈述该段名称与各项任务数量，不附无资料支持的分段岸坡判断；不在规模段复述已划入提示级的末位精度分析，不说“正文按某口径表述”“本次编制如何组织”。\n')
    path=package/'overview_sections.yaml';sections=yaml.safe_load(path.read_text('utf-8'))
    phrases=['按招标文件载明','以澄清为准','不在本节预设','资料依据不足','本段需重新生成','正文按','口径表述','本次编制']
    for section in sections:
        section['forbidden_phrases']=phrases.copy()
        if section['title']=='区域背景':
            section['writing_mode']='连续介绍区域本身的历史、资源、产业政策和民生事实，段落止于本主题，不在每段末加工程意义、财力支撑和需求牵引，工程必要性留后节论证。'
        if section['title']=='工程概况':
            section['target_length']='300—500'
            section['forbidden_phrases']+=['末位精度','须结合招标文件']
            section['guide']+=' 分段不附无依据的岸坡判断，不扩写质量制度或未知设计参数；短小但完整，不为凑字数增加说明。'
        if section['title']=='工程区现状':section['forbidden_phrases']+=['尚缺乏','现阶段不','不作判定']
    path.write_text(yaml.safe_dump(sections,allow_unicode=True,sort_keys=False,width=120),encoding='utf-8')
    skill=skills.load_skill(root=target);record=dict(root=str(target.resolve()),version=skill['version'],content_hash=skill['content_hash'],files=skill['files'],parent='1.5.21',business_accepted=False,personnel_candidate='1.5.19 remains separate');(out/'candidate-1.5.22.json').write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(record['version'],record['content_hash'])


if __name__=='__main__':main()

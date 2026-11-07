"""Mechanical comparison against the explicitly approved S2 case, not acceptance."""
from pathlib import Path
import argparse,json,re,sys
from collections import Counter
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import chapter_generation as cg,style_lint,method_assets


def main():
    parser=argparse.ArgumentParser();parser.add_argument('result');args=parser.parse_args()
    path=Path(args.result);revision=json.loads(path.read_text('utf-8'))['revision'];blocks=revision['blocks']
    sections={};current=None
    for block in blocks:
        if block.get('type')=='heading' and block.get('level')==2:
            current=block['text'];sections[current]=[]
        elif current:sections[current].append(block)
    region=sections.get('区域背景',[]);intro=[]
    for block in region:
        if block.get('type')=='heading':break
        if block.get('type')=='paragraph':intro.append(block['text'])
    social=[];inside=False
    for block in region:
        if block.get('type')=='heading':inside='社会经济' in block['text']
        elif inside:social.append(cg._block_search_text(block))
    region_text='\n'.join(cg._block_search_text(b)for b in region)
    social_text='\n'.join(social);scale='\n'.join(cg._block_search_text(b)for b in sections.get('工程概况',[]))
    survey='\n'.join(cg._block_search_text(b)for b in sections.get('工程区现状',[]))
    body='\n'.join(cg._block_search_text(b)for b in blocks)
    stage_phrases=['按招标文件载明','以澄清为准','不在本节预设','资料依据不足','本段需重新生成','正文按','口径表述','本次编制']
    findings={
        'model_is_configured_deepseek':revision['model']=='deepseek-v4.1-flash',
        'authorized_reference_in_input':'29a5b026-c7fb-488b-8014-b946b6ffde94' in revision['input_snapshot']['source_block_ids'],
        'four_main_sections':list(sections)==['区域背景','工程概况','工程区现状','工程建设必要性'],
        'intro_paragraph_count':len(intro),'intro_characters':sum(map(len,intro)),
        'intro_theme_mentions':{name:bool(re.search(pattern,'\n'.join(intro))) for name,pattern in [('culture','历史|文化'),('resources','资源'),('industries','产业|农业|工业'),('policy','政策|发展路径|城乡融合'),('livelihood','民生|教育|医疗|就业')]},
        'social_income_values':{value:value in social_text for value in ['35742','15154']},
        'social_economic_indicator_mentions':{word:word in social_text for word in ['生产总值','财政','收入','投资','农业','工业']},
        'scale_values':{value:value in scale for value in ['14.07','13.1','25.30','0.562','6.065','5.1','10.20','8.0','14.09','24.29','1.01','30']},
        'scope_stage':'实施阶段' in scale,
        'no_rounding_editorial_in_scale':'末位精度' not in scale,
        'survey_problem_mentions':{name:bool(re.search(pattern,survey)) for name,pattern in [('bank_failure','坍塌|垮塌|崩塌'),('erosion','淘刷|冲刷|掏空'),('farmland','耕地|农田'),('infrastructure','通信|电力'),('access','抢险通道'),('safety','栏杆|安全隐患')]},
        'forbidden_body_phrases':[phrase for phrase in stage_phrases if phrase in body],
        'defensive_hits':style_lint.detect_defensive_statements(blocks),
        'unresolved_blockers':[issue for issue in revision['issues']if issue.get('severity')=='blocker' and issue.get('status') not in ('verified','rejected')],
        'issue_codes':dict(Counter(issue['code']for issue in revision['issues'])),
    }
    report={'revision_id':revision['id'],'revision':revision['revision'],'skill_hash':revision['input_snapshot']['skill_content_hash'],
        'body_sha256':method_assets.digest(blocks),'word_count':revision['word_count'],'checks':findings,'human_professional_acceptance':False,
        'note':'Mechanical observations only. Read the full chapter and exact evidence before acceptance.'}
    target=path.parent/'d32-mechanical-comparison.json';target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()

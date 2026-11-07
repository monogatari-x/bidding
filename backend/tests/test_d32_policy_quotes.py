from types import SimpleNamespace
from app.services import chapter_generation as cg


def test_policy_name_quotes_do_not_discard_socioeconomic_evidence():
    text='2024年推进“三篇大文章”，地区生产总值82.2亿元。'
    issues=[]
    claims=cg._normalize_claims([{'id':'c','block_id':'b','quote':text,'quote_type':'paraphrase','claim_type':'regional_background','source_ids':['source']}],
        [{'id':'b','type':'paragraph','text':text}],{'source'},set(),issues,source_texts={'source':text})
    assert len(claims)==1 and not issues
    blocks=[{'id':'b','type':'paragraph','text':text}]
    source=SimpleNamespace(id='source',text=text)
    allowed={cg._normalize_number(n) for n in cg._numbers_in(text)}
    assert not cg._sanitize_numbers(blocks,claims,[],[source],allowed,[],[])
    assert blocks[0]['text']==text


def test_a_whole_paraphrase_disguised_as_direct_quote_is_still_rejected():
    issues=[]
    claims=cg._normalize_claims([{'id':'c','block_id':'b','quote':'“这是一句作者概括”','quote_type':'paraphrase','claim_type':'regional_background','source_ids':['source']}],
        [{'id':'b','type':'paragraph','text':'这是一句作者概括。'}],{'source'},set(),issues)
    assert not claims and any(i['code']=='CLAIM_PARAPHRASE_QUOTED' for i in issues)

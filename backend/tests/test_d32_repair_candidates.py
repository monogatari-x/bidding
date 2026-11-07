from types import SimpleNamespace
from app.services import chapter_generation as cg, chapter_repair


def test_fullwidth_decimal_source_survives_numeric_validation():
    source=SimpleNamespace(id='source',text='蔬菜面积8．\n09万亩，产量13．\n25万吨；牛出栏1．\n43万头。')
    text='蔬菜面积8.09万亩，产量13.25万吨；牛出栏1.43万头。'
    blocks=[{'id':'b','type':'paragraph','text':text}]
    claims=[{'block_id':'b','source_ids':['source'],'fact_refs':[]}]
    allowed={cg._normalize_number(n)for n in cg._numbers_in(source.text)}
    assert not cg._sanitize_numbers(blocks,claims,[],[source],allowed,[],[])
    assert blocks[0]['text']==text
    assert cg._numbers_in('编号8\n09')==['8','09']


def test_repair_hints_locate_income_evidence_without_changing_claims():
    sources=[SimpleNamespace(id='stat',text='地区生产总值822023万元。'),SimpleNamespace(id='county',text='2024年城镇居民人均可支配收入35742元，农村居民15154元。')]
    hints=chapter_repair.evidence_candidates({'b':{'35742':'unsupported','15154':'unsupported'}},sources,{'stat':'公开检索：统计公报','county':'公开检索：县情'})
    assert hints['b'][0]['evidence_id']=='county'
    assert hints['b'][0]['matching_numbers']==['15154','35742']
    assert any('居民' in s for s in hints['b'][0]['excerpts'])

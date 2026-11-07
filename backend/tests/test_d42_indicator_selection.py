"""Reproduce the independent draft's incompatible selections and late repair regression."""
from types import SimpleNamespace
import pytest
from app.services import regional_indicators as ri,chapter_generation as cg,chapter_repair,chapter_research


def _card(text,public_text=None):
    blocks=[SimpleNamespace(id='old',text=text,page_no=1)]
    titles={'old':'授权参考：某县资料'};public=[];mapping={}
    if public_text:
        blocks.append(SimpleNamespace(id='new',text=public_text,page_no=1))
        titles['new']='公开检索：某县县情'
        public=[{'id':'new-source','title':'某县县情','org':'某县人民政府'}]
        mapping['new']='public:new-source'
    return ri.build_indicator_card(blocks,titles,public,mapping)


def _paragraph(text):return [{'id':'b1','type':'paragraph','text':text}]


def test_incompatible_pair_omits_weaker_optional_indicator():
    card=_card('全县水能理论蕴藏量100万千瓦，可开发量80万千瓦。','境内可供开发水电资源约130万千瓦。')
    groups={g['indicator']:g for g in card['groups']}
    theory=groups['水能理论蕴藏量']
    assert theory['status']=='pending' and theory['selected'] is None
    assert theory['previous_selected']['value']=='100'
    assert groups['水能可开发量']['selected']['value']=='130'
    issues=ri.detect_card_violations(_paragraph('全县水能理论蕴藏量100万千瓦，可开发量130万千瓦。'),card['groups'])
    assert {i['code']for i in issues}=={'REGIONAL_INDICATOR_PENDING_USED'}
    assert not ri.detect_card_violations(_paragraph('全县可开发量130万千瓦。'),card['groups'])


def test_same_authority_impossible_pair_is_not_arbitrarily_chosen():
    card=_card('全县水能理论蕴藏量100万千瓦，可开发量130万千瓦。')
    assert len(card['groups'])==2
    assert all(g['status']=='pending' for g in card['groups'])


def test_single_wrong_value_still_violates_selected_ledger():
    groups=_card('2024年粮食总产量12.3万吨。')['groups']
    body=_paragraph('粮食总产量13万吨。')
    assert ri.detect_inconsistent_values(body)==[]  # Old multi-value check alone misses it.
    assert ri.detect_card_violations(body,groups)[0]['code']=='REGIONAL_INDICATOR_NOT_SELECTED'


def test_source_timestamp_does_not_date_whole_water_group():
    groups=_card('全县水能理论蕴藏量100万千瓦，可开发量80万千瓦。至2010年底，已开发20万千瓦。')['groups']
    assert all(c['year']is None for g in groups for c in g['candidates'])
    invented=_paragraph('据截至2010年底的水利资源资料，全县水能理论蕴藏量100万千瓦。')
    # Extraction alone cannot prove a year is unsupported; missing years must not force deletion.
    assert not ri.detect_card_violations(invented,groups)
    assert not ri.detect_card_violations(_paragraph('全县水能理论蕴藏量100万千瓦。'),groups)


def test_explicit_conflicting_source_year_is_rejected():
    groups=_card('2010年全县水能理论蕴藏量100万千瓦。')['groups']
    body=_paragraph('2024年全县水能理论蕴藏量100万千瓦。')
    assert ri.detect_card_violations(body,groups)[0]['code']=='REGIONAL_INDICATOR_YEAR_UNSUPPORTED'


def test_county_and_river_different_objects_do_not_form_a_caliber_pair():
    body=_paragraph('甲河水能理论蕴藏量100万千瓦，可开发量80万千瓦。全县可供开发水电资源约130万千瓦。')
    assert not ri.detect_power_parity(body)


def test_explicit_annual_paragraph_scope_survives_long_policy_sentence():
    text='2024年以来，'+('推进社会经济发展，'*12)+'建设现代化产业体系。全年地区生产总值100亿元。'
    group=_card(text)['groups'][0]
    assert group['candidates'][0]['year']=='2024'
    # A policy milestone preceding a resource number is not an annual statistics scope.
    groups=_card('2016年，列入重点生态功能区。境内可供开发水电资源约130万千瓦。')['groups']
    assert groups[0]['candidates'][0]['year'] is None


def test_explicit_sourced_historical_year_is_allowed():
    groups=_card('2019年粮食总产量13万吨。2024年粮食总产量12.3万吨。')['groups']
    assert groups[0]['status']=='by_year'
    assert not ri.detect_card_violations(_paragraph('2019年粮食总产量13万吨。'),groups)
    assert ri.detect_card_violations(_paragraph('粮食总产量13万吨。'),groups)


def test_source_valid_prior_draft_still_must_obey_current_selection():
    from tests.test_d37_review_fixes import _FakeDB,_prior,_failed
    heading={'id':'h','type':'heading','level':2,'text':'社会经济概况'}
    prior=_prior([heading,{'id':'old','type':'paragraph','text':'粮食总产量13万吨。'}],
        [{'id':'c1','block_id':'old','source_ids':['s1'],'fact_refs':[],'claim_type':'regional_background'}])
    evidence=[SimpleNamespace(id='s1',text='2019年粮食总产量13万吨。')]
    groups=_card('2024年粮食总产量12.3万吨。')['groups']
    for current_groups,should_copy in ((None,True),(groups,False)):
        blocks=[heading,_failed()];issues=[]
        cg._recover_failed_blocks(_FakeDB([prior]),SimpleNamespace(id='chapter'),blocks,[],[],issues,[],[],
            facts=[],evidence_blocks=evidence,allowed_numbers={'13'},indicator_groups=current_groups)
        assert any('13万吨' in b.get('text','')for b in blocks)==should_copy
        if not should_copy:assert any(i['code']=='GENERATION_FAILED_BLOCK_REMOVED' for i in issues)


@pytest.mark.parametrize('value,expected',(('13',False),('12.3',True)))
def test_repair_validator_enforces_ledger_not_just_source_numbers(monkeypatch,value,expected):
    groups=_card('2024年粮食总产量12.3万吨。')['groups']
    blocks=_paragraph('粮食总产量13万吨。')
    monkeypatch.setattr(cg,'_sanitize_numbers',lambda *a,**k:{})
    def call(client,system,prompt,validate,**kwargs):
        payload={'blocks':_paragraph(f'粮食总产量{value}万吨。'),'claims':[]}
        validate(payload)
        return payload,{'input_tokens':1,'output_tokens':1}
    monkeypatch.setattr(cg,'_call_json',call)
    if not expected:
        # This stub directly forwards the validator; the real _call_json retries it.
        with pytest.raises(ValueError,match='REGIONAL_INDICATOR_NOT_SELECTED'):
            chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[],set(),{},
                chapter_research.ResearchOutcome(),{},issue_targets=['b1'],indicator_directives=ri.repair_directives(groups))
        assert blocks[0]['text']=='粮食总产量13万吨。'
    else:
        result,_=chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[],set(),{},
            chapter_research.ResearchOutcome(),{},issue_targets=['b1'],indicator_directives=ri.repair_directives(groups))
        assert result['applied']

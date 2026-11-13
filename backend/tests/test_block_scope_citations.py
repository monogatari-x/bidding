from app.services import chapter_generation as cg


def test_explicit_block_paraphrase_is_located_by_server_and_stays_unapproved():
    block={'id':'b1','type':'paragraph','text':'治理河段长度为372m。'}
    raw={'id':'c1','block_id':'b1','quote_scope':'block','quote_type':'paraphrase',
         'claim_type':'normative_requirement','source_ids':['s1'],'fact_refs':[]}
    issues=[]
    result=cg._normalize_claims([raw],[block],{'s1'},set(),issues,source_texts={'s1':'本工程治理长度372m。'})
    assert result[0]['quote']==block['text'] and result[0]['quote_type']=='paraphrase'
    assert not issues and not result[0].get('verified')
    # Source and block identity guards remain mandatory.
    for changed in [dict(raw,block_id='missing'),dict(raw,source_ids=['foreign']),
                    dict(raw,quote_type='verbatim'),dict(raw,quote_scope='unknown')]:
        issues=[]
        assert not cg._normalize_claims([changed],[block],{'s1'},set(),issues)
        assert issues


def test_proposed_method_scope_does_not_whitelist_engineering_numbers():
    block={'id':'b1','type':'paragraph','text':'拟采用洪峰流量19立方米每秒。'}
    raw={'id':'c1','block_id':'b1','quote_scope':'block','quote_type':'paraphrase',
         'claim_type':'proposed_method','source_ids':[],'fact_refs':[]}
    issues=[]
    claims=cg._normalize_claims([raw],[block],set(),set(),issues)
    assert claims and not issues
    assert cg._sanitize_numbers([block],claims,[],[],set(),[],[])  # still ungrounded

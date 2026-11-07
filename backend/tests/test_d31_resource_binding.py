from app.services import chapter_generation as cg
from tests.test_d27_personnel_number_binding import _roster,_resource,_source_text,_table_block,_source,_allowed,_fact


def test_original_row_number_does_not_prove_added_years_of_experience():
    rows=_roster();resource=_resource(rows);text=_source_text(rows)
    block=_table_block(rows,extra_column=('从业年限','15'))
    claims=[];cg._bind_adopted_table_sources(claims,[block],resource,text)
    redacted=cg._sanitize_numbers([block],claims,[],[_source(resource,text)],_allowed(text),[],[],adopted_resources=[resource])
    assert redacted['t1']['15']=='unsupported'
    assert all(row[-1]!='15'for row in block['rows'])
    assert all(row[6]==original['证号']for row,original in zip(block['rows'],rows))


def test_separately_cited_fact_still_supports_an_added_attribute():
    rows=_roster();resource=_resource(rows);text=_source_text(rows)
    block=_table_block(rows,extra_column=('从业年限','22'))
    fact=_fact('22年');claims=[{'id':'c','block_id':'t1','quote':'22年','source_ids':[],'fact_refs':[str(fact.id)]}]
    cg._bind_adopted_table_sources(claims,[block],resource,text)
    redacted=cg._sanitize_numbers([block],claims,[fact],[_source(resource,text)],_allowed(text,'22年'),[],[],adopted_resources=[resource])
    assert not redacted and all(row[-1]=='22'for row in block['rows'])

from types import SimpleNamespace
from copy import deepcopy
import json
import pytest
from app.services import chapter_generation as cg,chapter_repair


def test_numeric_repair_reports_exact_block_number_and_cited_source(monkeypatch):
    blocks=[{'id':'income','type':'paragraph','text':'2024年居民收入10元。'}]
    source=SimpleNamespace(id='source',text='2024年居民收入10元。')
    def call(client,system,prompt,validate,**kwargs):
        data={'blocks':[{'id':'income','type':'paragraph','text':'2024年居民收入999元。'}],
              'claims':[{'id':'claim','block_id':'income','quote':'2024年居民收入999元。','quote_type':'paraphrase','claim_type':'regional_background','source_ids':['source']}]}
        validate(data)
    monkeypatch.setattr(cg,'_call_json',call)
    original=deepcopy(blocks)
    with pytest.raises(ValueError) as caught:
        chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[source],{'2024','10'},{},SimpleNamespace(sources=[],public_alias={}),{},issue_targets=['income'])
    assert all(value in str(caught.value)for value in ['income','999','source'])
    assert blocks==original

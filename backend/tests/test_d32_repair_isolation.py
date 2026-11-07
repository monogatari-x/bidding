from types import SimpleNamespace
import json
from copy import deepcopy
from app.services import chapter_generation as cg, chapter_repair


def test_invalid_batch_falls_back_to_individual_blocks(monkeypatch):
    sizes=[]
    blocks=[{'id':'a','type':'paragraph','text':'原工作说明。'},{'id':'b','type':'paragraph','text':'另一工作说明。'}]
    def call(client,system,prompt,validate,**kwargs):
        payload=json.loads(prompt);sizes.append(len(payload['blocks']))
        if len(payload['blocks'])>1:raise cg.LLMError('LLM_OUTPUT_INVALID','One response failed validation')
        data={'blocks':deepcopy(payload['blocks']),'claims':[]}
        data['blocks'][0]['text']='开展资料整理和专业复核。'
        validate(data)
        return data,{'input_tokens':1,'output_tokens':1}
    monkeypatch.setattr(cg,'_call_json',call)
    result,_=chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[],set(),{},SimpleNamespace(sources=[],public_alias={}),{},issue_targets=['a','b'])
    assert sizes==[2,1,1]
    assert result['applied'] and not result['errors'] and not result['remaining_block_ids']
    assert result['split_batches'][0]['failed_attempt_usage']=='unknown'

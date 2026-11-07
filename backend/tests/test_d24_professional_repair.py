from copy import deepcopy
import json
from types import SimpleNamespace
import pytest
from app.services import chapter_generation as cg,chapter_repair


@pytest.mark.parametrize('change', ['valid','forbidden','drop_row','change_header','number'])
def test_professional_repair_keeps_other_blocks_and_strict_validation(monkeypatch,change):
    blocks=[{'id':'b1','type':'table','headers':['候选','采用条件'],'rows':[['土堤','按地形核验'],['组合断面','适应中等承载力地基']]},
            {'id':'b2','type':'paragraph','text':'保持原文，不属于此次修复。'}]
    context={'findings':{'b1':'不得预设组合断面地基等级'},'forbidden_by_block':{'b1':['适应中等承载力地基']},'skill_hash':'frozen-review-skill'}
    seen={}
    def call(client,system,prompt,validate,**kwargs):
        value=json.loads(prompt);seen.update(value);seen['purpose']=kwargs['purpose']
        data={'blocks':deepcopy(value['blocks']),'claims':[]}
        if change!='forbidden':data['blocks'][0]['rows'][1][1]='按实际荷载、地层与变形要求核验'
        if change=='drop_row':data['blocks'][0]['rows'].pop()
        if change=='change_header':data['blocks'][0]['headers']=['删除','列名']
        if change=='number':data['blocks'][0]['rows'][1][1]='承载力必须为999kPa'
        validate(data)
        return data,{'input_tokens':1,'output_tokens':1,'retries':0}
    monkeypatch.setattr(cg,'_call_json',call)
    def run():return chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[],set(),{},SimpleNamespace(sources=[],public_alias={}),{},issue_targets=['b1'],review_context=context)
    if change=='valid':
        result,_=run();assert result['applied'] and not result['errors']
        assert blocks[1]['text']=='保持原文，不属于此次修复。'
        assert seen['professional_review']==context
        assert seen['purpose']=='professional-review-repair'
    else:
        original=deepcopy(blocks)
        with pytest.raises(ValueError):run()
        assert blocks==original

from types import SimpleNamespace
from copy import deepcopy
import json
from app.services import chapter_generation as cg,chapter_repair


def test_citation_model_receives_the_same_forward_writing_policy(monkeypatch):
    blocks=[{'id':'b','type':'paragraph','text':'整理已有资料。'}]
    context='本章直接介绍区域事实，来源留在引用附注。'
    def call(client,system,prompt,validate,**kwargs):
        assert context in system
        assert '优先只修正引用关联' in system
        data={'blocks':deepcopy(json.loads(prompt)['blocks']),'claims':[]}
        validate(data)
        return data,{}
    monkeypatch.setattr(cg,'_call_json',call)
    result,_=chapter_repair.repair_overview(SimpleNamespace(),blocks,[],[],[],set(),{},SimpleNamespace(sources=[],public_alias={}),{},issue_targets=['b'],writing_context=context)
    assert result['applied'] and not result['errors']

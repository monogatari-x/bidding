from copy import deepcopy
from types import SimpleNamespace
import pytest
from app.services.section_generation import generate_sections


def test_writing_policy_rejects_error_prose_without_deleting_technical_conditions():
    bad={'blocks':[{'id':'b','type':'paragraph','text':'资料依据不足，本段需重新生成。'}],'claims':[]}
    good={'blocks':[{'id':'b','type':'paragraph','text':'开展岩土参数分析与稳定计算，确定各段边坡坡比。'}],'claims':[]}
    def call(client,system,prompt,validate,**kwargs):
        with pytest.raises(ValueError,match='禁止的编辑过程'):
            validate(deepcopy(bad))
        validate(good)
        return good,{}
    result,_=generate_sections(call,SimpleNamespace(model='stub'),'','',
        [{'title':'工程区现状','forbidden_phrases':['资料依据不足']}],lambda data:None)
    assert result['blocks'][0]['text']==good['blocks'][0]['text']

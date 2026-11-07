from copy import deepcopy
import json
import pytest
from app.llm import LLMResult
from app.services import chapter_repair
from app.services.chapter_research import ResearchOutcome


class Client:
    model='stub'
    def __init__(self,data):self.data=data
    def chat(self,*a,**kw):
        return LLMResult(text=json.dumps(self.data,ensure_ascii=False),thinking='',model='stub',
            input_tokens=1,output_tokens=1,raw={})


@pytest.mark.parametrize('touch_protected',[False,True])
def test_targeted_table_repair_preserves_unselected_cells(touch_protected):
    blocks=[dict(id='b1',type='table',caption='职责',headers=['岗位','职责','权限'],
        rows=[['专业负责人','编制并校核','提出提资条件']])]
    before=deepcopy(blocks);new=deepcopy(blocks)
    new[0]['rows'][0][1]='组织编制，安排独立校核'
    if touch_protected:new[0]['rows'][0][2]='重新定义权限'
    result,_=chapter_repair.repair_overview(Client({'blocks':new,'claims':[]}),blocks,[],[],[],set(),{},ResearchOutcome(),{},
        issue_targets=['b1'],review_context={'findings':{'b1':'只修职责'},'editable_table_cells':{'b1':[[0,1]]}})
    if touch_protected:
        assert not result['applied'] and result['errors'] and blocks==before
    else:
        assert result['applied'] and not result['errors']
        assert blocks[0]['rows'][0]==['专业负责人','组织编制，安排独立校核','提出提资条件']

from copy import deepcopy
from types import SimpleNamespace as S
import json
import pytest
from app.llm import LLMError, LLMResult
from app.services import generation_evidence_review as er, generation_style_review as sr
from app.services.chapter_research import ResearchOutcome


class Client:
    model='stub'
    def __init__(self, findings):self.findings=findings
    def chat(self,*args,**kwargs):
        return LLMResult(text=json.dumps({'findings':self.findings},ensure_ascii=False),
            thinking='',model='stub',input_tokens=3,output_tokens=2,raw={})


def test_audit_keeps_actual_quoted_block_and_has_no_approval_output():
    b=[dict(id='b1',type='paragraph',text='工程段水深流急，存在遮挡。')]
    result,_=er.audit(Client([dict(block_id='b1',quote='工程段水深流急',reason='来源未说明水深流速')]),b,[],[],{},skill={})
    assert result['findings'][0]['quote']=='工程段水深流急'


@pytest.mark.parametrize('finding',[
    dict(block_id='absent',quote='工程段水深流急',reason='无据'),
    dict(block_id='b1',quote='这里不是正文的句子',reason='无据'),
    dict(block_id='b1',quote='工程段水深流急',reason='无据',approved=True),
])
def test_audit_rejects_fabricated_targets_or_approval(finding):
    with pytest.raises(LLMError):
        er.audit(Client([finding]),[dict(id='b1',type='paragraph',text='工程段水深流急。')],[],[],{},skill={})


def test_failed_evidence_review_preserves_body_and_requires_review(monkeypatch):
    def failure(*a,**k):raise LLMError('LLM_NETWORK_ERROR','network unavailable')
    monkeypatch.setattr(er,'audit',failure)
    blocks=[dict(id='b1',type='paragraph',text='项目负责人组织现场调查。')];before=deepcopy(blocks)
    result,_=sr.revise(None,blocks,[],[],[],set(),{},ResearchOutcome(),{},
        skill={'generation_evidence_review':True,'generation_brief':'先核事实。'},chapter=S(title='难点',section_key=None))
    assert blocks==before and result['remaining']=={'_review':['GENERATION_EVIDENCE_REVIEW_FAILED']}


def test_no_finding_review_accounts_usage_without_repair(monkeypatch):
    monkeypatch.setattr(er,'audit',lambda *a,**k:({'findings':[]},{'input_tokens':5,'output_tokens':2}))
    blocks=[dict(id='b1',type='paragraph',text='项目负责人组织现场调查。')]
    result,usage=sr.revise(None,blocks,[],[],[],set(),{},ResearchOutcome(),{},
        skill={'generation_evidence_review':True,'generation_brief':'先核事实。'},chapter=S(title='难点',section_key=None))
    assert result['remaining']=={} and not result['attempted'] and usage['input_tokens']==5


def test_generation_pipeline_calls_enabled_audit(as_alice, monkeypatch):
    from uuid import UUID, uuid4
    from app.config import settings
    from app.db import SessionLocal
    from app.models import RequirementRevision
    from app.seed import TENANT_DEMO
    from app.services import chapter_generation as cg, skills
    load=skills.load_skill
    def selected(*a,**k):
        return {**load(*a,**k),'generation_evidence_review':True,'generation_brief':'现状有依据，未来任务照常安排。'}
    monkeypatch.setattr(skills,'load_skill',selected)
    monkeypatch.setattr(settings,'generation_evidence_review',True)
    calls=[]
    monkeypatch.setattr(er,'audit',lambda *a,**k:(calls.append(a[1]) or {'findings':[]},{'input_tokens':7,'output_tokens':1}))
    class Writer:
        model='stub'
        def chat(self,*args,**kwargs):
            return LLMResult(text=json.dumps({'blocks':[{'id':'b1','type':'paragraph','text':'项目负责人组织相关专业进行现场核对，记录问题并跟踪处理。'}],
                'claims':[],'open_questions':[],'requirement_responses':[
                    {'requirement_id':rid,'block_ids':['b1'],'coverage':'addressed','note':'响应组织和处理安排'}]},ensure_ascii=False),
                thinking='',model='stub',input_tokens=1,output_tokens=1,raw={})
    monkeypatch.setattr(cg,'AnthropicCompatClient',Writer)
    p=as_alice.post('/api/v1/projects',json={'name':'证据审阅管线','engineering_type':'river','service_stage':'实施阶段'}).json()
    with SessionLocal() as db:
        req=RequirementRevision(tenant_id=TENANT_DEMO,project_id=UUID(p['id']),logical_id=uuid4(),revision=1,
            category='service',scope_type='project_common',quote='说明现场问题的受理与专业处理安排。',status='candidate',mandatory=True,is_disqualifying=False)
        db.add(req);db.commit();rid=str(req.id)
    ch=as_alice.post(f"/api/v1/projects/{p['id']}/chapters",json={'title':'后续服务',
        'requirement_revision_ids':[rid],'target_length':1000}).json()
    response=as_alice.post(f"/api/v1/chapters/{ch['id']}/generate",json={})
    assert response.status_code==200,response.text
    assert len(calls)==1
    assert response.json()['usage']['input_tokens']>=8

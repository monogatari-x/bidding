"""Real model-repair validator probes; no network, no program deletion."""
from copy import deepcopy
import json
from types import SimpleNamespace as S
from app.llm import LLMResult
from app.services import generation_style_review as sr
from app.services.chapter_research import ResearchOutcome


class Stub:
    model='stub'
    def __init__(self, text): self.text=text; self.calls=[]
    def chat(self, system, messages, **kwargs):
        self.calls.append((system,messages))
        value={'blocks':[{'id':'b1','type':'paragraph','text':self.text}], 'claims':[]}
        return LLMResult(text=json.dumps(value,ensure_ascii=False),thinking='',model='stub',input_tokens=1,output_tokens=1,raw={})


def _review(client, blocks):
    skill={'chapters':{}, 'system':'真实条件与拟采取的动作分开。',
           'generation_brief':'直接写岗位和处理流程。', 'generation_review_phrases':['本章不','不预设']}
    return sr.revise(client,blocks,[],[],[],set(),{},ResearchOutcome(),{},
        skill=skill,chapter=S(title='现场服务',section_key=None))


def test_no_model_call_when_no_style_failure():
    client=Stub('unused'); blocks=[dict(id='b1',type='paragraph',text='项目负责人组织专业人员到场。')]
    before=deepcopy(blocks)
    result,_=_review(client,blocks)
    assert not result['attempted'] and not client.calls and blocks==before


def test_model_rewrites_target_without_erasing_or_touching_other_blocks():
    client=Stub('项目负责人受理问题后组织相关专业到场，处理意见记入服务台账。')
    blocks=[dict(id='b1',type='paragraph',text='本章不自行设定具体小时数。'),
            dict(id='b2',type='paragraph',text='资料管理员整理服务记录。')]
    untouched=deepcopy(blocks[1])
    result,usage=_review(client,blocks)
    assert result['changed']==['b1'] and result['remaining']=={}
    assert len(blocks)==2 and blocks[1]==untouched
    assert client.calls and '直接写岗位' in client.calls[0][0]
    assert usage['input_tokens']>0


def test_rejected_rewrite_keeps_original_and_reports_unfixed():
    original='本章不自行设定具体小时数。'
    client=Stub(original); blocks=[dict(id='b1',type='paragraph',text=original)]
    before=deepcopy(blocks)
    result,_=_review(client,blocks)
    assert result['attempted'] and result['remaining']=={'b1':['本章不']}
    assert result['changed']==[] and blocks==before
    assert result['repair']['errors']


def test_diagram_applicability_is_checked_without_excluding_frozen_assets():
    block={'id':'fig1','type':'diagram','caption':'服务流程',
           'applicability':'本章不表示已发生变更。','nodes':[{'id':'a','label':'受理'},{'id':'b','label':'回复'}]}
    assert sr.hits([block],['本章不'])=={'fig1':['本章不']}


def test_contract_finding_triggers_model_revision_without_style_keyword():
    client=Stub('项目负责人组织专业人员完成当前阶段设计文件，经校审后提交发包人。')
    blocks=[dict(id='b1',type='paragraph',text='项目负责人负责新增施工图设计。')]
    skill={'chapters':{},'system':'只承担本次合同服务。',
           'generation_brief':'明确当前阶段交付。','generation_review_phrases':['本章不']}
    result,_=sr.revise(client,blocks,[],[],[],set(),{},ResearchOutcome(),{},
        skill=skill,chapter=S(title='后续服务',section_key=None),project_stage='实施阶段',
        contract_issues=[dict(block_id='b1',code='SCOPE_INFLATION',message='不得新增未购买的施工图阶段。')])
    assert result['changed']==['b1'] and not result['remaining']
    assert client.calls and 'SCOPE_INFLATION' in client.calls[0][1][0]['content']

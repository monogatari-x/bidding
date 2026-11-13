from types import SimpleNamespace as S
from copy import deepcopy
from app.services import proposal_acceptance as pa, proposal_requirements as pr, chapter_generation as cg
from app.services.chapter_research import ResearchOutcome


def test_contract_condition_compiled_only_from_available_source():
    quote='承包人完成方案勘察设计后，经发包人内审合格并办理规划相关手续后，承包人方可进入施工图设计'
    obligations=[{'kind':'design_gate','quote':quote,'source_id':'s1'}]
    blocks=[{'id':'p','type':'paragraph','text':'各专业按计划提资并完成内部校审。'}];before=deepcopy(blocks);claims=[]
    result,usage=pa.apply(None,blocks,claims,[],[S(id='s1',text=quote)],set(),{},ResearchOutcome(),{},
                          obligations=obligations,skill_fragment='')
    assert blocks[0]==before[0] and len(blocks)==2
    assert not pr.contract_findings(obligations,blocks) and usage['input_tokens']==0
    assert claims[0]['source_ids']==['s1'] and claims[0]['quote_type']=='paraphrase'
    assert not cg._sanitize_numbers(deepcopy(blocks),claims,[],[S(id='s1',text=quote)],set(),[],[])
    result2,_=pa.apply(None,blocks,claims,[],[S(id='s1',text=quote)],set(),{},ResearchOutcome(),{},obligations=obligations,skill_fragment='')
    assert not result2['changed'] and len(blocks)==2
    no_source=[deepcopy(before[0])]
    fail,_=pa.apply(None,no_source,[],[],[],set(),{},ResearchOutcome(),{},obligations=obligations,skill_fragment='')
    assert len(no_source)==1 and fail['remaining_issues']
    fake=[{'kind':'design_gate','quote':quote+'并且必须另行付费','source_id':'s1'}]
    untrusted=[deepcopy(before[0])]
    rejected,_=pa.apply(None,untrusted,[],[],[S(id='s1',text=quote)],set(),{},ResearchOutcome(),{},obligations=fake,skill_fragment='')
    assert not rejected['compiled_controls']


def test_geology_to_flood_flow_mistake_is_not_confused_with_proper_interface():
    bad=[{'id':'b','type':'paragraph','text':'地质专业提供岩土参数，水文专业据此确定设计流量和边界水位。'}]
    good=[{'id':'b','type':'paragraph','text':'水文专业以流域及实测水文资料复核流量；地质专业向结构与地基设计提供岩土参数。'}]
    assert pa.method_findings(bad) and not pa.method_findings(good)
    legitimate=[{'id':'b','type':'paragraph','text':'地质专业给出下渗参数，水文专业结合设计暴雨与流域条件据此推求设计洪峰流量。'}]
    assert not pa.method_findings(legitimate)


def test_relative_day_labels_preserve_plans_but_never_whitelist_engineering_values():
    from tests.test_proposal_response_routing import plan
    evidence=[S(id='s',text='勘察设计总周期为合同签订之日起30日历天。')]
    paragraph={'id':'p','type':'paragraph','text':'拟定提资节点为D6、D12和D18。'}
    assert not cg._sanitize_numbers([plan(),deepcopy(paragraph)],[],[],evidence,set(),[],[])
    assert not cg._sanitize_numbers([deepcopy(paragraph)],[],[],evidence,set(),[],[],proposed_plan_blocks=[plan()])
    assert cg._sanitize_numbers([deepcopy(paragraph)],[],[],evidence,set(),[],[])
    for text in ['在D31提交。','在D18提交，桥梁跨度18米。','管径D18mm。','在D6小时完成。']:
        rejected=cg._sanitize_numbers([plan(),{'id':'p','type':'paragraph','text':text}],[],[],evidence,set(),[],[])
        assert rejected,text


def test_saved_control_fix_preserves_parent_and_does_not_approve(as_alice,monkeypatch):
    from pathlib import Path
    from uuid import UUID
    from datetime import date
    from app.db import SessionLocal
    from app.models import ChapterRevision,User
    from app.seed import TENANT_DEMO,USER_ALICE
    from app.services import skills,proposal_quality
    from app import llm
    from tests.test_d8_chapters import _block,_chapter
    pid=as_alice.post('/api/v1/projects',json={'name':'合同控制项持久化回归','engineering_type':'river','service_stage':'勘察设计'}).json()['id']
    quote='承包人完成方案勘察设计后，经发包人内审合格并办理规划相关手续后，承包人方可进入施工图设计'
    sid=_block(pid,quote);cid=_chapter(pid,[],title='项目总体方案')
    skill=skills.load_skill(root=Path(__file__).resolve().parents[1]/'skill_candidates/20261112-response-v165')
    monkeypatch.setattr(skills,'load_skill',lambda *a,**kw:skill)
    monkeypatch.setattr(llm,'quality_client',lambda *a:S(model='stub'))
    monkeypatch.setattr(proposal_quality,'audit',lambda *a,**kw:({'findings':[]},{}))
    with SessionLocal() as db:
        original={'blocks':[{'id':'p','type':'paragraph','text':'先组织方案校审并提交成果。'}],'claims':[],'requirement_responses':[]}
        base=ChapterRevision(tenant_id=TENANT_DEMO,chapter_id=UUID(cid),revision=1,content_json=original,
            input_snapshot={'as_of':date.today().isoformat(),'skill_content_hash':skill['content_hash'],
                'fact_revision_ids':[],'source_block_ids':[sid],'requirement_revision_ids':[],
                'contract_response':{'obligations':[{'kind':'design_gate','quote':quote,'source_id':sid}],'issues':[]}},
            issues=[{'code':'CONTRACT_DESIGN_GATE_MISSING','severity':'blocker','status':'found'}],
            open_questions=[],model='stub',status='draft',source_state='needs_check')
        db.add(base);db.commit();base_id=base.id
        new,changed=pa.repair_saved(db,db.get(User,USER_ALICE),base.id);db.commit()
        assert changed and new.revision==2 and new.base_revision==1
        assert new.status=='draft' and new.source_state=='needs_check'
        assert db.get(ChapterRevision,base_id).content_json==original
        assert not new.input_snapshot['contract_response']['issues']
        assert new.issues[0]['status']=='verified'
        same,changed=pa.repair_saved(db,db.get(User,USER_ALICE),new.id)
        assert not changed and same.id==new.id

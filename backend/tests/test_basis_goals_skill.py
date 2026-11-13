from copy import deepcopy
from functools import partial
from pathlib import Path
from types import SimpleNamespace as S
import json

import pytest
from app.llm import LLMResult
from app.services import skills, outline_plan, document_policy, chapter_generation as cg, generation_jobs, method_assets

ROOT = Path(__file__).resolve().parents[1]/'skill_candidates/20261112-basis-goals-v163'
SEDAR = ['工程概况', '勘察设计范围、勘察设计内容', '勘察设计依据、勘察设计工作目标',
         '勘察设计机构设置（框图）、岗位职责', '勘察设计说明和勘察设计方案', '拟投入的勘察设计人员',
         '勘察设计质量、进度、保密等保证措施', '勘察设计安全保证措施', '勘察设计工作重点、难点分析',
         '对本工程勘察设计的合理化建议']


@pytest.mark.parametrize('title', ['勘察设计依据、勘察设计工作目标','勘察设计依据与工作目标',
                                  '设计依据与目标','勘察设计依据','勘察设计工作目标'])
def test_basis_and_goals_has_distinct_substantive_guidance(title):
    skill = skills.load_skill(root=ROOT)
    for key in ['content:3','scoring:1','format:12']:
        guide = skills.select_chapter_guidance(title,skill=skill,section_key=key)
        assert guide['key']=='basis_goals'
        prompt = skills.build_prompt_fragment(skill,title,section_key=key)
        assert '采购要求与项目资料的采用' in prompt and '成果检验' in prompt and '【成稿要求】' in prompt
        assert skills.generation_for_chapter(skill,title,section_key=key)['quality_review']
        assert document_policy.effective_target(S(title=title,target_length=3200),guide['recommended_length'])==1600


def test_all_ten_real_sedar_roots_pass_preflight_with_new_skill():
    skill = skills.load_skill(root=ROOT)
    planned = [{'title':title,'level':1,'section_key':f'content:{i+1}','target_length':3200} for i,title in enumerate(SEDAR)]
    assert outline_plan.preflight_skill_bindings(planned,skill)==[]
    assert planned[2]['target_length']==1600
    assert all(skills.build_prompt_fragment(skill,c['title'],section_key=c['section_key']) for c in planned)
    assert skills.select_chapter_guidance('完全未知用途章节',skill=skill) is None


def test_actual_generation_jobs_submission_preflights_all_ten_roots(as_alice,monkeypatch):
    from uuid import UUID,uuid4
    from app.db import SessionLocal
    from app.models import Project,Chapter
    pid=as_alice.post('/api/v1/projects',json={'name':'色达真实目录回归','engineering_type':'river','service_stage':'勘察设计'}).json()['id']
    with SessionLocal() as db:
        p=db.get(Project,UUID(pid))
        for index,title in enumerate(SEDAR):
            db.add(Chapter(tenant_id=p.tenant_id,project_id=p.id,title=title,level=1,order_no=index+1,
                           target_length=3200,status='draft',archived=False,section_key=f'content:{index+1}'))
        db.commit()
    skill=skills.load_skill(root=ROOT)
    monkeypatch.setattr(generation_jobs.skills,'try_load_skill',lambda **kw:(skill,None))
    scheduled=[]
    monkeypatch.setattr(generation_jobs.POOL,'submit',lambda *a:scheduled.append(a))
    response=as_alice.post(f'/api/v1/projects/{pid}/generation-jobs',json={'request_key':str(uuid4())})
    assert response.status_code==202,response.text
    assert response.json()['total']==10 and response.json()['skill']['version']=='1.6.3'
    assert len(scheduled)==1


@pytest.mark.parametrize('broken',[None,[],['first','second'],[{'id':'n1','label':'唯一节点'}]])
def test_invalid_flow_is_rewritten_inside_model_validation(broken):
    catalog={'workflow':{'type':'diagram','kind':'flow','title':'工作流程'}}
    paragraph={'id':'b1','type':'paragraph','text':'开展资料核对并衔接设计工作。'}
    diagram={'id':'b2','type':'diagram','asset_key':'workflow','caption':'工作流程','applicability':'本次勘察设计服务',
             'nodes':broken,'edges':[['n1','n2']]}
    valid=deepcopy(diagram);valid['nodes']=[{'id':'n1','label':'核对资料'},{'id':'n2','label':'设计校审'}]
    calls=[]
    class Client:
        def chat(self,system,messages,**kw):
            calls.append(messages)
            return LLMResult(text=json.dumps({'blocks':[paragraph,diagram if len(calls)==1 else valid]}),
                             thinking='',model='stub',input_tokens=1,output_tokens=1,raw={})
    data,usage=cg._call_json(Client(),'system','prompt',partial(cg._chapter_validator,asset_catalog=catalog))
    assert len(calls)==2 and usage['retries']==1
    assert method_assets.resolve(data['blocks'][1],catalog)['nodes']==valid['nodes']


def test_invalid_fixed_asset_or_unknown_asset_still_fails():
    paragraph={'id':'p','type':'paragraph','text':'正常正文'}
    with pytest.raises(ValueError,match='未知或类型不匹配'):
        cg._chapter_validator({'blocks':[paragraph,{'id':'g','type':'diagram','asset_key':'unknown'}]},asset_catalog={})

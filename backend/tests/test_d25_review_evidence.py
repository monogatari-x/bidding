from copy import deepcopy
import hashlib,json
from uuid import UUID
import pytest
from tests.test_d19_research import project
from tests.test_d24_design_basis import payload
from app.db import SessionLocal
from app.models import Project,SourceBlock,DocumentVersion,Document
from app.services import public_research,professional_repair,chapter_repair
from app.services.design_basis import usable_metadata


@pytest.mark.parametrize('change',['valid','local_only','deleted','other_project','future','tampered'])
def test_review_adds_only_usable_verified_standard(project,change):
    with SessionLocal()as db:
        p=db.get(Project,UUID(project));value=payload()
        if change=='future':value['standards'][0]['effective_from']='2027-01-01'
        ids=public_research.store_source(db,p,title='审读标准增补测试',text=json.dumps(value,ensure_ascii=False))
        block=db.get(SourceBlock,UUID(ids[0]));doc=db.get(Document,db.get(DocumentVersion,block.document_version_id).document_id)
        doc.title='标准核验元数据';doc.role='standard';doc.classification='public';doc.lifecycle_status='active'
        if change=='local_only':doc.classification='local_only'
        if change=='deleted':doc.lifecycle_status='deleted'
        if change=='other_project':
            other=Project(tenant_id=p.tenant_id,name='其他工程',engineering_type='river',service_stage='实施',owner_id=p.owner_id)
            db.add(other);db.flush();doc.project_id=other.id
        if change=='tampered':block.text=block.text.replace('SL 72-2013','SL 72-2025')
        db.flush()
        if change=='valid':
            evidence,added=professional_repair.review_evidence(db,p.id,[],ids,'2026-01-14')
            assert [str(x.id)for x in evidence]==ids and added==ids
            # 再次引用同一来源，不产生虚假的新增记录，也不丢原来源。
            assert professional_repair.review_evidence(db,p.id,ids,ids,'2026-01-14')[1]==[]
        else:
            with pytest.raises(ValueError):professional_repair.review_evidence(db,p.id,[],ids,'2026-01-14')


@pytest.mark.parametrize('change',['valid','missing_page','wrong_source','oversize','bool_page'])
def test_limited_extract_needs_exact_origin(change):
    data=payload();item=data['standards'][0]
    extract={'source_url':item['source_url'],'page':24,'clause':'4.4.1','text':'经人工核对的有限范围定义。'}
    if change=='missing_page':extract.pop('page')
    if change=='wrong_source':extract['source_url']='https://wrong.example/source'
    if change=='oversize':extract['text']='甲'*601
    if change=='bool_page':extract['page']=True
    item['verified_extracts']=[extract]
    assert usable_metadata(json.dumps(data),'2026-01-14') is (change=='valid')


def test_large_resource_table_repair_isolated_without_losing_blocks():
    blocks=[{'id':f'b{i}','type':'paragraph'}for i in range(5)]
    blocks.insert(2,{'id':'large','type':'table','rows':[['a']]*46})
    ordered=[b['id']for b in blocks]
    batches=list(chapter_repair.repair_batches(ordered,blocks))
    assert batches==[['b0','b1'],['large'],['b2','b3','b4']]
    assert sum(batches,[])==ordered


@pytest.mark.parametrize('change',['same','changed_review','tampered'])
def test_repair_checkpoint_resumes_valid_batches_and_revalidates(tmp_path,monkeypatch,change):
    from types import SimpleNamespace
    from app.services import chapter_generation as cg
    client=SimpleNamespace(model='deepseek-v4.1-flash')
    original=[{'id':f'b{x}','type':'paragraph','text':'原有方法'}for x in range(5)]
    seen=[];failing=True
    def call(client,system,prompt,validate,**kwargs):
        value=json.loads(prompt);ids=[b['id']for b in value['blocks']];seen.append(ids)
        if ids==['b4'] and failing:raise cg.LLMError('MODEL_OUTPUT_INVALID','模拟单批中断')
        result={'blocks':deepcopy(value['blocks']),'claims':[]}
        for b in result['blocks']:b['text']='经审阅修订的方法'
        validate(result);return result,{'input_tokens':3,'output_tokens':2,'retries':0}
    monkeypatch.setattr(cg,'_call_json',call)
    context={'findings':{'b0':'明确方法'}}
    def run():
        blocks=deepcopy(original)
        result,usage=chapter_repair.repair_overview(client,blocks,[],[],[],set(),{},
            SimpleNamespace(sources=[],public_alias={}),{},issue_targets=[b['id']for b in blocks],
            review_context=context,checkpoint_dir=tmp_path)
        return blocks,result,usage
    blocks,result,usage=run()
    assert result['remaining_block_ids']==['b4'] and len(list(tmp_path.glob('*.json')))==1
    failing=False;seen.clear()
    if change=='changed_review':context['findings']['b0']='另一项审阅要求'
    if change=='tampered':
        p=next(tmp_path.glob('*.json'));data=json.loads(p.read_text('utf-8'))
        data['result']['blocks'][0]['text']='被改成未经核验的方法';p.write_text(json.dumps(data),encoding='utf-8')
        with pytest.raises(ValueError,match='断点被修改'):run()
        assert not seen
    else:
        blocks,result,usage=run()
        assert not result['remaining_block_ids'] and all(b['text']=='经审阅修订的方法'for b in blocks)
        assert seen==([['b4']]if change=='same'else[['b0','b1','b2','b3'],['b4']])
        assert usage['cached_batches']==(1 if change=='same'else 0)

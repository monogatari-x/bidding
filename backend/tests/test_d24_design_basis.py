import json
import pytest
from app.services.design_basis import usable_metadata,SCHEMA


def payload():
    return {'schema':SCHEMA,'as_of':'2026-01-14','standards':[{'code':'SL 72-2013','name':'水利建设项目经济评价规范','source_url':'https://std.samr.gov.cn/example','effective_from':'2014-02-25','effective_until':'2026-03-22'}]}


@pytest.mark.parametrize('change,expected',[
    ('valid',True),('future',False),('expired',False),('different_asof',False),
    ('no_url',False),('invalid_date',False),('empty',False),('list',False),('bad_item',False)])
def test_verified_metadata_date_and_structure(change,expected):
    data=payload()
    if change=='future':data['standards'][0]['effective_from']='2026-03-22'
    if change=='expired':data['standards'][0]['effective_until']='2026-01-14'
    if change=='different_asof':data['as_of']='2026-02-01'
    if change=='no_url':data['standards'][0]['source_url']=''
    if change=='invalid_date':data['standards'][0]['effective_from']='unknown'
    if change=='empty':data['standards']=[]
    if change=='list':data=[]
    if change=='bad_item':data['standards']=['text']
    assert bool(usable_metadata(json.dumps(data),'2026-01-14')) is expected


def test_catalog_keeps_published_but_not_effective_economic_standard_out():
    from pathlib import Path
    from datetime import date
    catalog=json.loads((Path(__file__).resolve().parents[2]/'docs/transfer/2026-10-29-D24-规范核验数据.json').read_text('utf-8'))
    def select(day):
        return [x['code']for x in catalog['standards']if x['effective_from']<=day and (not x.get('effective_until')or day<x['effective_until'])]
    assert 'SL 72-2013' in select('2026-01-14')
    assert 'SL/T 72-2025' not in select('2026-01-14')
    assert 'SL/T 72-2025' in select('2026-03-22')
    assert 'SL 72-2013' not in select('2026-03-22')


@pytest.mark.parametrize('change,expected',[
    ('valid',True),('local_only',False),('deleted',False),('other_project',False),('wrong_asof',False),('tampered',False)])
def test_supplemental_metadata_respects_project_permission_and_time(project,change,expected):
    from uuid import UUID
    from app.db import SessionLocal
    from app.models import Project,SourceBlock,DocumentVersion,Document
    from app.services import public_research,chapter_generation as cg
    with SessionLocal() as db:
        p=db.get(Project,UUID(project))
        value=payload()
        if change=='wrong_asof':value['as_of']='2026-02-01'
        ids=public_research.store_source(db,p,title='标准元数据测试',text=json.dumps(value,ensure_ascii=False))
        block=db.get(SourceBlock,UUID(ids[0]))
        v=db.get(DocumentVersion,block.document_version_id);doc=db.get(Document,v.document_id)
        doc.role='standard';doc.title='标准核验元数据';doc.classification='public';doc.lifecycle_status='active'
        if change=='local_only':doc.classification='local_only'
        if change=='deleted':doc.lifecycle_status='deleted'
        if change=='tampered':block.text=block.text.replace('SL 72-2013','SL 72-2025')
        if change=='other_project':
            other=Project(tenant_id=p.tenant_id,name='另一工程',engineering_type='river',service_stage='实施',owner_id=p.owner_id)
            db.add(other);db.flush();doc.project_id=other.id
        db.flush()
        found,ignored=cg._resolve_evidence(db,p.id,[],as_of='2026-01-14',include_design_basis=True)
        assert bool(found) is expected
        assert not ignored
        # 没有开启能力的主包，不得因新资料进入而悄悄改变普通证据选择。
        assert cg._resolve_evidence(db,p.id,[],as_of='2026-01-14')[0]==[]


from tests.test_d19_research import project

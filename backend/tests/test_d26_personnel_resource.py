from types import SimpleNamespace as S
from uuid import uuid4
import hashlib,json
import pytest
from app.models import DocumentVersion
from app.services.resource_context import adopted_personnel_table
from app.services.section_generation import validate_business_tables_and_bases


@pytest.fixture
def roster(monkeypatch):
    from app import storage
    pid,tenant,sid=uuid4(),uuid4(),uuid4()
    columns=['序号','本项目\n任职','姓名','职称','专业','执业或职业资格证明','备注']
    rawrows=[columns,['']*9]+[[str(i),'专业负责人','人员'+str(i),'高级工程师','水利','职称证','高级','CERT-'+str(i),'/']for i in range(15)]
    data={'historical_replay_only':True,'decision':{'as_of':'2026-01-14'},'anchor':'tbl0005','original_sha256':'a'*64,'rows':rawrows}
    raw=json.dumps(data).encode();monkeypatch.setattr(storage,'open_object',lambda _:raw)
    project=S(id=pid,tenant_id=tenant);source=S(id=sid,document_version_id=uuid4())
    version=S(document_id=uuid4(),object_key='selected',sha256=hashlib.sha256(raw).hexdigest())
    doc=S(project_id=pid,tenant_id=tenant,lifecycle_status='active',classification='redacted_allowed')
    db=S(get=lambda model,key:version if model is DocumentVersion else doc)
    fact=S(id=uuid4(),project_id=pid,tenant_id=tenant,key='historical_personnel_replay_adoption',status='confirmed',confirmation_id=uuid4(),source_ids=[str(sid)],conditions={'valid_replay_as_of':'2026-01-14','anchor':'tbl0005','original_sha256':'a'*64,'selected_rows':15})
    return db,project,fact,source,version,doc


def test_full_roster_and_literal_attribute_checks(roster):
    db,p,f,s,_,_=roster;t=adopted_personnel_table(db,p,[f],[s],as_of='2026-01-14')
    rows=[[r[c]for c in t['columns']]for r in t['rows']];body={'blocks':[{'type':'table','headers':t['columns'],'rows':rows}]}
    validate_business_tables_and_bases(body,{'resource_table':t})
    body['blocks'][0]['rows']=rows[:-1]
    with pytest.raises(ValueError):validate_business_tables_and_bases(body,{'resource_table':t})
    rows[0][1]='另一个姓名';body['blocks'][0]['rows']=rows
    with pytest.raises(ValueError):validate_business_tables_and_bases(body,{'resource_table':t})


@pytest.mark.parametrize('change',['unconfirmed','other_date','missing_source','private','deleted','wrong_tenant','changed_payload'])
def test_unavailable_or_changed_roster_not_accepted(roster,change):
    db,p,f,s,v,d=roster;sources=[s]
    if change=='unconfirmed':f.confirmation_id=None
    if change=='other_date':f.conditions['valid_replay_as_of']='2025-01-14'
    if change=='missing_source':sources=[]
    if change=='private':d.classification='private'
    if change=='deleted':d.lifecycle_status='deleted'
    if change=='wrong_tenant':d.tenant_id=uuid4()
    if change=='changed_payload':v.sha256='0'*64
    if change in('unconfirmed','other_date'):
        assert adopted_personnel_table(db,p,[f],sources,as_of='2026-01-14')is None
    else:
        with pytest.raises(Exception):adopted_personnel_table(db,p,[f],sources,as_of='2026-01-14')

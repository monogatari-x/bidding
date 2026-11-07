"""Project roster selection is complete, scoped and never confirms deployment."""
from types import SimpleNamespace
from uuid import uuid4
import pytest
from app.db import SessionLocal
from app.models import ExpertPerson,PersonnelAssignment,User
from app.seed import TENANT_DEMO,TENANT_OTHER
from app.services import personnel


def test_project_filter_precedes_pagination_and_does_not_cross_tenants(as_alice):
    name='历史清单-'+uuid4().hex
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        ids=[]
        for tenant,assignment,person_name in [(TENANT_DEMO,name,'目标人员'),(TENANT_OTHER,name,'外租户人员'),(TENANT_DEMO,name+'其他','其他项目人员')]:
            p=ExpertPerson(tenant_id=tenant,name=person_name,created_by=user.id,verification_status='candidate',availability='unknown')
            db.add(p);db.flush();ids.append(p.id)
            db.add(PersonnelAssignment(tenant_id=tenant,person_id=p.id,project_name=assignment,role='项目负责人',created_by=user.id,import_key=uuid4().hex))
        db.commit()
        result=personnel.query_for_ai(db,user,historical_project_name=name,limit=1)
        assert result['total']==1 and [x['id']for x in result['items']]==[str(ids[0])]
        assert result['items'][0]['usable_for_assignment'] is False


def test_same_project_more_than_twelve_are_not_silently_omitted(monkeypatch):
    def profile(n):
        return dict(id=str(uuid4()),name='人员'+str(n),education=None,title='工程师',specialties=[],certificates=[],
            availability='unknown',verification_status='candidate',usable_for_assignment=False,attributes={},sources=[],
            assignments=[{'project_name':'样本工程'}],cautions=['待核'])
    rows=[profile(n)for n in range(15)];calls=[]
    def query(db,user,**kwargs):
        calls.append(kwargs);return {'total':15,'items':rows}
    monkeypatch.setattr(personnel,'query_for_ai',query)
    monkeypatch.setattr('app.services.public_research.store_source',lambda *a,**k:[str(uuid4())])
    result=personnel.chapter_candidates(None,None,SimpleNamespace(name='样本工程'),SimpleNamespace(title='拟投入的勘察设计人员'))
    assert len(result['items'])==15 and len(set(result['person_ids']))==15
    assert calls==[{'historical_project_name':'样本工程','limit':100}]
    assert all(not p['usable_for_assignment']for p in result['items'])


def test_incomplete_project_page_refused_before_model_source_creation(monkeypatch):
    monkeypatch.setattr(personnel,'query_for_ai',lambda *a,**k:{'total':101,'items':[{}]*100})
    with pytest.raises(Exception)as caught:
        personnel.chapter_candidates(None,None,SimpleNamespace(name='大项目'),SimpleNamespace(title='人员配置'))
    assert 'PERSONNEL_CONTEXT_TOO_LARGE' in str(caught.value.detail)

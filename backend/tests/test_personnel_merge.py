from uuid import uuid4
import pytest
from app.db import SessionLocal
from app.models import User, ExpertPerson
from app.seed import USER_ADMIN, TENANT_OTHER
from app.services import personnel


def test_merge_preserves_sources_assignments_redirect_and_retry(client):
    with SessionLocal() as db:
        user = db.get(User, USER_ADMIN)
        name = '合并测试' + uuid4().hex
        a = personnel.create_person(db, user, {'name': name, 'title': '工程师', 'sources': [{'file': 'a'}]})
        b = personnel.create_person(db, user, {'name': name, 'title': '高级工程师', 'sources': [{'file': 'b'}],
            'assignments': [{'project_name': '历史项目', 'role': '负责人'}]})
        aid, bid = a.id, b.id
        personnel.merge_people(db, user, aid, [bid])
        db.commit()
        result = personnel.list_people(db, user, q=name)
        assert result['total'] == 1
        p = result['items'][0]
        assert len(p['sources']) == 2 and len(p['assignments']) == 1
        assert p['conflicts'] and p['availability'] == 'unknown'
        assert personnel.get_person(db, user, bid).id == aid
        personnel.merge_people(db, user, aid, [bid])
        db.commit()
        assert len(personnel.get_person(db, user, aid).sources) == 2
        assert db.get(ExpertPerson, bid) is not None


def test_merge_rejects_other_tenant(client):
    with SessionLocal() as db:
        user = db.get(User, USER_ADMIN)
        a = personnel.create_person(db, user, {'name': '隔离测试'})
        b = ExpertPerson(tenant_id=TENANT_OTHER, name='隔离测试')
        db.add(b); db.flush()
        with pytest.raises(Exception) as exc:
            personnel.merge_people(db, user, a.id, [b.id])
        assert '无权访问' in str(exc.value)
        db.rollback()

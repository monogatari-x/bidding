"""人员库：隔离、维护权限、版本、来源导入及AI可用性语义。"""
from uuid import uuid4, UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import User, ExpertPerson, PersonnelAssignment
from app.seed import TENANT_DEMO, TENANT_OTHER, USER_ADMIN
from app.routers import personnel as personnel_router
from app.services import personnel


@pytest.fixture()
def admin(app):
    # 主会话负责正式入口注册；也允许本模块独立验证。
    if not any(getattr(route, 'path', None) == '/api/v1/personnel' for route in app.routes):
        app.include_router(personnel_router.router, prefix='/api/v1')
    with TestClient(app) as client:
        client.headers['X-POC-User'] = 'poc-admin'
        yield client


@pytest.fixture()
def viewer(app, admin):
    account = 'personnel-viewer-' + uuid4().hex
    with SessionLocal() as db:
        db.add(User(tenant_id=TENANT_DEMO, account=account, display_name='只读用户'))
        db.commit()
    with TestClient(app) as client:
        client.headers['X-POC-User'] = account
        yield client


def _payload(name=None, location=0, *, identity_key=None, title='高级工程师'):
    row = {'name': name or '测试专家-' + uuid4().hex[:8],
        'attributes': {'organization': '测试设计院', 'specialties': ['水文', '水利规划'],
                       'education': '本科', 'title': title, 'experience_years': 12,
                       'experience_text': '原文明确从事水文设计12年'},
        'qualifications': [{'name': '注册土木工程师', 'number': 'TEST-注册-001', 'specialty': '水利水电'}],
        'historical_assignments': [{'project_name': '历史河道项目', 'role': '水文专业负责人',
                                   'specialty': '水文', 'source_refs': [{'table_index': 0, 'row_index': location}]}],
        'availability_status': 'unknown',
        'source_refs': [{'source_id': 'source-a', 'table_index': 0, 'row_index': location,
                         'quote': '拟投入人员汇总表：水文专业负责人'}]}
    if identity_key:
        row['identity_key'] = identity_key
    return {'schema_version': '1', 'sources': [{'source_id': 'source-a', 'sha256': 'a' * 64,
                                               'filename': '方案.docx', 'project_name': '历史河道项目'}],
            'people': [row]}


def _import(payload):
    with SessionLocal() as db:
        user = db.get(User, USER_ADMIN)
        return personnel.import_reference_people(db, user, payload)


def test_create_default_unknown_and_source_privacy(admin):
    created = admin.post('/api/v1/personnel', json={'name': '陈测试', 'specialties': ['地质'],
        'sources': [{'filename': '方案.docx', 'quote': '身份证110101199001011234 电话13812345678',
                     'id_number': '110101199001011234'}]})
    assert created.status_code == 201, created.text
    data = created.json()
    assert data['availability'] == 'unknown' and data['verification_status'] == 'candidate'
    assert '110101199001011234' not in created.text and '13812345678' not in created.text
    assert 'id_number' not in data['sources'][0]
    assert data['can_manage'] is True
    forbidden_input = admin.post('/api/v1/personnel', json={'name': '不应保存', 'id_number': '110101199001011234'})
    assert forbidden_input.status_code == 422


def test_readonly_user_can_query_but_not_mutate(admin, viewer):
    response = admin.post('/api/v1/personnel', json={'name': '只读检查专家'})
    assert response.status_code == 201
    pid = response.json()['id']
    assert viewer.get('/api/v1/personnel/' + pid).status_code == 200
    assert viewer.get('/api/v1/personnel').json()['can_manage'] is False
    assert viewer.post('/api/v1/personnel', json={'name': '越权创建'}).status_code == 403
    assert viewer.patch('/api/v1/personnel/' + pid, json={'row_version': 1, 'title': '越权修改'}).status_code == 403


def test_cross_tenant_read_query_and_update_are_isolated(admin, app):
    response = admin.post('/api/v1/personnel', json={'name': '隔离检查-' + uuid4().hex})
    data = response.json()
    with TestClient(app) as client:
        client.headers['X-POC-User'] = 'carol'
        assert client.get('/api/v1/personnel/' + data['id']).status_code == 403
        assert client.get('/api/v1/personnel', params={'q': data['name']}).json()['items'] == []
        assert client.post('/api/v1/personnel:query', json={'q': data['name']}).json()['items'] == []
        assert client.patch('/api/v1/personnel/' + data['id'], json={'row_version': 1, 'name': '被改名'}).status_code == 403
    assert admin.get('/api/v1/personnel/' + data['id']).json()['name'] == data['name']


def test_update_requires_current_version_and_does_not_erase_other_fields(admin):
    first = admin.post('/api/v1/personnel', json={'name': '乐观锁专家', 'specialties': ['水工'], 'education': '硕士'}).json()
    changed = admin.patch('/api/v1/personnel/' + first['id'], json={'row_version': 1, 'availability': 'available',
        'verification_status': 'verified', 'availability_note': '负责人已确认本次排期'})
    assert changed.status_code == 200, changed.text
    assert changed.json()['education'] == '硕士' and changed.json()['row_version'] == 2
    stale = admin.patch('/api/v1/personnel/' + first['id'], json={'row_version': 1, 'education': '本科'})
    assert stale.status_code == 409
    invalid = admin.patch('/api/v1/personnel/' + first['id'], json={'row_version': 2, 'availability': None})
    assert invalid.status_code == 422
    assert admin.get('/api/v1/personnel/' + first['id']).json()['education'] == '硕士'


def test_import_is_idempotent_and_same_name_is_not_identity(admin):
    payload = _payload()
    first = _import(payload)
    again = _import(payload)
    assert first['created'] == 1 and again['skipped'] == 1 and again['created'] == 0
    assert again['person_ids'] == first['person_ids']
    other = _payload(payload['people'][0]['name'], location=1)
    second = _import(other)
    assert second['created'] == 1 and second['person_ids'] != first['person_ids']
    a = admin.get('/api/v1/personnel/' + first['person_ids'][0]).json()
    assert len(a['assignments']) == 1 and a['assignments'][0]['is_historical'] is True
    assert a['availability'] == 'unknown'


def test_strong_identity_merge_preserves_conflicting_values_and_replay(admin):
    identity = 'certificate-hash-' + uuid4().hex
    payload = _payload(identity_key=identity)
    first = _import(payload)
    second_payload = _payload(payload['people'][0]['name'], location=2, identity_key=identity, title='工程师')
    second = _import(second_payload)
    assert second['merged'] == 1 and second['person_ids'] == first['person_ids']
    data = admin.get('/api/v1/personnel/' + first['person_ids'][0]).json()
    assert data['title'] == '高级工程师'
    assert data['verification_status'] == 'disputed'
    assert data['conflicts'][0]['field'] == 'title'
    assert data['conflicts'][0]['incoming'] == '工程师'
    assert _import(second_payload)['skipped'] == 1
    assert len(admin.get('/api/v1/personnel/' + first['person_ids'][0]).json()['assignments']) == 2


def test_ai_query_filters_role_specialty_title_without_claiming_availability(admin):
    payload = _payload()
    _import(payload)
    query = {'q': payload['people'][0]['name'], 'specialty': '水文', 'role': '水文专业负责人', 'title': '高级工程师'}
    result = admin.post('/api/v1/personnel:query', json=query)
    assert result.status_code == 200, result.text
    data = result.json()
    assert len(data['items']) == 1
    person = data['items'][0]
    assert person['usable_for_assignment'] is False
    assert person['sources'][0]['sha256'] == 'a' * 64
    assert any('历史方案' in caution for caution in person['cautions'])
    assert admin.post('/api/v1/personnel:query', json={**query, 'availability': 'available'}).json()['items'] == []
    assert admin.post('/api/v1/personnel:query', json={**query, 'role': '地质负责人'}).json()['items'] == []


def test_db_rejects_assignment_to_other_tenant_person(admin):
    created = admin.post('/api/v1/personnel', json={'name': '数据库隔离专家'}).json()
    with SessionLocal() as db:
        db.add(PersonnelAssignment(tenant_id=TENANT_OTHER, person_id=UUID(created['id']),
            project_name='另一租户项目', role='负责人', import_key=uuid4().hex))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


def test_import_without_source_hash_is_not_silently_accepted(admin):
    payload = _payload()
    payload['sources'] = []
    result = _import(payload)
    assert result['created'] == 0
    assert result['issues'] == [{'row': 0, 'code': 'SOURCE_HASH_MISSING'}]

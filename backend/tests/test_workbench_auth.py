from uuid import uuid4
import json
import pytest
from urllib.error import HTTPError
from app.config import settings
from app import workbench_auth as wa

@pytest.fixture
def workbench(monkeypatch):
    monkeypatch.setattr(settings, "auth_mode", "workbench")
    monkeypatch.setattr(settings, "workbench_tenant_id", str(uuid4()))
    identity = {"id": str(uuid4()), "name": "真实用户", "role": "user"}
    class Response:
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def read(self, limit): return json.dumps(identity).encode()
    def open_identity(req, timeout):
        assert req.headers['Authorization'] == 'Bearer valid-session'
        return Response()
    monkeypatch.setattr(wa, "urlopen", open_identity)
    return identity


def test_no_poc_fallback(client, workbench):
    assert client.get('/api/v1/auth/me', headers={'X-POC-User':'alice'}).status_code == 401
    result = client.get('/api/v1/auth/me', headers={'Authorization':'Bearer valid-session','X-POC-User':'alice'})
    assert result.status_code == 200
    assert result.json()['account'] == 'owui:' + workbench['id']
    assert result.json()['display_name'] == '真实用户'
    assert client.get('/api/v1/auth/me', headers={'Authorization':'Bearer valid-session'}).json()['id'] == result.json()['id']


def test_invalid_and_unavailable(client, workbench, monkeypatch):
    def invalid(*args, **kw): raise HTTPError('internal',401,'invalid',{},None)
    monkeypatch.setattr(wa,'urlopen',invalid)
    assert client.get('/api/v1/auth/me',headers={'Authorization':'Bearer invalid','X-POC-User':'alice'}).status_code == 401
    def unavailable(*args, **kw): raise TimeoutError()
    monkeypatch.setattr(wa,'urlopen',unavailable)
    assert client.get('/api/v1/auth/me',headers={'Authorization':'Bearer expired'}).status_code == 503


def test_pending_and_nonmember(client, workbench):
    headers={'Authorization':'Bearer valid-session'}
    workbench['role']='pending'
    assert client.get('/api/v1/auth/me',headers=headers).status_code == 401
    workbench['role']='admin'  # Workbench administrator is not a project member.
    project=client.post('/api/v1/projects',headers=headers,json={'name':'账号隔离测试','engineering_type':'river','service_stage':'初设'})
    assert project.status_code == 201, project.text
    workbench['id']=str(uuid4())
    other=client.get('/api/v1/auth/me',headers=headers)
    assert other.status_code == 200
    assert client.get('/api/v1/projects/'+project.json()['id'],headers=headers).status_code in (403,404)

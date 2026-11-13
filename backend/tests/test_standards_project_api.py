from app.services import standards_lookup


def test_standards_search_requires_project_membership(as_alice, as_bob, monkeypatch):
    pid = as_alice.post('/api/v1/projects', json={'name': '规范检索权限回归', 'engineering_type': 'river', 'service_stage': '初设'}).json()['id']
    class Gateway:
        calls = 0
        def search(self, query, **kw):
            self.calls += 1
            return {'status': 'candidate', 'validity_verified': False, 'files': []}
        def get_clause(self, file_id, seg_id):
            self.calls += 1
            return {'status': 'candidate', 'validity_verified': False, 'text': '真实原段'}
    gateway = Gateway()
    monkeypatch.setattr(standards_lookup, 'gateway', lambda: gateway)
    assert as_bob.post(f'/api/v1/projects/{pid}/standards/search', json={'query': '堤防'}).status_code == 403
    assert as_bob.get(f'/api/v1/projects/{pid}/standards/files/78/clauses/88005').status_code == 403
    assert gateway.calls == 0
    good = as_alice.post(f'/api/v1/projects/{pid}/standards/search', json={'query': '堤防'})
    assert good.status_code == 200 and good.json()['validity_verified'] is False
    clause = as_alice.get(f'/api/v1/projects/{pid}/standards/files/78/clauses/88005')
    assert clause.status_code == 200 and clause.json()['status'] == 'candidate'
    assert gateway.calls == 2


def test_generation_lookup_never_promotes_candidates(monkeypatch):
    from types import SimpleNamespace as S
    monkeypatch.setenv('BIDPOC_STANDARDS_LOOKUP_ENABLED', '1')
    monkeypatch.setattr(standards_lookup, 'gateway', lambda: S(retrieve=lambda *a, **kw: {
        'status': 'candidate', 'validity_verified': False, 'extracts': [{'text': '候选原段'}]}))
    result = standards_lookup.for_generation('overall')
    assert result['attempted'] and result['validity_verified'] is False and result['automatic_approval'] is False
    assert standards_lookup.for_generation('personnel')['attempted'] is False

"""Installation must not replace an existing executable tool or expand permissions."""
import importlib.util
import io
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

import pytest

PATH = Path(__file__).resolve().parents[2] / 'integrations/openwebui/install_standards_tool.py'
spec = importlib.util.spec_from_file_location('standards_tool_installer', PATH)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class Responses:
    def __init__(self, data):
        self.data, self.requests = iter(data), []

    def open(self, request, **kw):
        self.requests.append(request)
        return io.BytesIO(json.dumps(next(self.data)).encode())


def test_dry_run_has_no_post_and_no_permission_mutation():
    response = Responses([{'role': 'admin'}, []])
    with patch.object(installer, 'build_opener', return_value=response):
        result = installer.install('http://localhost:8080', 'test', 'class Tools: pass', apply=False)
    assert result['status'] == 'ready_to_create'
    assert all(r.get_method() == 'GET' for r in response.requests)


def test_conflicting_existing_tool_never_gets_overwritten():
    response = Responses([{'role': 'admin'}, [{'id': installer.TOOL_ID}],
                          {'content': 'different code', 'access_grants': [installer.READ_GRANT]}])
    with patch.object(installer, 'build_opener', return_value=response):
        with pytest.raises(RuntimeError, match='conflicts'):
            installer.install('http://localhost:8080', 'test', 'class Tools: pass', apply=True)
    assert all(r.get_method() == 'GET' for r in response.requests)


def test_exact_existing_tool_is_idempotent():
    source = 'class Tools: pass'
    response = Responses([{'role': 'admin'}, [{'id': installer.TOOL_ID}],
                          {'content': source, 'access_grants': [installer.READ_GRANT]}])
    with patch.object(installer, 'build_opener', return_value=response):
        result = installer.install('http://localhost:8080', 'test', source, apply=True)
    assert result['status'] == 'already_installed'
    assert all(r.get_method() == 'GET' for r in response.requests)


def model():
    return {'id': 'preset-water-scheme', 'base_model_id': 'deepseek-chat', 'name': '水利工程方案写作',
            'meta': {'toolIds': ['existing_tool'], 'capabilities': {'file_context': True}},
            'params': {'system': 'do not print or replace', 'temperature': 0.3},
            'is_active': True, 'access_grants': [installer.READ_GRANT], 'version_id': 'original'}


def test_model_binding_preserves_other_fields_and_input():
    before = model()
    original = deepcopy(before)
    after = installer.model_binding(before)
    assert before == original
    assert after['meta']['toolIds'] == ['existing_tool', installer.TOOL_ID]
    assert after['meta']['capabilities'] == before['meta']['capabilities']
    for key in installer.MODEL_FIELDS:
        if key != 'meta':
            assert after[key] == before[key]
    assert installer.model_binding(after) == after


def test_model_race_aborts_before_post():
    before = model()
    changed = deepcopy(before)
    changed['params']['temperature'] = 0.6
    source = 'class Tools: pass'
    response = Responses([{'role': 'admin'}, before, [{'id': installer.TOOL_ID}],
                          {'content': source, 'access_grants': [installer.READ_GRANT]}, changed])
    with patch.object(installer, 'build_opener', return_value=response):
        with pytest.raises(RuntimeError, match='Model changed'):
            installer.install('http://localhost:8080', 'test', source, apply=True,
                              bind_model='preset-water-scheme')
    assert all(r.get_method() == 'GET' for r in response.requests)


def test_binding_dry_run_reports_only_target_tools_and_no_post():
    before = model()
    response = Responses([{'role': 'admin'}, before, []])
    with patch.object(installer, 'build_opener', return_value=response):
        result = installer.install('http://localhost:8080', 'test', 'class Tools: pass',
                                   bind_model='preset-water-scheme')
    assert result['model']['old_toolIds'] == ['existing_tool']
    assert result['model']['new_toolIds'] == ['existing_tool', installer.TOOL_ID]
    assert 'do not print' not in json.dumps(result)
    assert all(r.get_method() == 'GET' for r in response.requests)

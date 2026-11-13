import hashlib
from unittest.mock import patch

import pytest

from app.services.standards_gateway import StandardsGateway, StandardsGatewayError, _NoRedirect


def test_search_matches_edition_not_mentions_and_enforces_local_limit():
    gateway = StandardsGateway()
    rows = [{'file_id': i, 'std_no': code, 'paragraphs': [{'seg_id': i * 10}]} for i, code in
            [(1, 'GB 51018-2014'), (2, 'GB 50286-2013'), (3, 'GB 50286-2013')]]
    with patch.object(gateway, '_json', return_value={'files': rows}):
        data = gateway.search('GB 50286', standard_number='GB50286—2013', limit=1)
    assert [r['file_id'] for r in data['files']] == [2]
    assert data['validity_verified'] is False


def test_extract_preserves_raw_source_and_cannot_masquerade_as_verified():
    gateway = StandardsGateway()
    text = '10.1.3 修建与堤防交叉、连接的各类建筑物、构筑物，应进行洪水影响评价。'
    with patch.object(gateway, '_json', return_value={'file_id': 78, 'std_no': 'GB 50286-2013',
            'paragraphs': [{'seg_id': 88005, 'para_no': '10.1.3', 'content': text}]}):
        result = gateway.get_clause(78, 88005)
    assert result['text'] == text
    assert result['content_sha256'] == hashlib.sha256(text.encode()).hexdigest()
    assert result['page'] is None and result['validity_verified'] is False
    assert result['source_url'].endswith('/api/files/78/content')


@pytest.mark.parametrize('paragraphs', [[], [{'seg_id': 2, 'highlighted': '仅摘要'}],
    [{'seg_id': 2, 'content': 'a'}, {'seg_id': 2, 'content': 'b'}]])
def test_no_missing_or_ambiguous_raw_extracts(paragraphs):
    gateway = StandardsGateway()
    with patch.object(gateway, '_json', return_value={'file_id': 1, 'paragraphs': paragraphs}):
        with pytest.raises(StandardsGatewayError):
            gateway.get_clause(1, 2)


def test_reject_injected_paths_and_redirects():
    gateway = StandardsGateway()
    with pytest.raises(ValueError):
        gateway.get_clause('../admin', 1)
    with pytest.raises(StandardsGatewayError):
        _NoRedirect().redirect_request(None, None, 302, '', {}, 'http://other-service/')

import ssl

import httpx
import pytest

from app.llm import AnthropicCompatClient, LLMError


@pytest.mark.parametrize('exc,reason', [
    (httpx.ConnectError('[SSL: UNEXPECTED_EOF_WHILE_READING] private-url-secret'), 'tls'),
    (httpx.ConnectError('private-url-secret'), 'connection'),
    (httpx.ReadTimeout('private-url-secret'), 'timeout'),
    (httpx.ConnectTimeout('private-url-secret'), 'timeout'),
    (httpx.ProxyError('private-url-secret'), 'proxy'),
    (httpx.RemoteProtocolError('private-url-secret'), 'protocol'),
])
def test_safe_network_reason_no_retry(monkeypatch, exc, reason):
    calls = []

    def post(*args, **kwargs):
        calls.append(1)
        raise exc

    monkeypatch.setattr(httpx, 'post', post)
    client = AnthropicCompatClient(base_url='https://example.invalid', api_key='private-key')
    with pytest.raises(LLMError) as caught:
        client.chat('test', [])
    assert caught.value.code == 'LLM_NETWORK_ERROR'
    assert caught.value.network_reason == reason
    assert 'private' not in str(caught.value)
    assert len(calls) == 1


def test_tls_cause_is_classified_without_raw_error():
    from app.llm import network_failure_reason
    exc = httpx.ConnectError('connection failed')
    exc.__cause__ = ssl.SSLError('private TLS details')
    assert network_failure_reason(exc) == 'tls'

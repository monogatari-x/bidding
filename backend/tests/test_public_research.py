import pytest
from types import SimpleNamespace
from app.services import public_research as pr


@pytest.mark.parametrize('url', ['file:///etc/passwd', 'http://127.0.0.1/', 'http://192.168.0.10/',
                                'http://user:pass@example.com/', 'https://example.com:8901/'])
def test_private_and_non_public_urls_are_rejected(url):
    with pytest.raises(ValueError):
        pr.validate_url(url)


def test_tool_results_are_returned_to_model_and_trace_preserved(monkeypatch):
    calls = []
    results = [
        [{'type':'tool_use', 'id':'one', 'name':'search_public_web', 'input':{'query':'某县 气候'}}],
        [{'type':'tool_use', 'id':'two', 'name':'read_public_page', 'input':{'url':'https://example.gov.cn/a'}}],
        [{'type':'text', 'text':'资料已取得'}],
    ]
    class Client:
        def chat(self, system, messages, **kwargs):
            calls.append(list(messages))
            return SimpleNamespace(raw={'content':results.pop(0)}, text='资料已取得', model='test', input_tokens=1, output_tokens=2)
    monkeypatch.setattr(pr, 'search_public_web', lambda q: [{'url':'https://example.gov.cn/a', 'title':'气候'}])
    monkeypatch.setattr(pr, 'read_public_page', lambda u: {'url':u,'text':'测试来源原文','title':'气候','fetched_at':'2026-10-28'})
    report = pr.research_region('某县', client=Client())
    assert len(report['pages']) == 1
    assert len(report['trace']) == 3
    assert calls[1][-1]['content'][0]['tool_use_id'] == 'one'
    assert '测试来源原文' in calls[2][-1]['content'][0]['content']


def test_unknown_tool_is_not_executed():
    class Client:
        def chat(self, *args, **kwargs):
            return SimpleNamespace(raw={'content':[{'type':'tool_use','id':'one','name':'delete_file','input':{}}]},
                                   text='',model='test',input_tokens=1,output_tokens=1)
    report = pr.research_region('某县', client=Client(), max_rounds=1)
    assert report['pages'] == []
    assert report['trace'][0]['error'] is True

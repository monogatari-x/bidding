from types import SimpleNamespace
from app.services import chapter_generation as cg, chapter_repair


def test_reference_and_current_research_survive_full_contract_evidence_budget():
    contract = [f'contract-{n}' for n in range(25)]
    research = [f'public-{n}' for n in range(8)]
    rows = [('optional-old-page', '公开检索：旧材料'), ('reference', '授权参考：本项目正式方案')]
    ordered, limit = cg._overview_evidence_order(contract, research, rows)
    selected = ordered[:limit]
    assert set(contract + research + ['reference']) <= set(selected)
    assert 'optional-old-page' not in selected
    assert len(ordered) == len(set(ordered))


def test_no_published_year_is_injected_into_static_geography_paragraph(monkeypatch):
    monkeypatch.setattr(cg, '_sanitize_numbers', lambda *args, **kwargs: {})
    def unexpected(*args, **kwargs):
        raise AssertionError('Static geography must not be rewritten just to add a publication-year preface')
    monkeypatch.setattr(cg, '_call_json', unexpected)
    blocks = [{'id':'s1b4','type':'paragraph','text':'县域地势南高北低，以山谷相间地貌为主。'}]
    research = SimpleNamespace(sources=[{'published_date':'2019-06-12','block_ids':['source']}], public_alias={})
    result, _ = chapter_repair.repair_overview(SimpleNamespace(),blocks,[{'block_id':'s1b4','source_ids':['source']}],[],[],set(),{},research,{})
    assert not result['attempted']

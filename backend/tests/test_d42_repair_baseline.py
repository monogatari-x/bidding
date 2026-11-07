"""Explicit branching from a reviewed draft retains optimistic concurrency checks."""
from uuid import uuid4
import pytest
from tests.test_d39_review_fixes import _run_repair_with_claims,_claim


def _repair(monkeypatch,head,expected=None,move=False):
    return _run_repair_with_claims(monkeypatch,text='原审读段落。',new_text='修正后的审读段落。',
        claims_factory=lambda sid,text:[_claim('c1',text,sid)],findings={'b1':'按审读修正'},
        newer_head_id=head,expected_latest_revision_id=expected,move_head_during_call=move)


def test_reviewed_old_baseline_requires_explicit_current_head(monkeypatch):
    with pytest.raises(ValueError,match='Chapter changed after'):
        _repair(monkeypatch,uuid4())


def test_reviewed_old_baseline_creates_new_revision_above_current_head(monkeypatch):
    head=uuid4();r,_=_repair(monkeypatch,head,head)
    assert r.base_revision==7 and r.revision==9
    assert r.input_snapshot['professional_review']['expected_latest_revision_id']==str(head)
    assert r.content_json['blocks'][0]['text']=='修正后的审读段落。'


@pytest.mark.parametrize('moved_during_call',(False,True))
def test_changed_head_rejects_stale_branch(monkeypatch,moved_during_call):
    head=uuid4()
    expected=head if moved_during_call else uuid4()
    with pytest.raises(ValueError,match='Chapter changed'):
        _repair(monkeypatch,head,expected,moved_during_call)

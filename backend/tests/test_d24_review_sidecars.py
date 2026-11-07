from copy import deepcopy
from app.services import review_sidecars


def test_repair_invalidates_only_related_conclusions_without_resolving_missing_evidence():
    content = {'blocks': [{'id': 'b1', 'text': 'new body'}], 'requirement_responses': [
        {'requirement_id': 'r1', 'block_ids': ['b1', 'b2'], 'coverage': 'partial', 'note': 'old conclusion'},
        {'requirement_id': 'r2', 'block_ids': ['b3'], 'coverage': 'full'}]}
    questions = [{'block_id': 'b1', 'question': 'Old resource gap'},
                 {'block_id': 'b3', 'question': 'Still missing qualification evidence'}]
    issues = [{'code': 'STYLE_META', 'block_id': 'b1', 'status': 'verified'},
              {'code': 'PROFESSIONAL_REVIEW', 'block_id': 'b1', 'status': 'applied'}]
    original = deepcopy((content, questions, issues))
    updated, q, lint, counts = review_sidecars.invalidate(content, questions, issues, ['b1'], 'rev-old')
    assert counts == {'questions': 1, 'responses': 1, 'issues': 1}
    assert updated['blocks'] == content['blocks']
    assert updated['requirement_responses'][0]['coverage'] == 'partial'
    assert updated['requirement_responses'][0]['review_basis_stale']
    assert q[0]['question'] == 'Old resource gap' and q[0]['review_basis_stale']
    assert q[1] == questions[1]  # a rewritten paragraph is no proof of qualification
    assert lint[0]['review_basis_stale'] and lint[1] == issues[1]
    assert (content, questions, issues) == original
    again, q2, _, _ = review_sidecars.invalidate(updated, q, lint, ['b1'], 'rev-new')
    assert q2[0]['review_basis_revision_id'] == 'rev-old'
    assert again['requirement_responses'][0]['review_basis_revision_id'] == 'rev-old'

"""Invalidate conclusions tied to replaced text without inventing new conclusions."""
from copy import deepcopy


def invalidate(content, questions, issues, changed_ids, basis_revision_id):
    content, questions, issues = deepcopy(content), deepcopy(questions), deepcopy(issues)
    changed = set(changed_ids)
    affected = {'questions': 0, 'responses': 0, 'issues': 0}

    def mark(item, key):
        item.setdefault('review_basis_revision_id', str(basis_revision_id))
        item['review_basis_stale'] = True
        affected[key] += 1

    for item in questions:
        if isinstance(item, dict) and item.get('block_id') in changed:
            mark(item, 'questions')
    for item in content.get('requirement_responses', []):
        if changed.intersection(item.get('block_ids', [])):
            mark(item, 'responses')
    for item in issues:
        # A newly applied professional finding is distinct from an old lint conclusion.
        if item.get('block_id') in changed and item.get('code') != 'PROFESSIONAL_REVIEW':
            mark(item, 'issues')
    return content, questions, issues, affected

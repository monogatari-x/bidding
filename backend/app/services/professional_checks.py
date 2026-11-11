"""Deterministic basis checks; citing a code never proves professional adequacy."""
import hashlib
import json
import re

from app.services import design_basis, issue_state

_STANDARD = re.compile(r'(?:GB(?:/T)?|SL(?:/T)?|DL(?:/T)?|CJJ(?:/T)?|DB\d*(?:/T)?)\s*\d+(?:\.\d+)?\s*[-—－]\s*\d{4}')


def normalized(value):
    return re.sub(r'\s+', '', value).replace('—', '-').replace('－', '-')


def standards_issues(chapter, blocks, claims, evidence, *, skill, as_of):
    from app.services import skills
    from app.services.chapter_generation import _block_search_text
    guidance = skills.select_chapter_guidance(chapter.title, skill=skill, section_key=chapter.section_key)
    if not guidance or guidance['key'] not in skill['manifest'].get('standard_basis_chapters', []):
        return []
    verified = {}
    for source in evidence:
        if (design_basis.usable_metadata(source.text, as_of)
                and hashlib.sha256(source.text.encode()).hexdigest() == source.content_sha256):
            verified[str(source.id)] = {normalized(x['code']) for x in json.loads(source.text)['standards']}
    if not verified:
        return [issue_state.make_issue('STANDARD_BASIS_UNAVAILABLE', 'blocker',
            '本章缺少已核验且适用于编制时点的规范依据；专业包内有目录不等于本项目已取得可引用依据。请补充后重生成或复核。')]
    issues, cited = [], False
    for block in blocks:
        codes = {normalized(x) for x in _STANDARD.findall(_block_search_text(block))}
        if not codes:
            continue
        source_ids = {str(s) for c in claims if c.get('block_id') == block['id'] for s in c.get('source_ids', [])}
        supported = set().union(*(verified.get(s, set()) for s in source_ids)) if source_ids else set()
        if not codes <= supported:
            issues.append(issue_state.make_issue('STANDARD_CITATION_UNVERIFIED', 'blocker',
                '规范编号、版本或关联来源未由本项目有效规范依据支持，须核对后修订。',
                block_id=block['id'], detail={'codes': sorted(codes - supported)}))
        else:
            cited = True
    if not cited:
        issues.append(issue_state.make_issue('STANDARD_COVERAGE_MISSING', 'blocker',
            '本章未把可用规范依据落实到相关技术方法；须核对适用规范和对应论述，不能只追加编号清单。'))
    return issues

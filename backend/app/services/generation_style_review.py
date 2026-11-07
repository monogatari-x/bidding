"""Optional package-driven model revision. Never erase prose with code."""
from copy import deepcopy
from app.services import chapter_repair
from app.llm import LLMError


def hits(blocks, phrases):
    from app.services.chapter_generation import _block_search_text
    return {b['id']: [p for p in phrases if p in _block_search_text(b)]
            for b in blocks if b.get('type') in ('paragraph', 'table', 'list', 'diagram', 'equation')
            and any(p in _block_search_text(b) for p in phrases)}


def revise(client, blocks, claims, facts, evidence, allowed, consistency, research,
           doc_titles, *, skill, chapter, checkpoint_dir=None, contract_issues=None,
           project_stage=None, numeric_results=None):
    from app.services import skills
    skill = skills.generation_for_chapter(skill, chapter.title, section_key=getattr(chapter, 'section_key', None))
    phrases = skill.get('generation_review_phrases') or []
    before = hits(blocks, phrases)
    usage = {'input_tokens': 0, 'output_tokens': 0, 'retries': 0}
    evidence_reviews=[]
    def evidence_audit():
        from app.services import generation_evidence_review
        try:
            result, cost=generation_evidence_review.audit(client,blocks,facts,evidence,doc_titles,skill=skill)
            for key in usage:usage[key]+=int(cost.get(key) or 0)
            evidence_reviews.append(result)
            return [dict(block_id=i['block_id'],code='GENERATION_EVIDENCE_REVIEW_REQUIRED',
                message=i['reason']+'；正文原句：'+i['quote']) for i in result['findings']]
        except (ValueError, RuntimeError, LLMError) as exc:
            evidence_reviews.append({'error':str(exc),'review_completed':False})
            return None
    if skill.get('generation_evidence_review'):
        findings=evidence_audit()
        if findings is None:
            return {'attempted':True,'changed':[], 'before':before,
                'remaining':{'_review':['GENERATION_EVIDENCE_REVIEW_FAILED']},
                'evidence_reviews':evidence_reviews},usage
        contract_issues=list(contract_issues or [])+findings
    contract_messages={}
    for issue in contract_issues or []:
        bid=issue.get('block_id')
        if bid:
            before.setdefault(bid,[]).append(issue['code'])
            contract_messages.setdefault(bid,[]).append(issue['message'])
    if not before:
        return {'attempted': False, 'changed': [], 'remaining': {}, 'before': {},
                'evidence_reviews':evidence_reviews}, usage
    originals = {b['id']: deepcopy(b) for b in blocks}
    guidance = skills.select_chapter_guidance(chapter.title, skill=skill,
                                              section_key=getattr(chapter, 'section_key', None))
    context = {'findings': {bid: '请修正以下已检测问题：'+ '、'.join(found)
        +'；'+'；'.join(contract_messages.get(bid,[]))
        +'。改为具体工程事实、岗位动作或服务流程，保留有依据的数据和技术条件，不能改写成其他免责声明。'
        +'合同阶段只写本次已明确的服务；既有批准成果与本次新增交付分开。数值实质冲突须准确披露；'
        '不需要工程数量的管理说明直接写分段提资与校核动作，不反复重列数量，不得把差异说成一致。'
        for bid, found in before.items()},
        'forbidden_by_block': {bid: phrases for bid in before},
        'rules': skill['system'], 'chapter_guidance': guidance['content'] if guidance else '',
        'preserve_flow_structure': True,
        'generation_brief': skill['generation_brief']}
    result, repair_usage = chapter_repair.repair_overview(client, blocks, claims, facts, evidence,
        allowed, consistency, research, doc_titles, issue_targets=list(before),
        review_context=context, writing_context=skill['generation_brief'],
        checkpoint_dir=checkpoint_dir)
    for key in usage:usage[key]+=int(repair_usage.get(key) or 0)
    remaining=hits(blocks,phrases)
    if contract_issues:
        from app.services import consistency_rules, scope_lock
        from app.services.chapter_generation import _block_search_text
        fresh=scope_lock.detect_scope_inflation(blocks,scope_lock.scope_facts(facts),project_stage=project_stage)
        fresh+=consistency_rules.detect_unmarked_conflicts(
            [(b['id'], _block_search_text(b)) for b in blocks], numeric_results or [])
        for issue in fresh:
            if issue.get('block_id'):remaining.setdefault(issue['block_id'],[]).append(issue['code'])
    if skill.get('generation_evidence_review'):
        findings=evidence_audit()
        if findings is None:remaining.setdefault('_review',[]).append('GENERATION_EVIDENCE_REVIEW_FAILED')
        else:
            for issue in findings:remaining.setdefault(issue['block_id'],[]).append(issue['code'])
    return {'attempted': True, 'before': before, 'repair': result,
            'changed': [b['id'] for b in blocks if b != originals[b['id']]],
            'remaining': remaining,'evidence_reviews':evidence_reviews}, usage

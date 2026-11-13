"""Source-bound contract controls plus bounded correction of known method errors.

Rendering an already supplied contract condition is deterministic. It never
approves standards, invents corporate material or fabricates a design value.
"""
from copy import deepcopy
import hashlib
import re

from app.services import proposal_requirements as pr


def method_findings(blocks):
    result=[]
    for block in blocks:
        text=pr._block_text(block)
        bad=any(re.search(r'地质.{0,120}水文.{0,35}据此.{0,35}(?:设计流量|设计洪峰|洪峰流量|洪水流量)', sentence)
                and not re.search(r'降雨|暴雨|实测水文|历史洪水|流域|径流', sentence)
                for sentence in re.split(r'[。；\n]', text))
        if bad:
            result.append({'code':'HYDROLOGY_INTERFACE_INVALID','severity':'blocker','block_id':block['id'],
                'message':'地质参数不能单独确定设计流量。流量依据应为流域、降雨/实测水文资料；水面线衔接流量、断面、糙率与边界，地质成果供结构和地基设计。'})
    return result


def apply(client, blocks, claims, facts, evidence, allowed, consistency, research, doc_titles,
          *, obligations, skill_fragment):
    from app.services import chapter_generation as cg, chapter_repair
    before={b['id']:deepcopy(b) for b in blocks}
    contract=pr.contract_findings(obligations,blocks)
    negative=[i for i in contract if i['code']=='CONTRACT_PERIOD_EXEMPTION']+method_findings(blocks)
    usage={'input_tokens':0,'output_tokens':0,'retries':0}
    repair={'attempted':False,'applied':False}
    if negative:
        findings={i['block_id']:i['message'] for i in negative}
        context={'findings':findings,'contract_originals':obligations,
                 'require_correct_hydrology_interface':True}
        repair,usage=chapter_repair.repair_overview(client,blocks,claims,facts,evidence,allowed,
            consistency,research,doc_titles,issue_targets=list(findings),review_context=context,
            writing_context=skill_fragment)
    source_ids={str(e.id) for e in evidence}
    source_texts={str(e.id):re.sub(r'\s+','',e.text or '') for e in evidence}
    missing=[i for i in pr.contract_findings(obligations,blocks)
             if i['code'] in ('CONTRACT_DESIGN_GATE_MISSING','CONTRACT_RESPONSE_MISSING')]
    rows=[];bindings=[]
    for finding in missing:
        item=finding['detail'];kind=item['kind']
        ids=[item['source_id']] if item.get('source_id') else item.get('source_ids') or []
        if not ids or not set(ids)<=source_ids:
            continue  # no unscoped source, no invented response
        if not any(re.sub(r'\s+','',item['quote']) in source_texts[sid] for sid in ids):
            continue  # a source ID alone cannot authenticate a rewritten clause
        action=('项目负责人在施工图启动前核对并归档发包人内审及规划手续完成凭据，满足该条件后组织施工图提资和设计。'
                if kind=='design_gate' else
                '项目负责人登记通知并安排原编制专业核对，按该时限提交处理意见；需要现场处理时派员到场，留存受理、回复和交底记录。')
        rows.append([item['quote'],action])
        bindings.append({'kind':kind,'source_ids':ids,'quote_sha256':hashlib.sha256(item['quote'].encode()).hexdigest()})
    compiled=[]
    if rows:
        bid='contract_controls'
        while bid in before:bid+='x'
        table={'id':bid,'type':'table','caption':'合同履约节点与执行安排',
               'headers':['合同控制条件','执行安排'],'rows':rows}
        blocks.append(table)
        # Exact source excerpts in the first column; the entire table is
        # explicitly an authored response, never misrepresented as one quote.
        claim={'id':bid+'_source','block_id':bid,'quote':cg._block_search_text(table),
               'quote_type':'paraphrase','claim_type':'normative_requirement',
               'source_ids':list(dict.fromkeys(sid for b in bindings for sid in b['source_ids'])),'fact_refs':[]}
        claims.append(claim);compiled=[{'block_id':bid,'bindings':bindings}]
    changed=[b['id'] for b in blocks if before.get(b['id'])!=b]
    remaining=pr.contract_findings(obligations,blocks)+method_findings(blocks)
    return {'attempted':bool(negative or missing),'changed':changed,'compiled_controls':compiled,
            'targeted_repair':repair,'remaining_issues':remaining},usage


def repair_saved(db,user,base_id):
    """Run the same controls on a latest draft, preserving its immutable parent."""
    from uuid import UUID
    from app.models import ChapterRevision,Chapter,Project,FactRevision
    from app.llm import quality_client
    from app.services import chapter_generation as cg,skills,consistency_rules,review_sidecars,audit,issue_state,proposal_quality
    from app.services.chapter_research import ResearchOutcome
    from app.services.access import require_project_access
    base=db.get(ChapterRevision,UUID(str(base_id)))
    if not base or base.tenant_id!=user.tenant_id:raise ValueError('Revision unavailable')
    chapter=db.get(Chapter,base.chapter_id);project=db.get(Project,chapter.project_id)
    require_project_access(db,user,project.id,min_role='writer')
    head=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if head.id!=base.id or chapter.archived or base.needs_recheck:raise ValueError('Reviewed draft changed')
    snapshot=deepcopy(base.input_snapshot or {});skill=skills.load_skill()
    if snapshot.get('skill_content_hash')!=skill['content_hash']:raise ValueError('Reviewed Skill changed')
    if (snapshot.get('business_materials') or {}).get('status')=='needs_materials':return base,False
    facts=db.query(FactRevision).filter(FactRevision.project_id==project.id,
        FactRevision.id.in_([UUID(x) for x in snapshot.get('fact_revision_ids',[])])).all()
    facts,excluded=cg._filter_sourced_records(db,project.id,facts,snapshot.get('as_of'))
    if excluded or len(facts)!=len(snapshot.get('fact_revision_ids',[])):raise ValueError('Draft facts changed')
    evidence,ignored=cg._resolve_evidence(db,project.id,snapshot.get('source_block_ids',[]),
        as_of=snapshot.get('as_of'),max_blocks=None)
    if ignored:raise ValueError('Draft evidence changed')
    consistency={}
    for item in consistency_rules.check_numeric_consistency(facts):
        values=[item.get('sum'),item.get('diff'),item['total'].get('value'),
                f"{float(item.get('relative_diff') or 0)*100:.2f}",f"{float(item.get('relative_diff') or 0)*100:.1f}"]+[c.get('value')for c in item['components']]
        nums={cg._normalize_number(n)for v in values if v for n in cg._numbers_in(str(v))}
        for row in [item['total']]+item['components']:consistency.setdefault(row['fact_id'],set()).update(nums)
    content=deepcopy(base.content_json);blocks=content['blocks'];claims=content.get('claims',[])
    allowed=cg._allowed_number_corpus([],facts,evidence,project,chapter)
    for values in consistency.values():allowed|=values
    restored=[]
    if base.model!='manual':
        from app.services import proposed_schedule
        total=proposed_schedule.duration(evidence) if any(proposed_schedule.validated(b,evidence) for b in blocks) else None
        affected={i.get('block_id') for i in base.issues or [] if i.get('code') in (
            'FABRICATED_NUMBER','NUMERIC_BLOCK_UNSOURCED','UNSUPPORTED_BY_CITED_SOURCE','GENERATION_FAILED_BLOCK_REMOVED')}
        candidates=(snapshot.get('model_candidate') or {}).get('blocks',[])
        order=[b.get('id') for b in candidates]
        for raw in candidates:
            if raw.get('id') not in affected or raw.get('type')!='paragraph':continue
            if order.count(raw['id'])!=1:continue
            text=raw.get('text') or '';spans=proposed_schedule.reference_spans(text,total)
            numbers=list(re.finditer(r'\d+(?:\.\d+)?',text))
            if not numbers or not spans or not all(m.span() in spans for m in numbers):continue
            if any(c.get('block_id')==raw['id'] and c.get('claim_type')!='proposed_method' for c in claims):continue
            if cg._sanitize_numbers([deepcopy(raw)],[],facts,evidence,allowed,[],[],
                    consistency_numbers_by_fact=consistency,proposed_plan_blocks=blocks):continue
            current=next((i for i,b in enumerate(blocks) if b['id']==raw['id']),None)
            if current is None:
                # Restore the frozen candidate's exact relative position using
                # surviving ID anchors, without reordering other text.
                position=order.index(raw['id']);existing={b['id']:i for i,b in enumerate(blocks)}
                right=next((bid for bid in order[position+1:] if bid in existing),None)
                left=next((bid for bid in reversed(order[:position]) if bid in existing),None)
                if right is not None:current=existing[right]
                elif left is not None:current=existing[left]+1
                else:continue
                blocks.insert(current,deepcopy(raw));restored.append(raw['id'])
                continue
            if blocks[current]!=raw:
                blocks[current]=deepcopy(raw);claims[:]=[c for c in claims if c.get('block_id')!=raw['id']]
                restored.append(raw['id'])
    obligations=(snapshot.get('contract_response') or {}).get('obligations',[])
    client=quality_client()
    fragment=skills.build_prompt_fragment(skill,chapter.title,section_key=chapter.section_key)
    result,usage=apply(client,blocks,claims,facts,evidence,allowed,consistency,ResearchOutcome(),
        cg._document_titles(db,evidence),obligations=obligations,skill_fragment=fragment)
    result['changed']=list(dict.fromkeys(restored+result['changed']))
    result['restored_relative_day_blocks']=restored
    if result['remaining_issues']:raise ValueError('Acceptance controls still require review: '+str(result['remaining_issues']))
    if not result['changed']:return base,False
    if cg._sanitize_numbers(deepcopy(blocks),claims,facts,evidence,allowed,[],[],consistency_numbers_by_fact=consistency):
        raise ValueError('Repaired draft has ungrounded numbers')
    for old in base.content_json['blocks']:
        if old.get('type') in ('equation','diagram'):
            assert next(b for b in blocks if b['id']==old['id'])==old,'Frozen asset changed'
    extra=[];cg._ensure_unique_claim_ids(claims,extra);content['claims']=claims
    content,questions,issues,stale=review_sidecars.invalidate(content,base.open_questions or [],
        base.issues or [],result['changed'],base.id)
    for issue in issues:
        if issue.get('code') in ('CONTRACT_DESIGN_GATE_MISSING','CONTRACT_RESPONSE_MISSING','CONTRACT_PERIOD_EXEMPTION','HYDROLOGY_INTERFACE_INVALID'):
            issue_state.transition(issue,'verified',note='已按原文生成合同控制项或重写错误接口，重新通过同一确定性检查。')
        if issue.get('block_id') in restored and issue.get('code') in (
                'FABRICATED_NUMBER','NUMERIC_BLOCK_UNSOURCED','UNSUPPORTED_BY_CITED_SOURCE',
                'GENERATION_FAILED_BLOCK_REMOVED','EVIDENCE_REGEN_REQUIRED'):
            issue_state.transition(issue,'verified',note='已依据本章有效拟定进度表恢复D相对日标识，并重新通过数值检查；未放行工程参数。')
    issues+=extra
    review_skill=skills.generation_for_chapter(skill,chapter.title,section_key=chapter.section_key)
    if review_skill.get('quality_review'):
        from app.models import RequirementRevision
        requirements=db.query(RequirementRevision).filter(RequirementRevision.project_id==project.id,
            RequirementRevision.id.in_([UUID(x) for x in snapshot.get('requirement_revision_ids',[])])).all()
        try:
            review,cost=proposal_quality.audit(client,chapter,content['blocks'],facts,requirements,evidence,skill=review_skill)
            snapshot.setdefault('proposal_quality_review_history',[]).append(snapshot.get('proposal_quality_review'))
            snapshot['proposal_quality_review']={'attempted':True,'automatic_approval':False,**review,'usage':cost}
            issues=[i for i in issues if i.get('code') not in ('PROPOSAL_QUALITY_REVIEW_REQUIRED','PROPOSAL_QUALITY_REVIEW_FAILED')]
            issues+=proposal_quality.issues_from_findings(review)
            for key in ('input_tokens','output_tokens','retries'):usage[key]=int(usage.get(key)or 0)+int(cost.get(key)or 0)
        except Exception as exc:
            issues.append(issue_state.make_issue('PROPOSAL_QUALITY_REVIEW_FAILED','blocker',
                '修订后的专业审读尚未完成，请重新审读。',detail={'error_code':type(exc).__name__}))
    snapshot['acceptance_controls']={**result,'parent_revision_id':str(base.id),'usage':usage,'stale_sidecars':stale,
        'implementation_sha256':hashlib.sha256(__import__('pathlib').Path(__file__).read_bytes()).hexdigest()}
    snapshot['contract_response']={'obligations':obligations,'issues':[]}
    snapshot.setdefault('generation_model',base.model)
    effective_model=usage.get('model') or (client.model if usage.get('input_tokens') or usage.get('output_tokens') else 'source-bound-controls')
    snapshot['model']=effective_model
    head=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if head.id!=base.id:raise ValueError('Chapter changed during correction')
    if skills.load_skill()['content_hash']!=skill['content_hash']:raise ValueError('Skill changed during correction')
    row=ChapterRevision(tenant_id=base.tenant_id,chapter_id=base.chapter_id,revision=base.revision+1,
        base_revision=base.revision,content_json=content,input_snapshot=snapshot,
        model=effective_model,prompt_version='source-bound-acceptance-v1',
        status='draft',source_state='needs_check',issues=issues,open_questions=questions,
        input_tokens=usage.get('input_tokens',0),output_tokens=usage.get('output_tokens',0),
        sub_outline=deepcopy(base.sub_outline),created_by=user.id)
    db.add(row);db.flush()
    audit.record(db,user,'chapter.acceptance_controls','chapter_revision',row.id,
        {'parent_revision_id':str(base.id),'changed':result['changed'],'compiled_controls':result['compiled_controls'],
         'automatic_approval':False,'usage':usage})
    return row,True

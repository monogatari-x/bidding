"""按已记录的专业审读问题定向修复；保留基线与全部未选块。"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from uuid import UUID
from app.models import ChapterRevision,Chapter,Project,FactRevision
from app.llm import AnthropicCompatClient
from app.services import chapter_generation as cg,chapter_repair,consistency_rules,scope_lock,skills,issue_state,chapter_research
from app.services import audit
from app.services import review_sidecars
from app.services.access import require_project_access
from app.services.section_generation import validate_business_tables_and_bases


def review_evidence(db,project_id,base_ids,additional_standard_ids,as_of):
    """保留基线来源；新增有限核验标准须显式给出并保留审计，不静默换证。"""
    from app.services.design_basis import usable_metadata
    wanted=list(dict.fromkeys(str(x) for x in list(base_ids)+list(additional_standard_ids or [])))
    evidence,ignored=cg._resolve_evidence(db,project_id,wanted,as_of=as_of,max_blocks=None)
    if ignored:raise ValueError('Review evidence unavailable')
    added=set(wanted)-set(str(x)for x in base_ids)
    for source in evidence:
        if str(source.id) in added and (
            not usable_metadata(source.text,as_of)
            or hashlib.sha256(source.text.encode('utf-8')).hexdigest()!=source.content_sha256
        ):raise ValueError('Additional verified standard is invalid or changed')
    return evidence,sorted(added)


def repair(db,user,base_id,skill_root,findings,forbidden_by_block=None,*,additional_standard_ids=None,checkpoint_dir=None,expected_latest_revision_id=None,editable_table_cells=None):
    base=db.get(ChapterRevision,UUID(str(base_id)))
    if base is None:raise ValueError('Base revision unavailable')
    chapter=db.get(Chapter,base.chapter_id);project=db.get(Project,chapter.project_id)
    require_project_access(db,user,project.id,min_role='writer')
    if base.tenant_id!=user.tenant_id or chapter.archived or base.needs_recheck:
        raise ValueError('Base revision is not usable')
    latest=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if expected_latest_revision_id is not None:
        if str(latest.id)!=str(expected_latest_revision_id):
            raise ValueError('Chapter changed after the reviewed baseline')
    elif latest.id!=base.id:
        raise ValueError('Chapter changed after the reviewed baseline')
    skill=skills.load_skill(root=Path(skill_root));snapshot=deepcopy(base.input_snapshot or {})
    skill=skills.generation_for_chapter(skill,chapter.title,section_key=chapter.section_key)
    as_of=snapshot.get('as_of')
    facts=db.query(FactRevision).filter(FactRevision.id.in_([UUID(x)for x in snapshot['fact_revision_ids']]),FactRevision.project_id==project.id).all()
    facts,excluded=cg._filter_sourced_records(db,project.id,facts,as_of)
    if excluded or len(facts)!=len(snapshot['fact_revision_ids']):raise ValueError('Base facts unavailable')
    evidence,added_sources=review_evidence(db,project.id,snapshot['source_block_ids'],additional_standard_ids,as_of)
    numeric=consistency_rules.check_numeric_consistency(facts)
    consistency={}
    for item in numeric:
        values=[item.get('sum'),item.get('diff'),item['total'].get('value'),
                f"{float(item.get('relative_diff') or 0)*100:.2f}",f"{float(item.get('relative_diff') or 0)*100:.1f}"]+[c.get('value')for c in item['components']]
        nums={cg._normalize_number(n)for v in values if v for n in cg._numbers_in(str(v))}
        for row in [item['total']]+item['components']:consistency.setdefault(row['fact_id'],set()).update(nums)
    content=deepcopy(base.content_json);blocks=content['blocks'];claims=content.get('claims',[])
    original={b['id']:deepcopy(b)for b in blocks};targets=set(findings)
    if not targets or not targets<=original.keys():raise ValueError('Unknown review targets')
    methods=json.loads(json.dumps(__import__('yaml').safe_load((skill['root']/'river_methods.yaml').read_text('utf-8'))))
    allowed=cg._allowed_number_corpus([],facts,evidence,project,chapter)
    for values in consistency.values():allowed|=values
    client=AnthropicCompatClient()
    if client.model!='deepseek-v4.1-flash':raise ValueError('Business repair must use configured DeepSeek')
    service_hashes={n:hashlib.sha256((Path(__file__).parent/n).read_bytes()).hexdigest()for n in ('professional_repair.py','chapter_repair.py','scope_lock.py','consistency_rules.py')}
    review={'base_revision_id':str(base.id),'findings':findings,'forbidden_by_block':forbidden_by_block or {},'skill_version':skill['version'],
            'skill_hash':skill['content_hash'],'rules':skill['system'],'method_cards':methods}
    guidance=skills.select_chapter_guidance(chapter.title,skill=skill,section_key=chapter.section_key)
    review['chapter_guidance']=guidance['content'] if guidance else ''
    review['generation_brief']=skill.get('generation_brief','')
    review['editable_table_cells']=editable_table_cells or {}
    result,usage=chapter_repair.repair_overview(client,blocks,claims,facts,evidence,allowed,consistency,
        chapter_research.ResearchOutcome(),cg._document_titles(db,evidence),issue_targets=targets,review_context=review,checkpoint_dir=checkpoint_dir)
    if not result.get('applied') or result.get('remaining_block_ids') or result.get('errors'):raise ValueError('Professional repair incomplete: '+json.dumps(result,ensure_ascii=False))
    if skills.load_skill(root=Path(skill_root))['content_hash']!=skill['content_hash']:raise ValueError('Review Skill changed during repair')
    if any(hashlib.sha256((Path(__file__).parent/n).read_bytes()).hexdigest()!=sha for n,sha in service_hashes.items()):raise ValueError('Review implementation changed during repair')
    changed=[b['id']for b in blocks if b!=original[b['id']]]
    if not set(changed)<=targets:raise ValueError('Untargeted block changed')
    fresh=consistency_rules.detect_unmarked_conflicts([(b['id'],cg._block_search_text(b))for b in blocks],numeric)
    fresh+=scope_lock.detect_scope_inflation(blocks,scope_lock.scope_facts(facts),project_stage=project.service_stage)
    fresh+=cg._segment_reference_issues(blocks,facts)
    probe=cg._sanitize_numbers(deepcopy(blocks),claims,facts,evidence,allowed,[],[],consistency_numbers_by_fact=consistency)
    if fresh or probe:raise ValueError('Final deterministic checks failed: '+json.dumps({'issues':fresh,'numbers':probe},ensure_ascii=False))
    for section in (base.sub_outline or {}).get('sections',[]):validate_business_tables_and_bases(content,section)
    content,questions,issues,sidecar_changes=review_sidecars.invalidate(
        content,base.open_questions or [],base.issues or [],changed,base.id)
    # P1/D39：invalidate 返回的是 content 的 deepcopy，原 claims 列表已不再属于待写入内容；
    # 必须重新取生效列表，否则重编号只落在旧对象上，存储内容仍重复（D38 rev36 实测）。
    claims=content.get('claims') or []
    # P2：定向修复合并后的 claim id 唯一性（重复会导致按 id 建字典时覆盖）。
    cg._ensure_unique_claim_ids(claims,issues)
    changed_set=set(changed)
    for bid,reason in findings.items():
        # R4：message 是面向模型的修复指令长文本，导出时不得直接渲染；
        # summary 是审阅附录可显示的业务问题摘要（不泄露指令内容）。
        # D39/P2：只有该目标块内容确实变化时才标 applied；模型返回相同文本的目标块
        # 不得显示“已执行修改”，保持 found 并注明本轮无变化。
        if bid in changed_set:
            issue={'code':'PROFESSIONAL_REVIEW','severity':'blocker','block_id':bid,'status':'found',
                   'message':reason,
                   'summary':f'专业审读提出的正文问题（块 {bid}），已执行定向修改，独立专业复核尚未完成'}
            issue_state.transition(issue,'applied',note='Configured DeepSeek applied targeted correction; independent professional verification is still required')
        else:
            issue={'code':'PROFESSIONAL_REVIEW','severity':'blocker','block_id':bid,'status':'found',
                   'message':reason,
                   'summary':f'专业审读提出的正文问题（块 {bid}），本轮定向修复未改变该块内容，问题仍待处理，独立专业复核尚未完成',
                   'detail':{'no_change_this_round':True,
                             'status_note':'Targeted repair returned unchanged block content; issue remains open'}}
        issues.append(issue)
    snapshot.setdefault('generation_skill_versions',deepcopy(snapshot.get('skill_versions',{})))
    snapshot.setdefault('generation_skill_content_hash',snapshot.get('skill_content_hash'))
    if snapshot.get('professional_review'):
        snapshot.setdefault('professional_review_history',[]).append(deepcopy(snapshot['professional_review']))
    snapshot['skill_versions']={skill['name']:skill['version']}
    snapshot['skill_content_hash']=skill['content_hash']
    snapshot['source_block_ids']=list(dict.fromkeys(snapshot['source_block_ids']+added_sources))
    snapshot['professional_review']={'base_revision_id':str(base.id),'expected_latest_revision_id':str(latest.id),'skill_version':skill['version'],'skill_hash':skill['content_hash'],
        'findings':findings,'targets':sorted(targets),'changed':changed,'repair':result,'usage':usage,'full_regeneration':False,
        'review_sidecars_invalidated':sidecar_changes,'editable_table_cells':editable_table_cells or {},
        'additional_verified_standard_ids':added_sources,
        'service_sha256':service_hashes}
    head=db.query(ChapterRevision).filter(ChapterRevision.chapter_id==chapter.id).order_by(ChapterRevision.revision.desc()).first()
    if head.id!=latest.id:raise ValueError('Chapter changed during professional repair')
    number=head.revision+1
    rev=ChapterRevision(tenant_id=base.tenant_id,chapter_id=chapter.id,revision=number,base_revision=base.revision,
        content_json=content,input_snapshot=snapshot,model=client.model,prompt_version='professional-review-v1',status='draft',
        source_state=base.source_state,issues=issues,open_questions=questions,sub_outline=deepcopy(base.sub_outline),
        created_by=user.id,input_tokens=usage.get('input_tokens',0),output_tokens=usage.get('output_tokens',0))
    db.add(rev);db.flush()
    audit.record(db,user,'chapter.professional_repair','chapter',chapter.id,
        {'base_revision_id':str(base.id),'expected_latest_revision_id':str(latest.id),'new_revision_id':str(rev.id),'targets':sorted(targets),'skill_version':skill['version'],'skill_hash':skill['content_hash'],'full_regeneration':False})
    return rev

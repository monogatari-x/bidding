"""Record GPT's explicit professional decisions on pinned, unchanged DeepSeek bodies.

This records engineering-method review, not user approval, staff availability,
employer clarification, or whole-project bid readiness. Previous revisions stay intact.
"""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision, Chapter, User
from app.services import audit, chapter_generation as cg, issue_state, skills
from app.services.access import require_project_access

LINT_DECISIONS={
    'chapter-7':{('STYLE_LIST_DUMP','b11'):'此段逐项说明校核、审核、审定和批准的动作与责任，含完整谓语，保留必要的多级校审描述。',
        ('STYLE_DEFENSIVE','b23'):'该句明确资料定密与降密权限，属于实际保密控制要求，保留；与不明事实以资料为准的免责套话不同。'},
    'chapter-10':{('STYLE_LIST_DUMP','b7'):'资料来源、领用确认和追溯有明确动作与岗位，不是无动词清单。',
        ('STYLE_LIST_DUMP','b9'):'交接单、确认单的记录字段及签署动作属于必要流程，保留。'},
}


def body_hash(blocks):
    return hashlib.sha256(json.dumps(blocks,ensure_ascii=False,sort_keys=True).encode()).hexdigest()


def main():
    p=argparse.ArgumentParser();p.add_argument('run',type=Path)
    p.add_argument('--selection',type=Path);p.add_argument('--output-name',default='independent-review')
    args=p.parse_args()
    assert args.output_name.startswith('independent-review') and '/' not in args.output_name and '\\' not in args.output_name
    selected=json.loads(args.selection.read_text('utf-8')) if args.selection else {}
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    root=Path('var/quality/s2-implementation-2026-10-29');candidate=skills.load_skill(root=root/'candidate-1.5.52')
    assert candidate['content_hash']=='b7ffb067eefe9836789a374ba902009e7b6bf3bf349cc41155b5bc6ead6cb013'
    checks=json.loads((args.run/'fresh-validation.json').read_text('utf-8'))
    assert len(checks)==4 and all(c['deterministic_pass'] for c in checks)
    structure=json.loads((args.run/'alignment-audit.json').read_text('utf-8'))
    assert len(structure['chapters'])==4 and all(c['structure_matches'] for c in structure['chapters'])
    assert not structure['cross_chapter_pairs_ge_080']
    expected={c['chapter_id']:c['body_sha256'] for c in structure['chapters']}
    diff=json.loads((args.run/'target-diff.json').read_text('utf-8'))
    assert len(diff)==20 and all(d['changed'] for d in diff)
    assert json.loads((args.run/'protected-cell-violations.json').read_text('utf-8'))==[]
    targets=json.loads((root/'d51-review/final-reviewed-targets-1551.json').read_text('utf-8'))
    reviews=json.loads((args.run/'sidecar-review/reviews.json').read_text('utf-8'))
    assert len(reviews)==4 and all(r['body_unchanged'] and r['refreshed'] for r in reviews)
    out=args.run/args.output_name;out.mkdir(exist_ok=False)
    selection={};decisions=[]
    with SessionLocal() as db:
        user=db.query(User).filter_by(account='alice').one()
        for row in reviews:
            base=db.get(ChapterRevision,UUID(selected.get(row['chapter_id'],row['id'])));chapter=db.get(Chapter,base.chapter_id)
            require_project_access(db,user,chapter.project_id,min_role='writer')
            head=db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
            assert head.id==base.id and not base.needs_recheck
            assert body_hash(base.content_json['blocks'])==expected[str(chapter.id)]
            name='chapter-'+str(chapter.order_no)
            content=deepcopy(base.content_json);issues=deepcopy(base.issues or [])
            assert not any(r.get('review_basis_stale') for r in content.get('requirement_responses',[]))
            assert not any(q.get('review_basis_stale') for q in base.open_questions or [])
            changed=[]
            for issue in issues:
                code,bid=issue.get('code'),issue.get('block_id');reason=None
                stale=bool(issue.get('review_basis_stale'))
                if stale and bid in targets[name] and (
                    str(code).startswith('STYLE_') or code in ('SENTENCE_ANOMALY','CLAIM_VERBATIM_DOWNGRADED','CONFLICT_VALUE_UNMARKED','SCOPE_INFLATION','GENERATION_STYLE_REVIEW_REQUIRED')
                ):
                    # Only the reviewed text-level checks are rebased. Fact,
                    # qualification and actual resource questions remain open.
                    issue.setdefault('detail',{})['prior_review_basis']={
                        'revision_id':issue.get('review_basis_revision_id'),'stale':True,'status':issue.get('status')}
                    issue['review_basis_stale']=False
                    issue['review_basis_revision_id']=str(base.id)
                    reason='原提示针对已替换正文；当前对应块已完成独立专业审读与新鲜引用、数值、范围校验，按当前正文复核通过。旧修订保留原提示与处理轨迹，不关闭输入资料或人员投入等实际待核事项。'
                elif stale or issue.get('status')=='verified':continue
                elif code=='PROFESSIONAL_REVIEW':
                    assert bid in targets[name]
                    reason='已逐块核对当前正文、引用及定修差异，已确认问题在后续修订中解决；历史无变化或失败的尝试仍保留在旧修订。'
                elif code=='CLAIM_VERBATIM_DOWNGRADED':
                    assert any(c.get('block_id')==bid for c in content.get('claims',[]))
                    reason='当前引用已按概括或合格直引保存，并重新通过引用/数值校验；不将作者概括冒充逐字引文。'
                else:reason=LINT_DECISIONS.get(name,{}).get((code,bid))
                if reason:
                    issue.setdefault('detail',{})['prior_review_summary']=issue.get('summary')
                    issue['summary']='已独立复核：'+reason
                    issue_state.transition(issue,'verified',note=reason)
                    changed.append({'code':code,'block_id':bid,'reason':reason})
            assert not any(i.get('severity')=='blocker' and i.get('status')!='verified' and not i.get('review_basis_stale') for i in issues)
            requirement_changes=[]
            if chapter.order_no==11:
                for response in content.get('requirement_responses',[]):
                    if response['requirement_id'] in ('b9339da6-9ca9-47da-a88f-59597fe96466','f35f2f4b-23a4-4ebb-9673-cd0c9ca877aa'):
                        response['coverage']='partial'
                        response['note']='本工作范围条款兼含勘察测量、设计文件及概算等编制阶段任务；本章实际覆盖技术交底、施工配合及验收等后续服务部分，其他任务由相应章节响应。按本章完整正文判定为部分覆盖，不外推整项目完成。'
                        requirement_changes.append(response['requirement_id'])
            metadata={'reviewer':'GPT','base_revision_id':str(base.id),'body_sha256':expected[str(chapter.id)],
                'business_body_changed':False,'claims_changed':False,'open_questions_changed':False,
                'method_text_reviewed':True,'user_approval':False,'whole_project_approved':False,
                'reviewed_targets':list(targets[name]),'issue_decisions':changed,
                'requirement_coverage_reduced_to_partial':requirement_changes,
                'production_candidate':{'version':candidate['version'],'hash':candidate['content_hash'],
                    'four_chapter_guidance_identical_to_generated_version':'1.5.51'},
                'evidence':[str(args.run/'fresh-validation.json'),str(args.run/'alignment-audit.json'),str(args.run/'target-diff.json')]}
            snapshot=deepcopy(base.input_snapshot)
            snapshot.setdefault('independent_review_history',[]).append(metadata)
            assert content['blocks']==base.content_json['blocks'] and content.get('claims')==base.content_json.get('claims')
            rev=ChapterRevision(tenant_id=base.tenant_id,chapter_id=chapter.id,revision=base.revision+1,base_revision=base.revision,
                content_json=content,input_snapshot=snapshot,model=base.model,prompt_version='independent-review-record-v1',
                status=base.status,source_state=base.source_state,issues=issues,open_questions=deepcopy(base.open_questions),
                sub_outline=deepcopy(base.sub_outline),created_by=user.id,input_tokens=0,output_tokens=0)
            db.add(rev);db.flush()
            audit.record(db,user,'chapter.independent_professional_review','chapter',chapter.id,metadata)
            target=out/name;target.mkdir()
            (target/'result.json').write_text(json.dumps({'revision':cg.serialize_revision(rev)},ensure_ascii=False,indent=2,default=str),'utf-8')
            selection[str(chapter.id)]=str(rev.id);decisions.append({**metadata,'revision_id':str(rev.id),'revision':rev.revision})
        (out/'prepared-decisions.json').write_text(json.dumps(decisions,ensure_ascii=False,indent=2),'utf-8')
        db.commit()
    (out/'final-selection.json').write_text(json.dumps(selection,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps({'selection':selection,'metadata_only':True,'whole_project_approved':False},ensure_ascii=False,indent=2))


if __name__=='__main__':main()

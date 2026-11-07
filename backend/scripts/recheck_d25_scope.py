"""Recheck the drawing-handover false positive; never rewrite business body."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import hashlib,json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import ChapterRevision,Chapter,Project,FactRevision,User
from app.services import chapter_generation as cg,scope_lock,issue_state,audit
from app.services.access import require_project_access
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    with SessionLocal() as db:
        base=db.get(ChapterRevision,UUID('295e94eb-5058-4931-b4aa-b0df8e01e582'))
        latest=db.query(ChapterRevision).filter_by(chapter_id=base.chapter_id).order_by(ChapterRevision.revision.desc()).first()
        if latest.id!=base.id:raise RuntimeError('Baseline changed; preserve newer result')
        chapter=db.get(Chapter,base.chapter_id);project=db.get(Project,chapter.project_id)
        user=db.query(User).filter_by(account='alice').one();require_project_access(db,user,project.id,min_role='writer')
        facts=db.query(FactRevision).filter(FactRevision.id.in_([UUID(x)for x in base.input_snapshot['fact_revision_ids']])).all()
        facts,excluded=cg._filter_sourced_records(db,project.id,facts,base.input_snapshot['as_of'])
        _,ignored=cg._resolve_evidence(db,project.id,base.input_snapshot['source_block_ids'],as_of=base.input_snapshot['as_of'],max_blocks=None)
        if excluded or ignored:raise RuntimeError('Frozen evidence no longer available')
        fresh=scope_lock.detect_scope_inflation(base.content_json['blocks'],scope_lock.scope_facts(facts),project_stage=project.service_stage)
        if fresh:raise RuntimeError('Scope still fails: '+json.dumps(fresh,ensure_ascii=False))
        issues=deepcopy(base.issues);changed=[]
        for item in issues:
            if item.get('code')=='SCOPE_INFLATION' and item.get('block_id')=='s16b13':
                issue_state.transition(item,'verified',note='独立核对为既有设计文件的技术交底，不承诺新增施工图编制；修正语义后重新执行范围检查，不再命中。')
                changed.append(item['block_id'])
        assert changed==['s16b13']
        snapshot=deepcopy(base.input_snapshot)
        snapshot['deterministic_recheck']={'base_revision_id':str(base.id),'body_changed':False,'changed_issues':changed,
             'scope_checker_sha256':hashlib.sha256(Path('app/services/scope_lock.py').read_bytes()).hexdigest()}
        rev=ChapterRevision(tenant_id=base.tenant_id,chapter_id=base.chapter_id,revision=19,base_revision=18,
             content_json=deepcopy(base.content_json),input_snapshot=snapshot,model=base.model,prompt_version='deterministic-recheck-v1',
             status=base.status,source_state=base.source_state,issues=issues,open_questions=deepcopy(base.open_questions),
             sub_outline=deepcopy(base.sub_outline),created_by=user.id,input_tokens=0,output_tokens=0)
        db.add(rev);db.flush();audit.record(db,user,'chapter.deterministic_recheck','chapter',chapter.id,snapshot['deterministic_recheck']);db.commit()
        result={'revision':cg.serialize_revision(rev)}
    run=OUT/'d25-scope-recheck';run.mkdir(exist_ok=False)
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in rev.content_json['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':19,'revision_id':str(rev.id),'body_origin_revision':18,'business_accepted':False},indent=2),encoding='utf-8')
    print('D25_SCOPE_RECHECK_DONE',rev.id)


if __name__=='__main__':main()

"""Fresh deterministic validation of saved independent runs against their real inputs."""
from copy import deepcopy
from pathlib import Path
from uuid import UUID
import argparse
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, FactRevision, Project, RequirementRevision
from app.services import chapter_generation as cg, consistency_rules, scope_lock, skills, generation_style_review
from app.services.professional_repair import review_evidence
from app.services.org_diagram import validate_org_table
from app.services.method_assets import validate_frozen

def main():
    parser=argparse.ArgumentParser();parser.add_argument('run',type=Path);args=parser.parse_args()
    assert settings.database_url.split('?')[0].endswith('/bid_poc')
    metadata=json.loads((args.run/'metadata.json').read_text('utf-8'))
    root=Path('var/quality/s2-implementation-2026-10-29')/('candidate-'+metadata['version'])
    skill=skills.load_skill(root=root); assert skill['content_hash']==metadata['hash']
    records=[]
    with SessionLocal() as db:
        db.execute(text('SET TRANSACTION READ ONLY'))
        for directory in sorted(args.run.glob('chapter-*')):
            path=directory/'result.json'
            if not path.exists():continue
            result=json.loads(path.read_text('utf-8'));r=db.get(ChapterRevision,UUID(result['revision']['id']))
            ch=db.get(Chapter,r.chapter_id);p=db.get(Project,ch.project_id);snap=r.input_snapshot
            facts=db.query(FactRevision).filter(FactRevision.id.in_([UUID(i)for i in snap['fact_revision_ids']])).all()
            requirements=db.query(RequirementRevision).filter(RequirementRevision.id.in_([UUID(i)for i in snap['requirement_revision_ids']])).all()
            evidence,_=review_evidence(db,p.id,snap['source_block_ids'],[],snap['as_of'])
            blocks=r.content_json['blocks'];claims=r.content_json.get('claims',[]);issues=[]
            cg._normalize_claims(deepcopy(claims),blocks,{str(b.id)for b in evidence},{str(f.id)for f in facts},issues,
                source_texts={str(b.id):cg._normalize_ws(b.text or '')for b in evidence},
                fact_texts={str(f.id):cg._normalize_ws(f.quote or f.value or '')for f in facts},
                fact_source_map={str(f.id):[str(x)for x in f.source_ids or []]for f in facts})
            numeric=consistency_rules.check_numeric_consistency(facts);derived={}
            for item in numeric:
                values=[item.get('sum'),item.get('diff'),item['total'].get('value'),
                        f"{float(item.get('relative_diff')or 0)*100:.2f}",f"{float(item.get('relative_diff')or 0)*100:.1f}"]+[c.get('value')for c in item['components']]
                nums={cg._normalize_number(n)for v in values if v for n in cg._numbers_in(str(v))}
                for v in [item['total']]+item['components']:derived.setdefault(v['fact_id'],set()).update(nums)
            allowed=cg._allowed_number_corpus(requirements,facts,evidence,p,ch)
            for nums in derived.values():allowed|=nums
            unsupported=cg._sanitize_numbers(deepcopy(blocks),deepcopy(claims),facts,evidence,allowed,[],[],consistency_numbers_by_fact=derived)
            conflicts=consistency_rules.detect_unmarked_conflicts([(b['id'],cg._block_search_text(b))for b in blocks],numeric)
            scopes=scope_lock.detect_scope_inflation(blocks,scope_lock.scope_facts(facts),project_stage=p.service_stage)
            table_errors=[]
            for b in blocks:
                try:
                    if b['type']=='table':validate_org_table(b)
                    if b['type'] in ('diagram','equation'):validate_frozen(b)
                except ValueError as exc:table_errors.append({'id':b['id'],'error':str(exc)})
            checks={'claim_issues':issues,'unsupported_numbers':unsupported,'unmarked_conflicts':conflicts,
                'scope_issues':scopes,'style_hits':generation_style_review.hits(blocks,skill['generation_review_phrases']),
                'table_asset_errors':table_errors,'duplicate_claim_ids':len(claims)!=len({c['id']for c in claims})}
            checks['unresolved_generation_reviews']=[i for i in (r.issues or [])
                if i.get('code')=='GENERATION_STYLE_REVIEW_REQUIRED'
                and i.get('status')!='verified' and not i.get('review_basis_stale')]
            records.append({'chapter_id':str(ch.id),'title':ch.title,'revision_id':str(r.id),'revision':r.revision,
                'needs_recheck':r.needs_recheck,'checks':checks,'deterministic_pass':not any(checks.values()),
                'stale_responses':[s for s in r.content_json.get('requirement_responses',[])if s.get('review_basis_stale')]})
        db.rollback()
    (args.run/'fresh-validation.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),'utf-8')
    print(json.dumps(records,ensure_ascii=False,indent=2))

if __name__=='__main__':main()

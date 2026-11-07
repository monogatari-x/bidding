"""Compare saved generation stages. Read-only; metrics are not acceptance decisions."""
from pathlib import Path
import json
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import skills, generation_style_review as sr
from app.services.org_diagram import validate_org_table
from app.services.chapter_generation import _block_search_text

base=Path('var/quality/s2-implementation-2026-10-29'); out=base/'d51-review'
phrases=skills.load_skill(root=base/'candidate-1.5.45')['generation_review_phrases']
rows=[]
for batch in sorted(out.glob('independent-1*-*')):
    if not batch.is_dir():continue
    metadata=json.loads((batch/'metadata.json').read_text('utf-8'))
    for chapter in sorted(batch.glob('chapter-*')):
        if not (chapter/'result.json').exists():continue
        result=json.loads((chapter/'result.json').read_text('utf-8'))
        revision=result['revision']; blocks=revision['blocks']; claims=revision.get('claims') or []
        raw=json.loads((chapter/'diagnostics/model-output.json').read_text('utf-8'))['blocks']
        source={b['id']:b for b in raw}; changed=[b['id']for b in blocks if b!=source.get(b['id'])]
        graph_errors=[]
        for b in blocks:
            if b['type']=='table':
                try:validate_org_table(b)
                except ValueError as e:graph_errors.append({'block':b['id'],'error':str(e)})
        rows.append({'version':metadata['version'],'order':int(chapter.name.split('-')[1]),
            'revision':revision['revision'],'id':revision['id'],'base_revision':revision.get('base_revision'),
            'raw_style_hits':sr.hits(raw,phrases),'final_style_hits':sr.hits(blocks,phrases),
            'changed_blocks':changed,'claim_count':len(claims),'unique_claims':len({c['id']for c in claims}),
            'org_table_errors':graph_errors,'heading_count':sum(b['type']=='heading' for b in blocks),
            'text_chars':sum(len(_block_search_text(b))for b in blocks),
            'stale_responses':sum(bool(r.get('review_basis_stale')) for r in revision.get('requirement_responses',[])),
            'style_review':revision.get('input_snapshot',{}).get('generation_style_review'),
            'issues':[{k:i.get(k)for k in ('code','severity','status','block_id','review_basis_stale')}
                      for i in result.get('issues') or []],
            'usage':result.get('usage')})
(out/'generation-comparison.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),'utf-8')
print(json.dumps([{k:r[k] for k in ('version','order','revision','raw_style_hits','final_style_hits','org_table_errors','stale_responses')} for r in rows],ensure_ascii=False,indent=2))

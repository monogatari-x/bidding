"""Audit actual saved results; does not assign business approval from metrics."""
from collections import Counter
from pathlib import Path
from uuid import UUID
import argparse
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Document, DocumentVersion, SourceBlock
from app.services import chapter_generation as cg

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--chapter', choices=['scheme', 'overview'], required=True)
    args = parser.parse_args()
    pointer = json.loads((OUT/(args.chapter+'-latest.json')).read_text('utf-8'))
    run = Path(pointer['run'])
    result = json.loads((run/'result.json').read_text('utf-8'))
    rev = result['revision']
    blocks = rev['blocks']
    text = '\n'.join(cg._block_search_text(b) for b in blocks)
    issues = result.get('issues', [])
    snap = rev.get('input_snapshot', {})
    ids = snap.get('source_block_ids', [])
    with SessionLocal() as db:
        sources = (db.query(SourceBlock, Document).join(DocumentVersion, SourceBlock.document_version_id == DocumentVersion.id)
                   .join(Document, DocumentVersion.document_id == Document.id)
                   .filter(SourceBlock.id.in_([UUID(s) for s in ids])).all())
        source_states = Counter((d.lifecycle_status, d.classification) for _, d in sources)
    audit = {'revision': rev['revision'], 'revision_id': rev['id'], 'model': rev.get('model'),
             'skill_versions': snap.get('skill_versions'), 'as_of': snap.get('as_of'),
             'source_count': len(ids), 'source_states': {'/'.join(k): v for k, v in source_states.items()},
             'body_chars': len(''.join(text.split())), 'block_count': len(blocks),
             'headings': [(b.get('level'), b.get('text')) for b in blocks if b['type'] == 'heading'],
             'table_count': sum(b['type'] == 'table' for b in blocks),
             'broken_segment_count': text.count('第按招标文件载明段'),
             'regen_note_count': text.count(cg.REGEN_REQUIRED_TEXT),
             'issue_counts': dict(Counter(i['code'] for i in issues)),
             'unresolved_blockers': [i for i in issues if i.get('severity') == 'blocker' and i.get('status') != 'verified'],
             'all_research': snap.get('research'), 'repair': snap.get('numeric_repair'),
             'business_accepted': False,
             'note': 'Metrics do not replace reference-section and professional review.'}
    (run/'audit.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({k: v for k, v in audit.items() if k not in ('all_research', 'headings', 'unresolved_blockers')}, ensure_ascii=False))
    print('UNRESOLVED_BLOCKERS', len(audit['unresolved_blockers']))
    print('HEADINGS', json.dumps(audit['headings'], ensure_ascii=False))


if __name__ == '__main__':
    main()

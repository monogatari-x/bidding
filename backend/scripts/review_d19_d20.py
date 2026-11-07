"""Read-only live audit + isolated SQLite reproductions; no model/network calls."""
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db import Base, SessionLocal
from app.models import ChapterRevision, Document, DocumentVersion, ExpertPerson, PersonnelAssignment, Project, PublicSource, SourceBlock
from app.services import chapter_generation as cg, chapter_research as cr, research_tools as rt

OUT = Path('var/quality/review-2026-10-29')
OUT.mkdir(parents=True, exist_ok=True)
CID = UUID('91d4ff88-f6c4-453e-bb19-cb604c83932a')
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')


def block_text(block):
    if block.get('type') == 'table':
        return '\n'.join([block.get('caption', ''), *block.get('headers', []),
                          *[str(c) for row in block.get('rows', []) for c in row]])
    return '\n'.join([block.get('text', ''), *block.get('items', [])])


with SessionLocal() as db:
    revision = db.query(ChapterRevision).filter_by(chapter_id=CID, revision=11).one()
    blocks = revision.content_json.get('blocks', [])
    text = '\n'.join(block_text(b) for b in blocks)
    headers = [(b.get('level'), b.get('text')) for b in blocks if b.get('type') == 'heading']
    public = revision.content_json.get('public_sources', [])
    summary = {
        'revision_id': str(revision.id), 'model': revision.model,
        'status': revision.status, 'source_state': revision.source_state,
        'blocks': len(blocks), 'body_chars_no_whitespace': len(''.join(text.split())),
        'replacement_count': text.count('\u6309\u62db\u6807\u6587\u4ef6\u8f7d\u660e'),
        'body_number_presence': {s: s in text for s in ['2256.47', '40', '13.3', '1113.2', '1113']},
        'headings': headers,
        'issue_codes': dict(Counter(i.get('code') for i in revision.issues or [])),
        'issue_severities': dict(Counter(i.get('severity') for i in revision.issues or [])),
        'questions': len(revision.open_questions or []),
        'research': (revision.input_snapshot or {}).get('research'),
        'snapshot_keys': sorted((revision.input_snapshot or {}).keys()),
        'public_source_count': len(public),
        'public_source_cited_count': sum(bool(s.get('cited')) for s in public),
        'body_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(),
        'public_sources': public,
        'live_project_public_source_count': db.query(PublicSource).filter_by(project_id=PID).count(),
        'personnel_count_all_tenants': db.query(ExpertPerson).count(),
        'assignment_count_all_tenants': db.query(PersonnelAssignment).count(),
    }
    invalid_ids = sorted({s for i in revision.issues or [] if i.get('code') == 'INVALID_SOURCE_ID'
                          for s in (i.get('detail') or {}).get('invalid_ids', [])})
    summary['invalid_source_details'] = []
    for source_id in invalid_ids:
        row = (db.query(SourceBlock, Document).join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
               .join(Document, Document.id == DocumentVersion.document_id)
               .filter(SourceBlock.id == UUID(source_id)).first())
        summary['invalid_source_details'].append({'id': source_id, 'exists': row is not None,
            'project_matches': bool(row and row[1].project_id == PID),
            'title': row[1].title if row else None,
            'in_snapshot': source_id in (revision.input_snapshot or {}).get('source_block_ids', [])})
    (OUT / 'rev11-body.txt').write_text(text, encoding='utf-8')
    (OUT / 'rev11-summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
    print(json.dumps({k: v for k, v in summary.items() if k not in ('research', 'public_sources', 'headings', 'snapshot_keys')}, ensure_ascii=False))
    print('public_source_sample', json.dumps(public[:2], ensure_ascii=False, default=str)[:1800])

# The isolated engine does not connect to or mutate the application database.
memory = create_engine('sqlite:///:memory:')
Base.metadata.create_all(memory)
repros = {}
with Session(memory) as db:
    project = Project(id=uuid4(), tenant_id=uuid4(), owner_id=uuid4(), name='Review isolated project',
                      engineering_type='river', service_stage='design')
    db.add(project)
    db.flush()
    chapter = SimpleNamespace(id=uuid4(), title='overview', created_by=None)
    page = {'url': 'https://www.stats.gov.cn/review-isolated', 'domain': 'www.stats.gov.cn',
            'title': '2023 statistics', 'text': 'Old statistics evidence. ' * 10,
            'stat_year': '2023', 'published_date': '2024-01-01', 'org': 'Review office'}
    source = cr.upsert_public_source(db, tenant_id=project.tenant_id, project_id=project.id,
                                   chapter_id=chapter.id, page=page)
    source.status = 'confirmed'
    source.confirmed_by = uuid4()
    source.confirmed_at = datetime.now(timezone.utc)
    old_excerpt = source.excerpt
    old_hash = source.content_sha256
    changed = {**page, 'text': 'New evidence.', 'stat_year': '2025', 'published_date': '2026-01-01'}
    updated = cr.upsert_public_source(db, tenant_id=project.tenant_id, project_id=project.id,
                                    chapter_id=chapter.id, page=changed)
    repros['confirmed_content_changed'] = {
        'hash_changed': updated.content_sha256 != old_hash,
        'status_after': updated.status, 'stat_year_after': updated.stat_year,
        'published_date_after': updated.published_date,
        'excerpt_remains_old': updated.excerpt == old_excerpt,
    }
    # Isolate object storage as well: only DB records are needed for this check.
    with patch('app.services.public_research.storage.save', return_value=('isolated-review', 'a'*64, 240)):
        ids = cr._store_blocks(db, project, updated, changed)
    updated.status = 'rejected'
    db.flush()
    returned = cr.research_blocks(db, project.id)
    resolved, ignored = cg._resolve_evidence(db, project.id, ids)
    repros['rejected_still_in_evidence'] = {'stored_blocks': len(ids),
        'returned_by_research_blocks': len(returned), 'resolved_by_generator': len(resolved)}

    future = {**page, 'url': page['url'] + '/future', 'text': 'Future published evidence. ' * 30,
              'content_chars': 780, 'possible_dates': ['2030-02-01'], 'published_date': '2030-02-01'}

    class Client:
        def chat_with_tools(self, *args, **kwargs):
            kwargs['on_tool_call']('fetch_url', {'url': future['url']})
            return SimpleNamespace(rounds=1, stop_reason='end_turn', model='isolated-stub',
                                   input_tokens=0, output_tokens=0, text='')

    with patch.object(rt, 'execute_tool', return_value=rt.ToolRun('fetch_url', True, future, 1, 780, '')), \
         patch.object(cr, '_store_blocks', return_value=[]):
        outcome = cr.run_research(db, project, chapter, client=Client(), as_of='2026-01-14')
    repros['future_after_cutoff'] = {'ok': outcome.ok, 'source_count': len(outcome.sources),
        'published_dates': [s['published_date'] for s in outcome.sources]}
    other = SimpleNamespace(name='Other region reservoir', engineering_type='reservoir', service_stage='design')
    prompt = cr._research_prompt(other, chapter, '2026-01-14')
    repros['generic_prompt_contains_yuexi'] = '\u8d8a\u897f\u53bf' in prompt and 'scyx.gov.cn' in prompt

(OUT / 'isolated-reproductions.json').write_text(json.dumps(repros, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(repros, ensure_ascii=False))

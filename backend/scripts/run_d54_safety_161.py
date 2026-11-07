"""D54: independent safety-chapter run against candidate 1.6.1 using only configured DeepSeek.

One real generation attempt. Every LLM call is written to the run directory with start/end
timestamps, duration, input size, output size, model and any error, so a gateway timeout is
reported as exactly what happened without extra paid probes. Internal retry stays at one
transport retry (existing policy); this runner does not extend timeouts or change models.
"""
from pathlib import Path
from uuid import UUID
from datetime import datetime, timezone
import argparse
import hashlib
import json
import logging
import os
import sys
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.llm import AnthropicCompatClient
from app.models import Chapter, ChapterRevision, User
from app.services import chapter_generation as cg, skills

p = argparse.ArgumentParser()
p.add_argument('--skill-root', type=Path,
               default=Path('var/quality/s2-implementation-2026-10-29/candidate-1.6.1'))
p.add_argument('--label', required=True)
args = p.parse_args()
assert args.label.replace('-', '').isalnum()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
assert AnthropicCompatClient().model == 'deepseek-v4.1-flash'
assert os.environ.get('HTTP_PROXY') == 'http://192.168.1.10:8886' and not os.environ.get('ALL_PROXY')
settings.style_defensive_rewrite = False
skill = skills.load_skill(root=args.skill_root)
assert skill['version'] == '1.6.1' and skill['status'] == 'draft'
assert skill['content_hash'] == '5432237546bbd034888288396304a385c1db78818f5a0ad8bb641b292471c423'
out = Path('var/quality/s2-implementation-2026-10-29/d54-review') / (
    args.label + '-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
out.mkdir(exist_ok=False)
save = lambda path, d: path.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path('app/services').glob('*.py'))}
save(out / 'metadata.json', {
    'version': skill['version'], 'hash': skill['content_hash'], 'model': AnthropicCompatClient().model,
    'as_of': '2026-01-14', 'base_revision': None, 'program_hashes': hashes,
    'started_at': datetime.now(timezone.utc).isoformat(),
    'llm_timeout_seconds': os.environ.get('BIDPOC_LLM_TIMEOUT_SECONDS'),
    'proxy': os.environ.get('HTTP_PROXY'), 'all_proxy': os.environ.get('ALL_PROXY'),
    'sectional_generation_env': os.environ.get('BIDPOC_PROFESSIONAL_SECTIONAL_GENERATION'),
    'sub_outline_llm_env': os.environ.get('BIDPOC_SUB_OUTLINE_LLM'),
    'skill_chapters': len(skill['chapters']),
})
logging.basicConfig(level=logging.INFO)
original_chat = AnthropicCompatClient.chat
calls = []
def recorded_chat(client, system, messages, **kwargs):
    call_id = len(calls) + 1
    calls.append(call_id)
    started = datetime.now(timezone.utc)
    clock = time.monotonic()
    payload = {'call': call_id, 'system': system, 'messages': messages, 'options': kwargs,
               'started_at': started.isoformat()}
    save(out / f'call-{call_id:02d}-input.json', payload)
    try:
        result = original_chat(client, system, messages, **kwargs)
    except Exception as exc:
        save(out / f'call-{call_id:02d}-error.json', {
            'call': call_id, 'type': type(exc).__name__, 'code': getattr(exc, 'code', None),
            'status': getattr(exc, 'status', None), 'message': str(exc)[:500],
            'started_at': started.isoformat(), 'ended_at': datetime.now(timezone.utc).isoformat(),
            'duration_seconds': round(time.monotonic() - clock, 3),
            'input_chars': len(str(system)) + len(str(messages)),
            'input_files': [f'call-{call_id:02d}-input.json'],
        })
        raise
    save(out / f'call-{call_id:02d}-output.json', {
        'call': call_id, 'text': result.text, 'model': result.model,
        'input_tokens': result.input_tokens, 'output_tokens': result.output_tokens,
        'started_at': started.isoformat(), 'ended_at': datetime.now(timezone.utc).isoformat(),
        'duration_seconds': round(time.monotonic() - clock, 3),
        'output_chars': len(result.text or ''), 'max_tokens': kwargs.get('max_tokens'),
    })
    return result
AnthropicCompatClient.chat = recorded_chat
started_all = time.monotonic()
with SessionLocal() as db:
    chapter = db.get(Chapter, UUID('f48c73b9-b58e-4632-bdbe-b7001f4e4fc4'))
    assert not chapter.archived and chapter.order_no == 8
    user = db.query(User).filter_by(account='alice').one()
    head = db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
    save(out / 'baseline-head.json', {'id': str(head.id), 'revision': head.revision,
                                      'created_at': str(head.created_at)})
    print('START', out, flush=True)
    try:
        result = cg.generate_chapter(db, user, chapter, as_of='2026-01-14',
                                     evaluation_skill_root=args.skill_root,
                                     diagnostic_dir=out / 'diagnostics')
    except Exception as exc:
        save(out / 'failure.json', {
            'type': type(exc).__name__, 'code': getattr(exc, 'code', None),
            'message': str(exc)[:1000], 'calls': len(calls),
            'duration_seconds': round(time.monotonic() - started_all, 3),
            'ended_at': datetime.now(timezone.utc).isoformat(),
            'body_committed': False,
        })
        raise
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == digest for p, digest in hashes.items())
    assert skills.load_skill(root=args.skill_root)['content_hash'] == skill['content_hash']
    db.commit()
save(out / 'result.json', {**result, 'calls': len(calls),
                           'duration_seconds': round(time.monotonic() - started_all, 3)})
rev = result['revision']
(out / 'final.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}" for b in rev['blocks']), 'utf-8')
print('DONE', rev['id'], rev['revision'], 'calls', len(calls), flush=True)

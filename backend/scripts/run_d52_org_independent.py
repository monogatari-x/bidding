"""Independent organizational-chapter run using only configured DeepSeek."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import argparse
import hashlib
import json
import logging
import os
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.llm import AnthropicCompatClient
from app.models import Chapter, ChapterRevision, User
from app.services import chapter_generation as cg, skills

p = argparse.ArgumentParser()
p.add_argument('--skill-root', type=Path, default=Path('skills'))
p.add_argument('--label', required=True)
args = p.parse_args()
assert args.label.replace('-', '').isalnum()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
assert AnthropicCompatClient().model == 'deepseek-v4.1-flash'
assert os.environ.get('HTTP_PROXY') == 'http://192.168.1.10:8886' and not os.environ.get('ALL_PROXY')
settings.style_defensive_rewrite = False
skill = skills.load_skill(root=args.skill_root)
out = Path('var/quality/s2-implementation-2026-10-29/d52-review') / (args.label + '-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
out.mkdir(exist_ok=False)
save = lambda path, d: path.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
hashes = {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path('app/services').glob('*.py'))}
save(out / 'metadata.json', {'version': skill['version'], 'hash': skill['content_hash'], 'model': AnthropicCompatClient().model, 'as_of': '2026-01-14', 'base_revision': None, 'program_hashes': hashes})
logging.basicConfig(level=logging.INFO)
original_chat = AnthropicCompatClient.chat
calls = []
def recorded_chat(client, system, messages, **kwargs):
    call_id = len(calls) + 1
    calls.append(call_id)
    save(out / f'call-{call_id:02d}-input.json', {'system': system, 'messages': messages, 'options': kwargs})
    try:
        result = original_chat(client, system, messages, **kwargs)
    except Exception as exc:
        save(out / f'call-{call_id:02d}-error.json', {'type': type(exc).__name__, 'code': getattr(exc, 'code', None)})
        raise
    save(out / f'call-{call_id:02d}-output.json', {'text': result.text, 'model': result.model, 'input_tokens': result.input_tokens, 'output_tokens': result.output_tokens})
    return result
AnthropicCompatClient.chat = recorded_chat
with SessionLocal() as db:
    chapter = db.get(Chapter, UUID('49772738-962a-44a4-873b-f248c7f2178e'))
    assert not chapter.archived and chapter.order_no == 4
    user = db.query(User).filter_by(account='alice').one()
    head = db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
    save(out / 'baseline-head.json', {'id': str(head.id), 'revision': head.revision})
    print('START', out, flush=True)
    result = cg.generate_chapter(db, user, chapter, as_of='2026-01-14', evaluation_skill_root=args.skill_root, diagnostic_dir=out / 'diagnostics')
    assert all(hashlib.sha256(Path(p).read_bytes()).hexdigest() == digest for p, digest in hashes.items())
    assert skills.load_skill(root=args.skill_root)['content_hash'] == skill['content_hash']
    db.commit()
save(out / 'result.json', result)
rev = result['revision']
(out / 'final.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}" for b in rev['blocks']), 'utf-8')
print('DONE', rev['id'], rev['revision'], flush=True)

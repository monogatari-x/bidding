"""Read-only safety chapter source and database baseline before D53 generation."""
from pathlib import Path
from datetime import datetime, timezone
import hashlib
import json
import sys
import zipfile
from xml.etree import ElementTree as ET
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import text
from app.config import settings
from app.db import SessionLocal
from app.models import Chapter, ChapterRevision, SkillVersion, RequirementRevision
from app.services import skills, chapter_generation as cg

assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'd53-review'
out.mkdir(exist_ok=False)
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
source = json.loads((base / 'reference-docx.json').read_text('utf-8'))
assert hashlib.sha256(Path(source['path']).read_bytes()).hexdigest() == source['sha256']
items = [p for p in source['items'] if p['kind'] == 'paragraph' and 3044 <= int(p['anchor'][1:]) < 3328]
save(out / 'source-safety.json', {'source_sha256': source['sha256'], 'start': 'p3044', 'next_chapter': 'p3328', 'items': items})
(out / 'source-safety.txt').write_text('\n\n'.join(f"[{p['anchor']}] {p['text']}" for p in items), 'utf-8')
images = []
with zipfile.ZipFile(source['path']) as z:
    targets = {r.attrib['Id']: r.attrib['Target'] for r in ET.fromstring(z.read('word/_rels/document.xml.rels'))}
    for p in items:
        for rid in p.get('image_ids', []) + p.get('vml_image_ids', []):
            rel = targets.get(rid, '')
            if rel.startswith('media/'):
                dest = out / (p['anchor'] + '-' + Path(rel).name)
                dest.write_bytes(z.read('word/' + rel))
                images.append({'anchor': p['anchor'], 'file': str(dest)})
save(out / 'source-images.json', images)
skill = skills.load_skill()
assert skill['version'] == '1.5.56'
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    chapter = db.query(Chapter).filter_by(project_id='8e4b86dc-af19-460d-af71-a2fa41c3d371', order_no=8, archived=False).one()
    active = db.query(SkillVersion).filter_by(skill_name=skill['name'], status='active').all()
    assert len(active) == 1 and active[0].content_hash == skill['content_hash']
    head = db.query(ChapterRevision).filter_by(chapter_id=chapter.id).order_by(ChapterRevision.revision.desc()).first()
    save(out / 'baseline-revision.json', {'content': head.content_json, 'issues': head.issues, 'open_questions': head.open_questions, 'input_snapshot': head.input_snapshot})
    (out / 'baseline-body.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}" for b in head.content_json['blocks']), 'utf-8')
    requirements = [db.get(RequirementRevision, r) for r in chapter.requirement_revision_ids]
    save(out / 'requirements.json', [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in requirements])
    guidance = skills.select_chapter_guidance(chapter.title, skill=skill, section_key=chapter.section_key)
    record = {'captured_at': datetime.now(timezone.utc).isoformat(), 'root_version': skill['version'], 'content_hash': skill['content_hash'], 'chapter_id': str(chapter.id), 'title': chapter.title, 'order': chapter.order_no, 'section_key': chapter.section_key, 'baseline_revision_id': str(head.id), 'baseline_revision': head.revision, 'selected_guidance': guidance['key'] if guidance else None}
    db.rollback()
save(out / 'baseline.json', record)
print(json.dumps(record, ensure_ascii=False))

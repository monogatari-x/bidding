"""Read-only source/DB capture before D52 organizational chapter generation."""
from pathlib import Path
from uuid import UUID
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
from app.models import Chapter, ChapterRevision, ExportJob, SkillVersion
from app.services import skills, chapter_generation as cg

assert settings.database_url.split('?')[0].endswith('/bid_poc')
base = Path('var/quality/s2-implementation-2026-10-29')
out = base / 'd52-review'
out.mkdir(exist_ok=False)
read = lambda p: json.loads(p.read_text('utf-8'))
save = lambda p, d: p.write_text(json.dumps(d, ensure_ascii=False, indent=2, default=str), 'utf-8')
source = read(base / 'reference-docx.json')
paras = [p for p in source['items'] if p['kind'] == 'paragraph']
start = next(p for p in paras if p['text'].strip() == '勘察设计机构设置（框图）、岗位职责' and int(p['anchor'][1:]) > 200)
end = next(p for p in paras if int(p['anchor'][1:]) > int(start['anchor'][1:]) and p['text'].strip() == '勘察设计说明和勘察设计方案')
items = [p for p in paras if int(start['anchor'][1:]) <= int(p['anchor'][1:]) < int(end['anchor'][1:])]
source_path = Path(source['path'])
assert hashlib.sha256(source_path.read_bytes()).hexdigest() == source['sha256']
save(out / 'source-org.json', {'source_sha256': source['sha256'], 'start': start['anchor'], 'next_chapter': end['anchor'], 'items': items})
(out / 'source-org.txt').write_text('\n\n'.join(f"[{p['anchor']}] {p['text']}" for p in items), 'utf-8')
roster = next(p for p in source['items'] if p['anchor'] == 'tbl0005')
save(out / 'source-personnel-table.json', roster)
# Extract only directly referenced source images, retaining association to paragraph.
with zipfile.ZipFile(source_path) as z:
    rels = ET.fromstring(z.read('word/_rels/document.xml.rels'))
    targets = {r.attrib['Id']: r.attrib['Target'] for r in rels}
    images = []
    for p in items:
        for rid in p.get('image_ids', []) + p.get('vml_image_ids', []):
            target = targets.get(rid, '')
            if target.startswith('media/'):
                dest = out / (p['anchor'] + '-' + Path(target).name)
                dest.write_bytes(z.read('word/' + target))
                images.append({'anchor': p['anchor'], 'relationship': rid, 'file': str(dest), 'sha256': hashlib.sha256(dest.read_bytes()).hexdigest()})
    save(out / 'source-images.json', images)
skill = skills.load_skill()
record = {'captured_at': datetime.now(timezone.utc).isoformat(), 'root_version': skill['version'], 'content_hash': skill['content_hash'], 'source_start': start['anchor'], 'source_end_exclusive': end['anchor']}
with SessionLocal() as db:
    db.execute(text('SET TRANSACTION READ ONLY'))
    active = db.query(SkillVersion).filter_by(skill_name=skill['name'], status='active').all()
    assert len(active) == 1 and active[0].content_hash == skill['content_hash']
    ch = db.get(Chapter, UUID('49772738-962a-44a4-873b-f248c7f2178e'))
    assert ch.order_no == 4 and not ch.archived
    head = db.query(ChapterRevision).filter_by(chapter_id=ch.id).order_by(ChapterRevision.revision.desc()).first()
    record['chapter'] = {'id': str(ch.id), 'title': ch.title, 'order': ch.order_no, 'section_key': ch.section_key, 'requirement_ids': ch.requirement_revision_ids}
    record['baseline_revision'] = {'id': str(head.id), 'revision': head.revision, 'model': head.model}
    save(out / 'baseline-revision.json', {'content': head.content_json, 'input_snapshot': head.input_snapshot, 'issues': head.issues, 'open_questions': head.open_questions})
    (out / 'baseline-body.txt').write_text('\n\n'.join(f"[{b['id']}] {cg._block_search_text(b)}" for b in head.content_json['blocks']), 'utf-8')
    # Obtain exact accepted personnel revision from immutable D51 export rather than guess an ID.
    final_job = db.get(ExportJob, UUID('6de618b0-9546-4716-89ce-2212b38dcf5e'))
    row = next(r for r in final_job.coverage_manifest['generated_chapters'] if r['revision_id'].startswith('556558aa'))
    personnel = db.get(ChapterRevision, UUID(row['revision_id']))
    save(out / 'accepted-personnel.json', {'id': str(personnel.id), 'revision': personnel.revision, 'content': personnel.content_json})
    for job_id in ('110fc147-278f-4926-8081-fb87acfb7c62', '6de618b0-9546-4716-89ce-2212b38dcf5e'):
        job = db.get(ExportJob, UUID(job_id))
        assert hashlib.sha256(Path(job.file_path).read_bytes()).hexdigest() == job.sha256
    db.rollback()
save(out / 'baseline.json', record)
print(json.dumps(record, ensure_ascii=False))

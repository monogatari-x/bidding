"""Export the accepted D51 selections plus one explicitly selected new org draft."""
from pathlib import Path
from uuid import UUID
import argparse
import hashlib
import json
import shutil
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.config import settings
from app.main import create_app
from app.db import SessionLocal
from app.models import ExportJob, ChapterRevision
p = argparse.ArgumentParser(); p.add_argument('--revision-id', required=True); p.add_argument('--tag', required=True)
args = p.parse_args()
assert args.tag.startswith('export-') and args.tag.replace('-', '').isalnum()
assert settings.database_url.split('?')[0].endswith('/bid_poc')
out = Path('var/quality/s2-implementation-2026-10-29/d52-review') / args.tag
out.mkdir(exist_ok=False)
with SessionLocal() as db:
    original = db.get(ExportJob, UUID('6de618b0-9546-4716-89ce-2212b38dcf5e'))
    assert hashlib.sha256(Path(original.file_path).read_bytes()).hexdigest() == original.sha256
    selection = dict(original.coverage_manifest['revision_selection'])
    rev = db.get(ChapterRevision, UUID(args.revision_id))
    assert str(rev.chapter_id) == '49772738-962a-44a4-873b-f248c7f2178e' and not rev.needs_recheck
    selection[str(rev.chapter_id)] = str(rev.id)
(out / 'requested-selection.json').write_text(json.dumps(selection, indent=2), 'utf-8')
client = TestClient(create_app(), headers={'X-POC-User': 'alice'})
response = client.post('/api/v1/projects/8e4b86dc-af19-460d-af71-a2fa41c3d371/exports', json={'mode': 'review_draft', 'revision_selection': selection})
assert response.status_code == 201, response.text
job = response.json()
with SessionLocal() as db:
    row = db.get(ExportJob, UUID(job['id']))
    shutil.copyfile(row.file_path, out / 'product-export.docx')
assert hashlib.sha256((out / 'product-export.docx').read_bytes()).hexdigest() == job['sha256']
(out / 'export-job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), 'utf-8')
print(job['id'], job['sha256'], flush=True)

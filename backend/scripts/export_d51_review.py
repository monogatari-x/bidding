"""Export a new review copy, pinning GLM's six reviewed drafts from the demo manifest."""
from pathlib import Path
from uuid import UUID
import json
import shutil
import sys
import argparse
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fastapi.testclient import TestClient
from app.config import settings
from app.main import create_app
from app.db import SessionLocal
from app.models import ExportJob

assert settings.database_url.split('?')[0].endswith('/bid_poc')
parser=argparse.ArgumentParser()
parser.add_argument('--tag', default='export-fixed-baseline')
parser.add_argument('--selection', type=Path, help='Validated new revision overrides; original overview/personnel stay pinned.')
args=parser.parse_args()
assert args.tag.startswith('export-') and all(c.isalnum() or c == '-' for c in args.tag)
out=Path('var/quality/s2-implementation-2026-10-29/d51-review')/args.tag
out.mkdir(exist_ok=False)
with SessionLocal() as db:
    old=db.get(ExportJob, UUID('110fc147-278f-4926-8081-fb87acfb7c62'))
    selection=dict(old.coverage_manifest['revision_selection'])
if args.selection:
    overrides=json.loads(args.selection.read_text('utf-8'))
    assert set(overrides)=={'58e76dd8-58d1-4f72-ad1d-55005a76ca94',
        'fc8c961e-9f4a-44c1-b82e-6745efe34431','f4ace8c4-b2f6-46b3-baf8-8a6858e826cb',
        '537a131c-208e-49dd-a30e-34ca5b553b7e'}
    selection.update(overrides)
(out/'requested-selection.json').write_text(json.dumps(selection,ensure_ascii=False,indent=2),'utf-8')
client=TestClient(create_app(),headers={'X-POC-User':'alice'})
response=client.post('/api/v1/projects/8e4b86dc-af19-460d-af71-a2fa41c3d371/exports',
    json={'mode':'review_draft','revision_selection':selection})
assert response.status_code==201,response.text
job=response.json()
with SessionLocal() as db:
    row=db.get(ExportJob,UUID(job['id']))
    shutil.copyfile(row.file_path,out/'product-export.docx')
(out/'export-job.json').write_text(json.dumps(job,ensure_ascii=False,indent=2),'utf-8')
print(job['id'],job['sha256'])

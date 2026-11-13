"""Freeze only inspected production changes, including its own frontend baseline."""
from pathlib import Path
import ast
import hashlib
import json
import shutil
import tarfile
import subprocess

BASE = Path(__file__).resolve().parents[3]
OUT = BASE / 'workbench/data/generation-jobs-20261111'
BEFORE = OUT / 'before'
RELEASE = OUT / 'release'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
norm = lambda p: p.read_text('utf-8')
files = ['app/llm.py', 'app/services/chapter_generation.py', 'app/services/chapter_repair.py',
         'app/services/section_generation.py', 'app/services/generation_jobs.py', 'app/services/generation_runtime.py']
for rel in files:
    target = RELEASE / 'backend' / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(BASE / 'backend' / rel, target)

# Main and router include production-only auth/font code; patch that exact input.
rel = 'app/main.py'
content = norm(BEFORE / 'backend' / rel)
anchor = '        recover_interrupted(db)\n'
assert content.count(anchor) == 1
content = content.replace(anchor, anchor + '        from app.services.generation_jobs import recover_interrupted as recover_generation\n        recover_generation(db)\n')
(RELEASE / 'backend' / rel).write_text(content, 'utf-8')
rel = 'app/routers/chapters.py'
content = norm(BEFORE / 'backend' / rel)
content = content.replace('from pydantic import BaseModel\n', 'from pydantic import BaseModel, Field\n')
anchor = 'from app.services.access import get_project_or_404, require_project_access\n'
assert content.count(anchor) == 1
content = content.replace(anchor, anchor + 'from app.services import generation_jobs\n')
ours = norm(BASE / 'backend' / rel)
addition = ours[ours.index('class GenerationJobBody('):ours.index('@router.post("/projects/{project_id}/chapters",')]
anchor = '@router.post("/projects/{project_id}/chapters",'
assert content.count(anchor) == 1
content = content.replace(anchor, addition + anchor)
target = RELEASE / 'backend' / rel; target.parent.mkdir(parents=True, exist_ok=True); target.write_text(content, 'utf-8')
files += ['app/main.py', 'app/routers/chapters.py']
for rel in files:
    ast.parse((RELEASE / 'backend' / rel).read_bytes())
    # Confirm local testing and the surgical production merge produce the same code.
    assert ast.dump(ast.parse((RELEASE / 'backend' / rel).read_bytes())) == ast.dump(ast.parse((BASE / 'backend' / rel).read_bytes())), rel

frontend = RELEASE / 'frontend'
frontend.mkdir(parents=True, exist_ok=True)
# The host frontend/src is stale POC source; the actual served dist was built
# with the separately deployed workbench-auth commit. Preserve that published
# behavior, not the obsolete source tree beside the backend.
for rel in subprocess.check_output(['git', 'ls-tree', '-r', '--name-only', '75a9b349', 'frontend'], cwd=BASE).decode().splitlines():
    target = frontend / Path(rel).relative_to('frontend')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(subprocess.check_output(['git', 'show', '75a9b349:' + rel], cwd=BASE))
shutil.copy2(BASE / 'frontend/src/pages/P05Chapter.vue', frontend / 'src/pages/P05Chapter.vue')
baseline = {rel: sha(BEFORE / 'backend' / rel) if (BEFORE / 'backend' / rel).exists() else None for rel in files}
metadata = {'release_id': '20261111-generation-jobs-r1', 'app_files': {rel: sha(RELEASE / 'backend' / rel) for rel in files},
            'baseline_app': baseline,
            'frontend_source': {'path': 'src/pages/P05Chapter.vue', 'before': sha(BEFORE / 'frontend/src/pages/P05Chapter.vue'),
                                'after': sha(frontend / 'src/pages/P05Chapter.vue')},
            'skill_version': '1.6.2', 'skill_hash': 'b5f4a8c61be3c73981c6cb8cb2d62052d6b8c7ddbe3427020c326cb4d802405b',
            'frontend_published_baseline_commit': '75a9b349',
            'served_frontend_root': '/www/wwwroot/techbid-dist',
            'served_index_before': 'f283d167c3d22e30dc7d68930c5053cd1d7615b76698ca052f1cbc963f6d42ad',
            'local_tests': '798 passed', 'user_authorized': True}
(OUT / 'release.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), 'utf-8')
print(json.dumps({'prepared': str(RELEASE), 'app_files': len(files)}, ensure_ascii=False))

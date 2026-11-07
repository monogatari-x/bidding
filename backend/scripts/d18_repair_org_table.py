import sys, json
from pathlib import Path
from uuid import UUID
from types import SimpleNamespace
from copy import deepcopy
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project, ChapterRevision, User
from app.services import chapter_generation as cg, docx_export
from app.services.org_diagram import render_org_table
from app.llm import AnthropicCompatClient

for pid in ['8e4b86dc-af19-460d-af71-a2fa41c3d371', '9661102b-a1a5-46af-832c-80aeb1963d61']:
    if (Path("var/quality")/pid/"export-with-org.json").exists():
        continue
    with SessionLocal() as db:
        project = db.get(Project, UUID(pid))
        user = db.query(User).filter(User.account == 'alice').one()
        chapter = next(c for c in cg.active_chapters(db, project.id) if c.level == 1 and '机构设置' in c.title)
        revision = db.query(ChapterRevision).filter(ChapterRevision.chapter_id == chapter.id).order_by(ChapterRevision.revision.desc()).first()
        content = deepcopy(revision.content_json)
        old = next((b for b in content['blocks'] if b.get('type') == 'table' and '上级岗位' in b.get('headers', [])), None)
        payload = old or {"blocks": [b for b in content["blocks"] if b.get("type") in ("paragraph", "table")][:10]}
        def validate(data):
            candidate = data.get("table")
            if not candidate and isinstance(data.get("blocks"), list):
                candidate = next((b for b in data["blocks"] if isinstance(b, dict) and "上级岗位" in b.get("headers", [])), None)
            if isinstance(candidate, dict):
                data.clear()
                data.update(candidate)
            if render_org_table(data) is None:
                raise ValueError('必须返回含岗位、上级岗位、职责的组织表')
        print('START', project.name, flush=True)
        table, usage = cg._call_json(AnthropicCompatClient(),
            '只返回合法JSON表格对象，精确结构为{"type":"table","headers":["岗位","上级岗位","职责"],"rows":[["根岗位","无","职责"],["子岗位","根岗位","职责"]],"caption":"拟定组织关系表"}。不要Markdown或mermaid，不要返回图形代码。整理拟定岗位组织关系，不编造姓名、证书或已落实资源。每个上级岗位必须在岗位列逐字存在，根节点上级为无，禁止循环、重复与泛称上级。最多16个岗位，名称最多12字。保留专业职责，必要时重新安排拟定协作关系。',
            json.dumps(payload, ensure_ascii=False), validate, max_tokens=4000, purpose='org-table-repair')
        table['id'] = old['id'] if old else 'org-relationship-table'
        if old:
            content['blocks'][content['blocks'].index(old)] = table
        else:
            content['blocks'].append(table)
        new = cg.edit_revision(db, user, revision, SimpleNamespace(content_json=content, base_revision=revision.revision))
        new.model = usage['model']
        new.input_tokens = usage['input_tokens']
        new.output_tokens = usage['output_tokens']
        new.source_state = 'needs_check'
        new.input_snapshot = {**new.input_snapshot, 'model': usage['model'], 'repair': 'DeepSeek拟定组织关系表修正，沿用正文需复核'}
        db.commit()
        exported = docx_export.create_export(db, user, project, 'review_draft')
        output = Path('var/quality') / pid
        (output/'export-with-org.json').write_text(json.dumps(exported, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
        print('DONE', project.name, flush=True)

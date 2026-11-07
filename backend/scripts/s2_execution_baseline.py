"""Read-only S2 execution baseline. Never changes sources or confirmation states."""
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from uuid import UUID
import hashlib
import json
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sqlalchemy import inspect
from sqlalchemy.engine import make_url
from app.config import settings
from app.db import SessionLocal
from app.models import (Project, Document, DocumentVersion, ParseRun, SourceBlock,
                        FactRevision, RequirementRevision, Chapter, ChapterRevision, SkillVersion)
from app.services.skills import load_skill

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'backend/var/quality/s2-implementation-2026-10-29'
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')


def rowdict(row):
    return {c.key: getattr(row, c.key) for c in inspect(row).mapper.column_attrs}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / 'baseline.json'
    if target.exists():
        raise RuntimeError('Baseline already exists; use a new run directory instead of overwriting')
    files = {}
    for folder in ['backend/app', 'backend/skills', 'backend/tests', 'backend/scripts', 'frontend/src']:
        for path in sorted((ROOT / folder).rglob('*')):
            if path.is_file() and path.suffix in {'.py', '.yaml', '.json', '.md', '.vue', '.js', '.ts'} and '__pycache__' not in path.parts:
                files[path.relative_to(ROOT).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    originals = []
    for path in sorted((ROOT / 'docs/data/中标项目参考').rglob('*')):
        if path.is_file() and path.suffix.lower() in {'.docx', '.pdf'}:
            originals.append({'path': path.relative_to(ROOT).as_posix(), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(), 'size': path.stat().st_size})
    skill = load_skill()
    with SessionLocal() as db:
        project = db.get(Project, PID)
        if not project:
            raise RuntimeError('S2 project not found in selected database')
        docs = db.query(Document).filter_by(project_id=PID).all()
        docids = [d.id for d in docs]
        versions = db.query(DocumentVersion).filter(DocumentVersion.document_id.in_(docids)).all()
        vids = [v.id for v in versions]
        blocks = db.query(SourceBlock).filter(SourceBlock.document_version_id.in_(vids)).all()
        chapters = db.query(Chapter).filter_by(project_id=PID).all()
        cids = [c.id for c in chapters]
        revisions = db.query(ChapterRevision).filter(ChapterRevision.chapter_id.in_(cids)).all()
        facts = db.query(FactRevision).filter_by(project_id=PID).all()
        requirements = db.query(RequirementRevision).filter_by(project_id=PID).all()
        baseline = {'captured_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
                    'database': make_url(settings.database_url).render_as_string(hide_password=True),
                    'model': settings.llm_model, 'skill': {'version': skill['version'], 'status': skill['status']},
                    'files_sha256': files, 'originals': originals,
                    'project': rowdict(project), 'documents': [rowdict(d) for d in docs],
                    'versions': [rowdict(v) for v in versions],
                    'parse_runs': [rowdict(r) for r in db.query(ParseRun).filter(ParseRun.document_version_id.in_(vids))],
                    'blocks': [rowdict(b) for b in blocks],
                    'facts': [rowdict(f) for f in facts], 'requirements': [rowdict(r) for r in requirements],
                    'chapters': [rowdict(c) for c in chapters],
                    'revisions': [rowdict(r) for r in revisions],
                    'skill_versions': [rowdict(v) for v in db.query(SkillVersion)]}
        target.write_text(json.dumps(baseline, ensure_ascii=False, indent=2, default=str), encoding='utf-8')
        print(json.dumps({'baseline': str(target), 'sha256': hashlib.sha256(target.read_bytes()).hexdigest(),
                          'model': settings.llm_model, 'skill': baseline['skill'], 'files': len(files),
                          'documents': len(docs), 'blocks': len(blocks), 'facts': len(facts),
                          'requirements': len(requirements), 'chapters': len(chapters),
                          'document_states': [{'id': str(d.id), 'title': d.title, 'role': d.role,
                                              'classification': d.classification, 'lifecycle': d.lifecycle_status} for d in docs]}, ensure_ascii=False))


if __name__ == '__main__':
    main()

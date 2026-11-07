"""使用项目配置模型生成整包其余章节；保留核心章新稿及全部历史版本。"""
import sys
import json
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project, Chapter, User
from app.services import chapter_generation as cg, docx_export


def main():
    project_id = UUID(sys.argv[1])
    output = Path('var/quality') / str(project_id)
    output.mkdir(parents=True, exist_ok=True)
    results = []
    with SessionLocal() as db:
        project = db.get(Project, project_id)
        user = db.query(User).filter(User.account == 'alice').one()
        roots = cg.active_chapters(db, project.id)
        roots = [c for c in roots if c.level == 1 and not c.parent_id]
        for index, chapter in enumerate(roots, 1):
            if chapter.title in ('勘察设计说明和勘察设计方案', '勘察设计方案'):
                continue
            print(json.dumps({'state': 'running', 'chapter': chapter.title, 'index': index, 'total': len(roots)}, ensure_ascii=False), flush=True)
            try:
                result = cg.generate_chapter(db, user, chapter,
                    instruction='依据本项目招标范围形成可审阅的实际方案。组织和人员章节提供职责与配置表，进度章节提供任务依赖、责任岗位和成果表。缺少资源证明列入待确认问题，不编造姓名、证书、数量或具体日期。避免复述其他章的技术方法和事实冲突。')
                (output / f'{chapter.id}.json').write_text(json.dumps(result, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
                results.append({'chapter': chapter.title, 'revision': result['revision']['revision'], 'state': 'completed'})
            except Exception as exc:
                db.rollback()
                results.append({'chapter': chapter.title, 'state': 'failed', 'error_type': type(exc).__name__})
            print(json.dumps(results[-1], ensure_ascii=False), flush=True)
        exported = docx_export.create_export(db, user, project, 'review_draft')
        report = {'project': project.name, 'chapters': results, 'export': exported}
        (output / 'package.json').write_text(json.dumps(report, ensure_ascii=False, default=str, indent=2), encoding='utf-8')
        print('DONE', project.name, flush=True)


if __name__ == '__main__':
    main()

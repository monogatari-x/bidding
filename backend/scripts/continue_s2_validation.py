"""S2接续验证：准备人员资料与Skill快照，再由配置的DeepSeek生成，保留所有版本。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
from datetime import datetime
from zoneinfo import ZoneInfo
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal, init_db
from app.models import Chapter, Project, User
from app.services import personnel, skills

OUT = Path('var/quality/s2-2026-10-29')
OUT.mkdir(parents=True, exist_ok=True)
PID = UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
CID = UUID('91d4ff88-f6c4-453e-bb19-cb604c83932a')


def save(name, value):
    (OUT/name).write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--prepare', action='store_true')
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--as-of', default=None)
    args = parser.parse_args()
    if not (args.prepare or args.generate):
        parser.error('choose --prepare or --generate')
    init_db()
    with SessionLocal() as db:
        if args.prepare:
            payload = json.loads(Path('var/personnel/reference-personnel.json').read_text(encoding='utf-8'))
            for item in payload['sources']:
                path = Path(item['file_path'])
                if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                    raise RuntimeError('来源文件hash变化，停止人员导入：' + path.name)
            admin = db.query(User).filter_by(account='poc-admin').one()
            first = personnel.import_reference_people(db, admin, payload)
            second = personnel.import_reference_people(db, admin, payload)
            skill = skills.load_skill()
            skills.snapshot_current(skill)
            skills.ensure_initial_version(db, skill, admin)
            db.commit()
            # 截止时点来自招标PDF第11页原文，不根据文件夹名称推断。
            from pypdf import PdfReader
            from app.services import audit
            pdf = next(Path('../docs/data/中标项目参考').glob('*越西河*/*.pdf'))
            deadline_text = ''.join(PdfReader(pdf).pages[10].extract_text().split())
            if '2026年01月14日09时30分' not in deadline_text or '投标截止时间' not in deadline_text:
                raise RuntimeError('未核对到原文投标截止时间，停止设置时点')
            project = db.get(Project, PID)
            verified_deadline = datetime(2026, 1, 14, 9, 30, tzinfo=ZoneInfo('Asia/Shanghai'))
            if project.deadline_at is None:
                project.deadline_at = verified_deadline
                project.row_version += 1
                audit.record(db, admin, 'project.deadline.verify', 'project', project.id,
                    {'source': pdf.name, 'pdf_page': 11, 'deadline': verified_deadline.isoformat(),
                     'sha256': hashlib.sha256(pdf.read_bytes()).hexdigest()})
                db.commit()
            (OUT/'tender-deadline-page11.txt').write_text(deadline_text, encoding='utf-8')
            save('personnel-import.json', {'first': first, 'idempotent_repeat': second,
                 'source_hashes_checked': len(payload['sources']), 'skill': skill['version']})
            print('PREPARED', json.dumps({k: first[k] for k in ('created','merged','skipped','issues')}),
                  'repeat_skipped', second['skipped'], 'skill', skill['version'], flush=True)
        if args.generate:
            if settings.llm_model != 'deepseek-v4.1-flash':
                raise RuntimeError('业务生成只允许已约定的deepseek-v4.1-flash')
            from app.services.chapter_generation import generate_chapter
            project = db.get(Project, PID)
            chapter = db.get(Chapter, CID)
            if not chapter or chapter.archived or chapter.project_id != project.id:
                raise RuntimeError('指定S2章节不可用')
            user = db.query(User).filter_by(account='alice').one()
            print('GENERATING', chapter.title, 'deadline', project.deadline_at, 'model', settings.llm_model, flush=True)
            # 默认普通业务入口，验证Skill本身；不靠一次性长指令代写章节。
            result = generate_chapter(db, user, chapter, as_of=args.as_of)
            save(f"overview-rev{result['revision']['revision']}.json", result)
            save('overview-generated.json', result)
            print('DONE revision', result['revision']['revision'], flush=True)


if __name__ == '__main__':
    main()

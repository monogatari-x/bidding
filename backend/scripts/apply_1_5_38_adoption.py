"""Adopt skill 1.5.38 (suggestions card, 10th card) after chapter-9 acceptance (rev3)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.37' and old['content_hash'] == '12ae3e9e992062b487dc74901030b8a4e1355fa0e7ce7b6dae3535803135e7b4'
    record = json.loads((OUT / 'candidate-1.5.38.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.38' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '8ae9fc11d9a04d4b2c272e92b4f22c08c7dda04375da8c325e7e6a966d6cff53'
    archive = skills.snapshot_current(old)
    assert skills.hash_file_index(skills.file_index({'root': archive})) == old['content_hash']
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        active = skills.active_version_row(db)
        assert active.version == old['version'] and active.content_hash == old['content_hash']
        assert not db.query(SkillVersion).filter_by(skill_name=candidate['name'], version=candidate['version']).first()
        try:
            for rel in candidate['files']:
                shutil.copy2(candidate['root'] / rel, old['root'] / rel)
            installed = skills.load_skill()
            assert installed['content_hash'] == candidate['content_hash']
            row = skills.ensure_initial_version(db, installed, user)
            row.change_summary = (
                '第9章（对本工程勘察设计的合理化建议）验收通过后采纳1.5.38：新增第10张建议卡'
                '（三要素+与方案/措施/难点/安全四章正向分工+refine_only），difficulty卡关键词去冲突。'
                '第9章rev3：h2恰6与卡一致、跨章0相似对（终修消除与安全章2对）、建议三要素齐、'
                '冲突按已确认采用决定披露、0活blocker。test_d14断言已随候选更新并预跑（含负向对照）。'
                '概况rev41/人员rev9/第7章rev5/第8章rev3定稿不变。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '对本工程勘察设计的合理化建议',
                'accepted_chapter_id': 'f4ace8c4-b2f6-46b3-baf8-8a6858e826cb',
                'accepted_revision_id': '1f5e4b57-87ce-4417-b487-d06463388598',
                'accepted_revision_no': 3,
                'card_count': 10,
                'whole_project_approved': False,
                'user_approval': '2026-11-05 用户确认第9章验收通过并批准采纳1.5.38、推进第10章',
                'review_documents': ['docs/transfer/2026-11-05-D49-交底-GLM.md'],
                'known_residues': [
                    '第4节效益表述偏弱（隐含未点明，守住一次终修上限未再改）',
                    '2条minor事实（既有资料可用性/水文成果路径）条件句处理待合同后确认',
                    'requirements跨章映射与覆盖率口径沿用D45记录',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd49-review' / '1-5-38-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

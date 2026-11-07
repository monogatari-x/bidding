"""Adopt skill 1.5.37 after chapter-8 acceptance (rev3)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.36' and old['content_hash'] == '045827babce37b976997fc8b2c15e221d0a1cd43bb6635fd8288d92f0117a2fe'
    record = json.loads((OUT / 'candidate-1.5.37.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.37' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '12ae3e9e992062b487dc74901030b8a4e1355fa0e7ce7b6dae3535803135e7b4'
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
                '第8章（勘察设计工作重点、难点分析）验收通过后采纳1.5.37：difficulty卡补四个缺口'
                '（重点/难点区分、对策只指向相邻章不复述、与合理化建议章分工、分节边界）+ refine_only。'
                '第8章rev3：h2恰6与卡一致、跨章句相似度0对、原稿硬伤0模仿、工程量按已确认采用决定呈现、'
                '微终修删唯一元叙述分句（禁词核验6/6+终验13/13）。概况rev41/人员rev9/第7章rev5定稿不变。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '勘察设计工作重点、难点分析',
                'accepted_chapter_id': 'fc8c961e-9f4a-44c1-b82e-6745efe34431',
                'accepted_revision_id': '7ce00156-32cd-4bb5-bc6e-3b2f6d24d1b4',
                'accepted_revision_no': 3,
                'whole_project_approved': False,
                'user_approval': '2026-11-05 用户确认第8章验收通过并批准采纳1.5.37、尝试第9章',
                'review_documents': ['docs/transfer/2026-11-04-D48-交底-GLM.md'],
                'known_residues': [
                    'b15两条lint提示判误报保持不动；顿号排版与"我单位"×4与已验收章节同量级',
                    '卡数测试已在候选冻结前预跑通过（test_d14 10 passed，卡数9路由不变）',
                    'requirements跨章映射与覆盖率口径问题沿用D45记录',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd48-review' / '1-5-37-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

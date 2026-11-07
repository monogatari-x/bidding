"""Adopt skill 1.5.26 after formal overview-chapter acceptance; files installed verbatim (hash preserved)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.24' and old['content_hash'] == 'ff7b7cba136cda3689d5e020eba84e92fea4a0cecdf834b52cf316c101122c2a'
    record = json.loads((OUT / 'candidate-1.5.26.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.26' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == 'c3274dd365ad28f57b723725849440ddd1bca889fc5207cfdf941c5115b13b09'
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
                '工程概况章正式验收通过后采纳1.5.26（D33~D36：章节角色限定、完整自然段范式、指标选用卡与对象维度、'
                '清洗失败沿用路径、重复禁令与专题段收束）。正文rev35由配置DeepSeek生成并通过人工审读；'
                '导出f3f33a88全量排版审计通过。人员候选1.5.19仍未采纳，待在本版上合并。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '工程概况',
                'accepted_revision_id': '9a6ceb0e-f49a-437e-a192-02a18e7cf87c',
                'accepted_revision_no': 35,
                'export_job_id': 'f3f33a88-a25c-4c54-9544-7a0d4a1cdc66',
                'whole_project_approved': False,
                'personnel_candidate_accepted': False,
                'user_approval': '2026-11-02 用户确认工程概况章验收通过并批准apply 1.5.26',
                'review_documents': [
                    'docs/transfer/2026-11-02-rev33审读-D33候选1.5.25首次整章生成-GLM.md',
                    'docs/transfer/2026-11-02-D34-交底-GLM.md',
                    'docs/transfer/2026-11-02-D35-交底-GLM.md',
                    'docs/transfer/2026-11-02-D36-交底-GLM.md',
                ],
                'known_residues': [
                    'U+FEFF 零宽字符进入导出正文文本流（复制/搜索可见，孤行根治的唯一实测有效方案）',
                    '修复流程不回写已修复 issue 的状态（附录 s2b2 旧 CLAIM_MISSING_FACT 仍显示已发现）',
                    '211 页未逐页人工查看全本，仅几何审计+概述章逐页；全本视觉留整稿验收',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd36-review' / '1-5-26-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

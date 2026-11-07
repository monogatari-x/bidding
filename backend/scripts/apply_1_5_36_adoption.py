"""Adopt skill 1.5.36 (chain tail of 1.5.34/35/36) after chapter-7 acceptance (rev5)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.33' and old['content_hash'] == '3be92fe6fb218ebc4444505edfc23ae1c535c62aeee31a26dfa494b45e646a52'
    record = json.loads((OUT / 'candidate-1.5.36.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.36' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '045827babce37b976997fc8b2c15e221d0a1cd43bb6635fd8288d92f0117a2fe'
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
                '第7章（质量/进度/保密保证措施）验收通过后采纳1.5.36（链尾；1.5.34/35为中间候选保持冻结）。'
                '新增保密卡与三主题合并卡（1.5.33对该章零卡命中的缺口修复）、合并卡refine_only防LLM追加近义节。'
                '第7章rev5：h2恰6与卡片一致、三主题全覆盖、原稿六硬伤全避开、跨章句相似度0对、'
                '0内容blocker、D44检测0命中。概况rev41与人员rev9定稿不变。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '勘察设计质量、进度、保密等保证措施',
                'accepted_chapter_id': '58e76dd8-58d1-4f72-ad1d-55005a76ca94',
                'accepted_revision_id': 'e80ac9f9-4ca8-407a-905b-12bf1b7f477c',
                'accepted_revision_no': 5,
                'intermediate_candidates_kept_frozen': ['1.5.34', '1.5.35'],
                'whole_project_approved': False,
                'user_approval': '2026-11-04 用户确认第7章验收通过并批准采纳1.5.36、明日推进第8章',
                'review_documents': [
                    'docs/transfer/2026-11-04-D45-交底-GLM.md',
                    'docs/transfer/2026-11-04-D46-交底-GLM.md',
                    'docs/transfer/2026-11-04-D47-交底-GLM.md',
                ],
                'known_residues': [
                    'c5/c6两条claim同落b14（口径待定）',
                    '2条stale lint记录指向已修文本',
                    '项目内同名旧章节归档行存在，跨章比对需按chapter id区分',
                    'requirements跨章重复映射(89db3ef7/f95df51e)保持未动',
                    '覆盖率计算为映射驱动，不反映正文实况',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd47-review' / '1-5-36-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

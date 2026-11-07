"""Adopt skill 1.5.28 (chain tail of 1.5.27->1.5.28) after overview-chapter acceptance (rev36)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.26' and old['content_hash'] == 'c3274dd365ad28f57b723725849440ddd1bca889fc5207cfdf941c5115b13b09'
    record = json.loads((OUT / 'candidate-1.5.28.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.28' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == '15f89239ab53d5984b309344879cdb8d5d3d4bbf45635f6f863748929d49b9ae'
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
                '工程概况章定稿（rev36）与独立首稿验证（rev37）后采纳1.5.28（D37~D39：指标定义拆分与对象维度、'
                'B2回退安全化、附录状态语义、claim去重、年份归属收紧、水能配对确定性检查；'
                '1.5.27为同链中间候选保持冻结）。概况章R1四项已在rev36修复；'
                'rev37验证新文风与规则首轮生效，暴露的水能配对缺口已由1.5.28规则与POWER_PARITY检测覆盖。'
                '人员候选1.5.19仍未采纳，待在本版上合并。'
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
                'accepted_revision_id': '0b118bb8-f761-43a4-942c-1b7ccc0fae0a',
                'accepted_revision_no': 36,
                'independent_first_draft_revision_id': '7def737d-3f87-48b9-83da-0c78fa45a935',
                'export_job_id': '7d8b5423-8dce-4c37-9dad-9608739e3869',
                'intermediate_candidates_kept_frozen': ['1.5.27'],
                'whole_project_approved': False,
                'personnel_candidate_accepted': False,
                'user_approval': '2026-11-02 用户批准采纳1.5.28并启动D40人员章',
                'review_documents': [
                    'docs/transfer/2026-11-02-D33至D36复核结论-GPT.md',
                    'docs/transfer/2026-11-02-D37-交底-GLM.md',
                    'docs/transfer/2026-11-02-D38-交底-GLM.md',
                    'docs/transfer/2026-11-02-D39-交底-GLM.md',
                ],
                'known_residues': [
                    'U+FEFF 零宽字符进入导出正文文本流（用户已批准的排版取舍）',
                    '修复流程不回写已修复 issue 状态（渲染层已按待复核语义显示）',
                    'rev37 的 s1b42 沿用旧稿待人工复核、s2b2 一条 CLAIM_MISSING_FACT 等留在验证记录，不属定稿正文',
                    '211/216 页未逐页人工看全本，全本视觉留整稿验收',
                ],
            }
            audit.record(db, user, 'skill.adopt_after_chapter_acceptance', 'skill_version', row.id, detail)
            db.commit()
        except Exception:
            db.rollback()
            for rel in old['files']:
                shutil.copy2(archive / rel, old['root'] / rel)
            raise
    (OUT / 'd39-review' / '1-5-28-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

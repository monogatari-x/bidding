"""Adopt skill 1.5.39 (followup card, 11th card) after chapter-10 acceptance (rev3)."""
from pathlib import Path
import json, shutil, sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, SkillVersion
from app.services import skills, audit

OUT = Path('var/quality/s2-implementation-2026-10-29')


def main():
    old = skills.load_skill()
    assert old['version'] == '1.5.38' and old['content_hash'] == '8ae9fc11d9a04d4b2c272e92b4f22c08c7dda04375da8c325e7e6a966d6cff53'
    record = json.loads((OUT / 'candidate-1.5.39.json').read_text('utf-8'))
    candidate = skills.load_skill(root=Path(record['root']))
    assert candidate['version'] == '1.5.39' and candidate['content_hash'] == record['content_hash']
    assert candidate['content_hash'] == 'e27d16f9aee146da8b949645e641e463c9f3068d85c5d63c76c9b5d6761933bc'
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
                '第10章（后续服务组织与响应安排）验收通过后采纳1.5.39：新增第11张后续服务卡'
                '（三要素+与人员章阶段分列一致+时限无据不编+refine_only）。第10章rev3：h2恰5与卡一致、'
                '与人员章一致不复述（姓名/证书号/表格行复制全0）、跨章0相似对、试运行配合已补（条件句无编时限）、'
                '0活blocker。章节标题因人员表闸门误触发由「后续服务人员安排」改名（2026-11-05用户裁定接受，'
                '演示后修闸门再议恢复原名）。test_d14断言已随候选更新并预跑（含负向对照）。'
                '前五章定稿不变。'
            )
            saved = skills.snapshot_current(installed)
            assert skills.hash_file_index(skills.file_index({'root': saved})) == installed['content_hash']
            detail = {
                'from_version': old['version'],
                'version': installed['version'],
                'content_hash': installed['content_hash'],
                'action': 'skill.adopt_after_chapter_acceptance',
                'chapter_accepted': True,
                'accepted_chapter': '后续服务组织与响应安排（原名：后续服务人员安排）',
                'accepted_chapter_id': '537a131c-208e-49dd-a30e-34ca5b553b7e',
                'accepted_revision_id': '185c30d3-fed4-4e47-a24b-a71d678ad416',
                'accepted_revision_no': 3,
                'card_count': 11,
                'whole_project_approved': False,
                'user_approval': '2026-11-05 用户确认第10章验收通过并批准采纳1.5.39，转入演示准备',
                'review_documents': ['docs/transfer/2026-11-05-D50-交底-GLM.md'],
                'known_residues': [
                    '章节标题改名偏差（用户裁定接受；演示后修人员表闸门逻辑按章节上下文判定，再议恢复原名）',
                    '10.3条款号未挂claim；requirement_responses为rev1旧文本带stale标记；b8措辞与两项open_questions待合同后确认',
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
    (OUT / 'd50-review' / '1-5-39-adoption.json').write_text(json.dumps(detail, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'adopted': detail['version'], 'content_hash': detail['content_hash']}, ensure_ascii=False))


if __name__ == '__main__':
    main()

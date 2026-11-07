"""Final environmental review findings; uses configured DeepSeek, preserves rev15."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import json
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User, ChapterRevision
from app.services import chapter_generation as cg, professional_repair

OUT = Path('var/quality/s2-implementation-2026-10-29')
FINDINGS = {
    's15b10': '混凝土养护与冲洗废水不能笼统认为沉淀即足以回用或达标；按污染物性质核查悬浮物、pH等，按适用标准选择沉淀及必要调节处理、检测核验后的去向，不虚构排放限值或水质结果。保留生活污水、基坑排水及疏浚扰动措施。',
    's15b14': '本节前文已说明独立专题和监测服务按合同确定，此处却绝对排除现场监测数据采集职责。改为通常设计、施工、监测主体的职责接口，独立监测任务归属依据实际合同确认，不能因当前章未见约定就宣布排除；保留按图实施、设计变更及合同约定验收配合职责。'
}


def main():
    with SessionLocal() as db:
        prior = db.query(ChapterRevision).filter_by(prompt_version='professional-review-v1', base_revision=15,
                     chapter_id=UUID('733fa912-b004-4d4d-a7b6-c25ed023d496')).first()
        if prior:
            raise RuntimeError('Existing repair preserved; do not repeat')
        user = db.query(User).filter_by(account='alice').one()
        rev = professional_repair.repair(db, user, '197f9ee0-1b7f-459c-b1c0-ae00f62ed9ef',
                         OUT / 'candidate-1.5.10', FINDINGS,
                         {'s15b14': ['不承担现场监测数据采集与达标认定的职责']})
        db.commit()
        result = {'revision': cg.serialize_revision(rev)}
    run = OUT / ('environment-' + datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    (run / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (run / 'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']), encoding='utf-8')
    (OUT / 'scheme-latest.json').write_text(json.dumps({'run': str(run), 'revision': rev.revision,
                  'revision_id': str(rev.id), 'business_accepted': False}, indent=2), encoding='utf-8')
    print('ENVIRONMENT_REPAIR_DONE', rev.revision, rev.id, run)


if __name__ == '__main__':
    main()

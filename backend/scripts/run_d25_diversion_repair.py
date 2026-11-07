from pathlib import Path
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg,professional_repair
OUT=Path('var/quality/s2-implementation-2026-10-29')


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run=OUT/('d25-diversion-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    finding='只修正本段材料候选仍有包含关系的问题。按候选1.5.13方法卡正面组织：导流布置/分期、围堰材料结构、是否允许堰顶过水三个维度各写筛选依据和复核，再组合。土石围堰包含过水土石围堰，不得两者并列作互斥材料候选；分段过流不是材料型式；河床通道过流不等于允许堰顶过水。材料未明确时说明条件筛选，或仅列条件适用的材料结构类别，不强加项目适用结论。保留分期洪水、挡水条件和与主体衔接等正确内容。'
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        rev=professional_repair.repair(db,user,'d615cd54-961f-49a4-9163-2441847fb4b3',OUT/'candidate-1.5.13',{'s11b9':finding},
            {'s11b9':['土石围堰（含不过水土石围堰）、过水土石围堰','与分段过流等可行组合之间比选']},checkpoint_dir=OUT/'d25-repair-checkpoints-1513-rev21')
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'business_accepted':False},indent=2),encoding='utf-8')
    print('DIVERSION_DONE',rev.revision,rev.id,run,flush=True)


if __name__=='__main__':main()

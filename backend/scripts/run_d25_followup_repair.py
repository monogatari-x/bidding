"""只重试独立审读仍未通过的三块，复用同一冻结候选，不重写其余正文。"""
from pathlib import Path
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg,professional_repair
OUT=Path('var/quality/s2-implementation-2026-10-29')
FINDINGS={
 's11b9':'前半句虽已说分维度，后半仍写围堰材料结构在土石围堰与分段过流之间比选，原错并未消除。逐句区分导流布置/分期分段、材料与结构型式、允许过水三个维度：分段过流只能是导流组织方式，不能是土石围堰的同层材料结构候选；不过水土石围堰是土石围堰子类，不能互斥。保留每一维度的条件、复核和组合选择路径，不强加本项目未论证可行的固定替代围堰。',
 's18b5':'保留46行5列和前四字段逐字原值。CASS附加任务说明中“清单数量为授权套数记录”仍自行补了未载明的计量单位；改为按实际授权记录核验数量、节点、并发与部署，不把该数量解释为硬件台数，也不预设单位、授权已经核验或实际并发能力。其余任务映射保留。',
 's19b3':'保留11行7列。水文分析成果、冲刷成果、疏浚成果、施工组织成果行仍仅指定其他专业复核，未区分专业独立校核与接口会签。逐行明确由具备该成果相应专业能力、未参与该成果编制的人员独立校核；原跨专业岗位需要时作为接口会签，不以跨专业职务名直接代替专业计算校核。其他已正确独立校核行保留，经济报告条件保持。'
}


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run=OUT/('d25-followup-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        rev=professional_repair.repair(db,user,'832b148b-d128-46e0-8a78-391cc79bf270',OUT/'candidate-1.5.12',FINDINGS,
            {'s11b9':['与分段过流等可行组合之间比选'],'s18b5':['清单数量为授权套数记录'],
             's19b3':['水文专业负责人编制，水工专业负责人复核','水工专业编制，勘察专业复核','水工专业编制，施工组织专业复核','施工组织专业负责人编制，水工专业复核']},
            checkpoint_dir=OUT/'d25-repair-checkpoints-1512-rev20')
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'business_accepted':False},indent=2),encoding='utf-8')
    print('FOLLOWUP_DONE',rev.revision,rev.id,run,flush=True)


if __name__=='__main__':main()

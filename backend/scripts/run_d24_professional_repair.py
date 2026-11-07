from pathlib import Path
from uuid import UUID
from datetime import datetime
import json,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,ChapterRevision
from app.services import chapter_generation as cg,professional_repair
OUT=Path('var/quality/s2-implementation-2026-10-29')
FINDINGS={
 's1b16':'本章未提供高程基准、测站权限等不等于项目实际尚未取得；改为接收核验、发现缺项后按责任取得的工作路径，不断言无依据的当前状态。',
 's4b3':'治理段名不足以证明五里河的主支流关系及汇口以下控制范围；保留招标两段治理对象，先调查水系、站网、来水方向与控制关系再划分计算单元，不无据断言支流关系。',
 's7b12':'组合断面的适应中等承载力地基、占地介于两者之间无普适依据；改为由断面荷载/地质/连接/几何核算确定，并对维护量和抗冲优势附条件。保留全部三候选及六列。',
 's12b10':'设计不能把监测与巡查频次全部交管理制度而排除设计提出要求的责任；写常规、汛期、异常加密原则及触发条件，依适用标准和风险在设计中确定具体计划，制度细化但不得降低要求。',
 's12b15':'工程安全监测仪器是工程设计采购配置，不是我方勘察设计投入设备。前者在本节监测设施清册/技术规格确定并向概算提资，不能以第18设备章替代；保留合同修改义务与标准引用。',
 's16b3':'施工组织专业设计的临时设施布置是本单位内部设计提资；施工单位实施性布置反馈为后续配合资料，不可作为本项设计启动的外部先决条件。保留运行单位等确需外部资料取得路径。',
 's17b14':'投标前必备人员资格证明不可一律在合同签订后落实；区分投标前核验与履约阶段资料取得，或去掉本节非必要的人员资格补办承诺。保留价格资料取得和独立经济评价按合同确定。',
 's19b3':'矩阵列的专业负责人编制/项目负责人校核与后文校审制度角色不一致。按后文编制人员自校、专业负责人校核、项目负责人审核统一矩阵，说明独立校核人与编制人分设。保留原全部成果行列、提交节点和依赖。',
 's19b5':'与修正后的成果矩阵统一编制、独立校核、审核岗位，负责人组织校审不等于同一实际人员编制并独立校核；负责人兼编制须安排其他满足要求的独立校核人员。保留原提资接口与协调机制。'
}


def main():
    run=OUT/('professional-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    with SessionLocal() as db:
        prior=db.query(ChapterRevision).filter(ChapterRevision.prompt_version=='professional-review-v1',ChapterRevision.base_revision==14,ChapterRevision.chapter_id==UUID('733fa912-b004-4d4d-a7b6-c25ed023d496')).first()
        if prior:raise RuntimeError('Preserve existing professional repair; do not repeat blindly')
        user=db.query(User).filter_by(account='alice').one()
        rev=professional_repair.repair(db,user,'98a78626-6b56-4dc6-9a13-7164a9a765b6',OUT/'candidate-1.5.10',FINDINGS,
            {'s7b12':['适应中等承载力地基','占地介于两者之间'],'s12b10':['设计不另行规定固定频次'],'s12b15':['在资源落实后于设备配置章节统一说明']})
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'business_accepted':False},indent=2),encoding='utf-8')
    print('PROFESSIONAL_REPAIR_DONE',rev.revision,rev.id,run)


if __name__=='__main__':main()

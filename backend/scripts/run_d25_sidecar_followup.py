from pathlib import Path
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg,sidecar_review
OUT=Path('var/quality/s2-implementation-2026-10-29')
QUESTIONS={
 2:'区分正常配套设计需调查收集的资料与独立专题采购。正常设计资料由相应专业组织取得，不能说须合同专条先界定才工作；独立专题是否另含再按合同。',
 3:'未见本轮输入不等于招标全文未明确。问是否已核对适用测量标准、设计任务与招标指标，确无指标时如何提出并确认建议；正常测量设计指标可在设计阶段确定，不无据新增投标前必须获批事项。',
 4:'设备型号数量已列46项采用清单，不能还全称未知；人员和设备性能、状态及调度证明按招标实际要求核验，提问明确已知与未知。',
 5:'性能、计量状态与调度未证仍核查，但招标未明确要求随标提交时，不能自行要求投标文件必须附所有资源证明；区分招标投标前要求与履约进场核查。',
 10:'设计阶段施工组织和导流分期由设计根据工况论证，不以合同必须预先约定所有分期时段为前提。建设控制节点或外部约束需核查，正常水文施工专业提资由内部组织。',
 25:'工程等级和设计标准按规模保护对象、适用规范、已有批准设计及发包人要求核定，不把正常设计判定一律转成合同任务边界。输入未见不等于招标未写。',
 27:'穿堤建筑物、围堰若为完成主体设计所需附属或施工组织内容，应按对象与阶段设计深度核验，不能因合同没单列免正常设计；独立增购专题另按合同。',
 32:'内涝及外水位组合是正常排涝设计输入判定；问有无可用标准/批准成果及应如何调查核定，不断言招标未载明，不全转合同边界。',
 35:'先按保护对象、排水单元和主体工程接口判断正常附属设计需覆盖的内容；只有独立排涝专项采购才核合同，不一概把正常设计可选化。',
 36:'控制工期如有批准或发包人要求应核验取得，缺项时设计方仍需按工程量/资源/窗口提出建设进度建议并按约确认，不只等待发包人填日期。',
 39:'建设施工机械与勘察设计46设备表完全不同，不能选择equipment摘要作已有施工机械配置证明。设计施工组织按工程量、工艺产能、窗口论证类型能力需求，再与施工实施资源衔接，不以承包人报设备为设计启动前提。',
 46:'土壤植被及已有水保资料属正常水保设计资料核验与调查收集，不需等合同专条另定才开展；相应专业组织调查，发包人已有资料按约接收，独立专题采购另核。',
 51:'设计阶段的安全卫生设施与作业环境控制不能只提出原则而把所有配置交施工单位；先按设计施工组织、作业场景和适用标准提出本阶段设计要求，实施性组织再细化落实和反馈。',
 54:'招标若要求随标提供性能/计量证据，应投标前核查；否则按适用检定校准要求在进场前落实，不自行追加所有设备证书必须随标的要求。已有表不能证明已检定。'
}
REQUIREMENTS={
 '89db3ef7-82d5-44cd-b5f1-a76172a8e09c':'招标评分针对勘察设计方法方案和设备配置，不要求投标时已完成履约阶段全部设计计算、实际断面与全部试验。按当前方法完整性和资源配置说明判断响应；性能状态仍应按招标要求/进场前核验，不以无既成设计成果直接判方案不响应。不代评标打分或保证得分。',
 '387b3dff-ae2a-4070-a50d-8069e476365f':'原要求为服务按法律规范和发包人要求保证合理使用寿命并在设计文件注明，没有要求投标时给出最终年限数值。按正文对设计文件编制承诺和引用依据判断方法响应，不自加此时已有寿命计算结果的验收条件，不宣称工程寿命已批准。'
}


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    run=OUT/('d25-sidecar-followup-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        rev=sidecar_review.review(db,user,'57178ea8-d4e8-4018-83b8-5ec1cf2e9c59',question_findings=QUESTIONS,requirement_findings=REQUIREMENTS,artifact_dir=run)
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'body_origin_revision':22,'business_accepted':False},indent=2),encoding='utf-8')
    print('SIDECAR_FOLLOWUP_DONE',rev.revision,rev.id,run,flush=True)


if __name__=='__main__':main()

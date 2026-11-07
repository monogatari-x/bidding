"""D25整章审读后的有限修订；仅配置DeepSeek生成正文，旧版本保留。"""
from pathlib import Path
from datetime import datetime
from uuid import UUID
import json,sys,hashlib,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User,ChapterRevision
from app.services import chapter_generation as cg,professional_repair,skills
OUT=Path('var/quality/s2-implementation-2026-10-29')
BASE='f1362dfa-2012-4abe-bd8e-47751e83ca01'
STANDARD='6e1d473b-64d1-4a8a-a349-9ede5f04d8be'
FINDINGS={
 's3b6':'保留编录、异常复查与试验内容。设计需采用天然建材或再利用料时，按本阶段需求核验质量、可供量、运距和利用条件，不以合同未单列免除正常设计必需调查；独立料场专题按实际合同。不得改为已经取得试验结果。',
 's3b8':'保留全部5行5列。天然建材行的适用条件改为设计采用料源和本阶段需求，独立料场专题按合同；不能把正常设计输入调查仅由合同是否单列决定。其他正确行保留。',
 's5b8':'补足具体判流态路径：由流量和断面求平均流速，过水面积与水面宽度之比为水力深度，按弗劳德数结合实际控制关系判别，不将非矩形断面的水力深度等同普通水深。不新增项目参数或伪装已完成计算。原有常流/急流/混合流及水跃方法保留。',
 's5b17':'保留8行全部列。已知水位或可靠控制关系可以设置为对应控制断面的边界，不一概要求边界位于控制断面之外；估算正常水深等条件按流态适当延长计算域并作边界敏感性验证，检查研究区结果不受起算误差支配。其余正确环节保留。',
 's5b18':'删除评论文档章节不能承担职责的内部编写纪律，用实际水文、水工、测量、勘察等专业提资/复核分工表述，保留已有计算成果、异常及敏感性检查交付内容。',
 's8b3':'测量、水文、地勘、结构荷载等输入各由相应专业组织核验取得，不能把任意缺项全部交勘察补充。保留来源、参数适用对象、土层及工况核验要求，不凭输入不足断言项目现实未取得。',
 's9b2':'设计施工组织为我方正常设计内容，施工单位负责实施性组织和现场作业；独立监测任务按实际合同确认，设计监测建议与现场服务区分。不得一概把所有施工组织交施工方或在资料未明时绝对排除独立监测。其余疏浚衔接内容保留。',
 's9b15':'保留设计控制、施工建议、交底和批准权限边界。将绝对宣称设计不承担任何现场监测改成设计建议、按约现场服务、独立监测采购三类任务按真实合同落实；既不无据承诺独立监测，也不无据绝对排除。',
 's10b5':'保留内外水位分别确定。排涝事件与外河洪水应按遭遇关系、过程组合、标准及资料选边界，不预定同频率峰值同步或只有同频率/典型年两种路径。不杜撰本项目实际频率、雨量、泵站规模或已批准参数。',
 's10b8':'保留系统层级和单体结构层级分类与全部候选。不同层级不能当同层互斥方案比较，但允许下一表以比较层级分组，同张物理表不等于混淆层级。使本段与现有分组表相容，不删除表或比较对象。',
 's11b9':'导流布置/分期分段、围堰材料结构、是否允许过水分别比较；土石围堰包含不过水土石围堰，分段过流又不是同层围堰型式，不能硬凑互斥三方案。按工况、地形河床、过流及安全等条件说明选择及复核，保持实际可行候选和拆除衔接。',
 's11b10':'临时工况标准与永久不同，但仍检查临时方案对永久结构和周边保护对象的影响，兼作施工期挡水的永久结构按相应工况复核。不再宣称永久安全不约束临时工程，保留稳定防渗基坑与应急工作。',
 's11b14':'未见本轮输入不能直接宣称建设控制工期实际尚未取得批准；改为接收核查、确有缺项时按责任取得及相对顺序编制。保留以工程量/导流窗口/建设资源论证、服务期不折算施工期等正确内容，不新增具体天数。',
 's11b17':'设计文件包括设计阶段施工组织，并非不承担施工组织。明确不代替施工单位实施性施工组织或作业专项方案，保留各主要工序控制要求和专业接口。',
 's11b18':'先由设计施工组织按工程量、工艺、窗口、场地论证建设施工机械类型、能力和资源需求，再与实施配置衔接；不等承包人报出现有设备才开展正常设计，勘察设计投入设备表也不代替建设施工机械配置。不编造未提供型号、数量或施工天数。',
 's14b3':'按新增核验来源GB50433-2018第4.4.1的责任范围定义组织，不再套用旧版项目建设区加直接影响区两分法。保留实际扰动、永久临时用地及使用管辖资料核对和周边影响分析；取消旧分类不等于免除场外影响防治责任。规范编号与所述条款须引用新增真实来源，不把元数据当全文已核。',
 's14b5':'保留预测分区和时段。按侵蚀类型、扰动地表、单元及适用条件选择测算方法，调查关键参数并核验量级；类比仅按适用依据辅助参数及合理性，不作为资料不足时万能替代。不编造已核公式/系数或项目侵蚀量；若列SL773-2018名称只能用已核元数据真实名称。',
 's17b17':'保留原2行5列及概算正常交付。经济评价行区分设计必要分析/成果与独立经济评价报告，独立报告按实际合同及审批阶段，不能无据自动增加采购成果。表内文件、依赖、岗位及接口保持一致。',
 's17b18':'概算按合同正常交付，经济评价报告是否独立报送依实际任务/审批阶段及既有成果确定；技术经济分析正常开展，不无据把独立报告与概算一律一起提交。保留审查修改及专业一致性检查。',
 's18b4':'原表不证明已经具备所有水质检测能力。按真实设备可支持的勘察/设计任务组织；水质等专项检测按适用项目、设备资料和检测能力核查，不足时按约落实符合要求的检测协作，不编造已合作单位或已有资质。不删除原有作业链和进场核验。',
 's18b5':'完整保留原46行、5列，前4字段名称、型号、数量、用途逐字保真，不改顺序或补单位。仅改附加任务适配解释：浮点工程动测仪与雨波仪等未有资料证明具体功能时，不猜测桩基或水文功能，写核对设备资料和采集/任务要求后匹配；软件按实际授权及部署核验，不将1份软件等同1台硬件。其他有依据的常规功能说明保留。',
 's18b11':'实体单台硬件不能同时作已有备机的规则保留。但南方CASS网络版五节点的清单数量不能当一台设备或单作业面上限，按真实授权节点、并发及部署安排核验。型号/功能不明设备不得无据认定具体任务。保留错峰、调拨租赁拟落实与质量检查，不声称已有备机或已获软件授权证明。',
 's19b2':'编制人与独立校核人必须由不同实际人员承担；审核签发按本单位制度及成果要求落实。不能无据要求所有成果均固定四个不同人员，仍保留项目负责人组织校审和专业校核职责以及服务期总控。',
 's19b3':'完整保留11行7列及所有成果、依赖和节点。计算校核须为具备相应专业能力且独立于该成果编制的人员，跨专业接口会签不能代替专业校核，也不能以共同编制后的相互自校代替独立校核。经济评价独立报告归属与本章修改后正文一致，不无据自动承诺独立报告。'
}


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    candidate=json.loads((OUT/'candidate-1.5.12.json').read_text('utf-8'))
    actual=skills.load_skill(root=candidate['root'])
    if candidate['content_hash']!=actual['content_hash']:raise RuntimeError('Frozen candidate changed')
    run=OUT/('d25-professional-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    (run/'findings.json').write_text(json.dumps(FINDINGS,ensure_ascii=False,indent=2),encoding='utf-8')
    print('REPAIR_START',len(FINDINGS),candidate['version'],candidate['content_hash'],run,flush=True)
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one()
        rev=professional_repair.repair(db,user,BASE,candidate['root'],FINDINGS,
            {'s3b6':['天然建材仅在合同需要时'],'s5b18':['文档章节仅用于'],'s11b10':['不以永久设计标准反向约束']},additional_standard_ids=[STANDARD],checkpoint_dir=OUT/'d25-repair-checkpoints-1512-rev19')
        db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'business_accepted':False},indent=2),encoding='utf-8')
    print('REPAIR_DONE',rev.revision,rev.id,run,flush=True)


if __name__=='__main__':main()

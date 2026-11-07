"""Repair a cross-paragraph equipment inference caught in final native-page review."""
from pathlib import Path
from datetime import datetime
import json, sys, logging
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import chapter_generation as cg, professional_repair, skills
OUT = Path('var/quality/s2-implementation-2026-10-29')

def main():
    logging.basicConfig(level=logging.INFO)
    latest = json.loads((OUT/'scheme-latest.json').read_text('utf-8'))
    if latest['revision_id'] != 'd99b0a80-31d9-4137-826e-6eea7f8c95da':
        raise RuntimeError('Reviewed base has changed')
    candidate = skills.load_skill(root=OUT/'candidate-1.5.13')
    assert candidate['content_hash'] == '2c0aa62110963ccaf3c08939f675572a1510810f339f0e6087b2421062c6ef5f'
    run = OUT/('d25-equipment-final-'+datetime.now().strftime('%Y%m%dT%H%M%S'))
    run.mkdir()
    finding = ('最终Word第69页发现跨段残留推断：本段把静力荷载测试仪与浮点工程动测仪共同表述为载荷、位移量测并联动试验，'
        '后者型号用途未有说明书证明，不能据名称猜测功能，也不能无据把两个设备组成联动试验。'
        '保留抽水试验流量、水位、时间记录的分别核查、同步对应检查，静力荷载试验自身载荷/位移记录检查，'
        '室内设备和有效计量状态、进场前检校及自检不替代检校的正确内容。'
        '浮点工程动测仪按设备资料核实可采集信号、量程、通道、记录方式与拟承担任务的匹配后再使用，'
        '在缺少资料时不指定其用于静载、位移或任何特定检测。不编造已核说明书、既有联动能力或新项目参数。'
        '正文保持正式投标方案的工作安排口吻，不写本次审读、纠错或内部回放说明。')
    (run/'findings.json').write_text(json.dumps({'s18b9':finding},ensure_ascii=False,indent=2),encoding='utf-8')
    with SessionLocal() as db:
        user = db.query(User).filter_by(account='alice').one()
        rev = professional_repair.repair(db,user,latest['revision_id'],OUT/'candidate-1.5.13',{'s18b9':finding},
            {'s18b9':['静力荷载测试仪与浮点工程动测仪的载荷和位移量测']},
            checkpoint_dir=OUT/'d25-repair-checkpoints-1513-rev24')
        db.commit()
        result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    (run/'final.txt').write_text('\n'.join(cg._block_search_text(b) for b in result['revision']['blocks']),encoding='utf-8')
    (OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),
        'business_accepted':False},ensure_ascii=False,indent=2),encoding='utf-8')
    print('FINAL_EQUIPMENT_REPAIR_DONE',rev.revision,rev.id,run,flush=True)

if __name__=='__main__': main()

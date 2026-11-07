"""Expand drawing delivery planning through configured DeepSeek, preserving all other blocks."""
from pathlib import Path
from datetime import datetime
import json,sys,logging
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import User
from app.services import professional_repair,chapter_generation as cg,skills
OUT=Path('var/quality/s2-implementation-2026-10-29')

def main():
    logging.basicConfig(level=logging.INFO)
    base=json.loads((OUT/'scheme-latest.json').read_text('utf-8'))
    if base['revision_id']!='15d7d478-83cf-4610-9ed7-64c5f3da6faf':raise RuntimeError('Reviewed base changed')
    c=json.loads((OUT/'candidate-1.5.14.json').read_text('utf-8'));assert skills.load_skill(root=c['root'])['content_hash']==c['content_hash']
    run=OUT/('d25-atlas-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
    findings={
      's19b7':'保留勘察设计文件构成、阶段深度、使用寿命说明和安全建议承诺；补图册组织总原则：集中分组目录与成果矩阵对应、方案示意与履约工程图分层，统一坐标高程、桩号图例，图纸计算和工程量一致；比例图幅按测量精度、阶段与表达需要确定，无输入不预填比例/图号/尺寸/水位。下一个清单会列图种，不在本段堆重复图名。正式拟工作安排口吻，不评论规则、原稿或评分。',
      's19b8':'当前清单仅4项投标前/履约/接口/签收控制，没有集中图册目录。保留这4项实质内容并补独立清晰的图册分组清单，每个图册组独立一条，注明拟图种、具体表达内容、主要输入及出图条件/深度。按候选1.5.14图册方法卡及本河道工程实际任务覆盖水文、工程地质、总体与河势、堤防及地基、疏浚与穿堤排水、施工组织与导流、监测与管理、水保环保及用地等组，必要时合并相关组，但不可只说“相应图纸”。真实工程图在履约设计获得资料后形成；投标阶段已有方法流程/堤型功能示意与工程图分层。无依据不填固定图幅比例、真实线位/高程/尺寸，不套水库坝址淹没安置图，不新增独立采购专题。不能把本段改成表或增加未授权块，仍输出一个list块，可增加items，原4项完整保留。保持专业紧凑、避免每组重复共同原则。'
    }
    (run/'findings.json').write_text(json.dumps(findings,ensure_ascii=False,indent=2),encoding='utf-8')
    with SessionLocal()as db:
        user=db.query(User).filter_by(account='alice').one();rev=professional_repair.repair(db,user,base['revision_id'],c['root'],findings,checkpoint_dir=OUT/'d25-repair-checkpoints-1514-rev26');db.commit();result={'revision':cg.serialize_revision(rev)}
    (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');(run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8');(OUT/'scheme-latest.json').write_text(json.dumps({'run':str(run),'revision':rev.revision,'revision_id':str(rev.id),'business_accepted':False},ensure_ascii=False,indent=2),encoding='utf-8');print('ATLAS_DONE',rev.revision,rev.id,run,flush=True)

if __name__=='__main__':main()

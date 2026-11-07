"""DeepSeek-only final local edits after independent rev40; never labelled first draft."""
import json,sys,logging
from pathlib import Path
from datetime import datetime
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.models import ChapterRevision,User
from app.services import professional_repair,chapter_generation as cg,skills
OUT=Path(__file__).resolve().parents[1]/'var/quality/s2-implementation-2026-10-29'
BASE='137c9a55-548a-4853-84fe-854ff593dc44'
FINDINGS={
 's1b6':'原授权正式方案第209自然段（索引208）以及县政府县情，对本段这一组经济数据有明确的“2024年以来……全年”叙述范围。恢复本段经济数据的2024年度，不用网页发布年份，不改GDP、财政、规上工业、投资、消费任何数值或政策背景，不加“据某资料”前缀。此前程序只在近距离取年份导致漏认，已修正，不能因提取未识别而删来源有据的年度。',
 's1b26':'本段GDP82.2亿元、三产增加值及增长率是2024年度数据，原授权稿与县政府县情的“2024年以来……全年”明确支持。自然写明2024年，原有数据完整保留，引用选对；不使用发布年冒充统计年，不因程序未识别年份改成没有时间范围的经济数据，不加入编制或取舍说明。',
 's2b6':'本段只交代工程概况中的明确采购事实：勘察设计服务期限30日、实施阶段勘察设计、原有质量标准。保留这些事实和对应引用，省去“我单位按上述范围承担本阶段勘察设计工作”这种重复确认，以及后续测量、地质勘察、水文水力分析及堤防结构设计的技术方法清单，方法在技术方案章展开。用实际正式方案那样简明的业务陈述，不写取数、删减理由或防御性边界说明。',
 's4b7':'本段主题是产业与民生保护的必要性，不是第二遍社会经济概况。删除GDP、产业增加值、游客量和收入、粮食总产量等已在前文列过的统计数字，保留苹果、花椒、草食畜产业特点，以及治理河段两岸为主要粮油产区、农业生产与产业园区、居民生活需要防洪安全的已有事实。围绕洪灾影响与治理作用自然叙述，不新增数据、保护人口、农业产值或空间关系，不写“前文已述”这类编制说明。',
 's4b8':'结尾只收束治理必要性：以堤防、疏浚平整、基础加固回应现状防洪能力低、岸坡抗冲差、河势不稳、抢险条件不足等问题。不要再列14.07、13.1、25.30、0.562以及分段工程量，完整规模已在规模专题列示；不新增工程范围和设施。不写“本节不重复”或采用过程。',
}
def main():
 logging.basicConfig(level=logging.INFO);assert settings.database_url.endswith('/bid_poc')
 record=json.loads((OUT/'candidate-1.5.33.json').read_text(encoding='utf-8'))
 assert skills.load_skill(root=Path(record['root']))['content_hash']==record['content_hash']
 run=OUT/'d42-review'/('final-overview-'+datetime.now().strftime('%Y%m%dT%H%M%S'));run.mkdir()
 (run/'findings.json').write_text(json.dumps(FINDINGS,ensure_ascii=False,indent=2),encoding='utf-8')
 with SessionLocal()as db:
  user=db.query(User).filter_by(account='alice').one()
  rev=professional_repair.repair(db,user,BASE,Path(record['root']),FINDINGS,
       {'s4b7':['82.2','55.49','133.82'],'s4b8':['14.07','13.1','25.30','0.562']},checkpoint_dir=run/'checkpoints')
  db.commit();result={'revision':cg.serialize_revision(rev)}
 (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
 print('DONE',rev.revision,rev.id,'full_regeneration=False accepted=False',flush=True)
if __name__=='__main__':main()

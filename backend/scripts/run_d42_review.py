"""D42 frozen-candidate repair; all business prose comes from configured DeepSeek."""
from pathlib import Path
from uuid import UUID
from datetime import datetime
import argparse,json,logging,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.config import settings
from app.db import SessionLocal
from app.llm import AnthropicCompatClient
from app.models import ChapterRevision,User
from app.services import professional_repair,skills,chapter_generation as cg

OUT=Path(__file__).resolve().parents[1]/'var/quality/s2-implementation-2026-10-29'
BASES={'overview':'0b118bb8-f761-43a4-942c-1b7ccc0fae0a',
       'personnel':'b4b6761d-2860-4af4-8843-a4030370c40c'}
HEADS={'overview':'7def737d-3f87-48b9-83da-0c78fa45a935',
       'personnel':BASES['personnel']}
FINDINGS={
 'overview':{
  's1b35':'独立复核原稿发现“至2010年底”只直接限定末句已开发量，不能证明本段整组统计时点。删除“据截至2010年底的水利资源资料”等自行扩大的年代引导。保留原文有据的主要河流多年平均天然径流量22.624亿立方米、溶水3.286亿立方米、径流总量25.91亿立方米及水资源特征；不另加未知统计年。县域水电资源选定正文已有的县情70万千瓦，不在本段再抄这一数值；省去与之定义和时点未核定的旧县域水能64.16、17.93万千瓦组合。不要用“以某资料为准”“不在本节预设”等声明，也不写取舍理由。引用仍指向支持剩余事实的原来源。',
  's1b36':'旧稿把分河水能统计归为2010体系无足够依据。省去本段普雄河/越西河/漫滩河旧理论量与可开发量数字及旧已开发量、比例，不强凑与县情70万千瓦的关系。保留原资料明确的三条河流名称及其为县内主要水能资源河流的事实，结合本轮已有来源中的其他水利资源事实自然叙述；没有额外已核实事实时宁可简洁，不编电站、供水工程或开发现状，不用来源不足、防御性说明、后续调查计划来补字数。保留真实引用，勿重复邻段径流和背景综述70万千瓦。',
 },
 'personnel':{
  'b5':'原方案造价岗位写确定投资估算编制的主要原则、概算编制的方法依据及取费标准；招标通用条款写设计文件和设计概算。不能据此凭空增加独立投资估算/可研成果。用直接自然的业务语言写造价负责人既有工程量清单编制、造价编制原则与取费依据选用等职责，与本章接口表相互对应。删除“按合同已购阶段”等内部取舍套语，不用“以合同为准”“不编制某成果”等声明。不要机械把估算替换为概算，也不改姓名、岗位、其他专业职责或期限。',
  'b9':'本表是专业分工与接口矩阵，造价行“主要输出”仍写“投资估算、工程量清单”，不能靠b5的弱化句认定没有新增成果承诺。只修正造价行的主要输出，使其直接对应工程量清单、造价编制原则与取费依据等已明确职责，不将投资估算作为新增独立交付成果；不凭词面否定原稿的估算编制原则，也不机械替换成新增概算成果。保留原表题、表头、列数、行数及所有其他单元格，保留岗位与接口对象，不添加内部取舍说明。',
 }
}
FORBIDDEN={'overview':{'s1b35':['2010','64.16','17.93'],'s1b36':['2010','17.93','3.624','5.026','8.291','9.07','23.314','23.123','20.2%','28.9%','46.25%']},
           'personnel':{'b5':['合同已购','以合同为准'],'b9':['投资估算','合同已购']}}

def main():
 ap=argparse.ArgumentParser();ap.add_argument('chapter',choices=BASES);args=ap.parse_args()
 logging.basicConfig(level=logging.INFO)
 assert settings.database_url.endswith('/bid_poc')
 assert AnthropicCompatClient().model=='deepseek-v4.1-flash'
 record=json.loads((OUT/'candidate-1.5.31.json').read_text(encoding='utf-8'))
 candidate=skills.load_skill(root=Path(record['root']))
 assert candidate['content_hash']==record['content_hash']
 run=OUT/'d42-review'/('repair-'+args.chapter+'-'+datetime.now().strftime('%Y%m%dT%H%M%S'))
 run.mkdir(parents=True,exist_ok=False)
 (run/'findings.json').write_text(json.dumps({'base':BASES[args.chapter],'expected_head':HEADS[args.chapter],
      'skill_hash':candidate['content_hash'],'findings':FINDINGS[args.chapter]},ensure_ascii=False,indent=2),encoding='utf-8')
 print('START',run,flush=True)
 with SessionLocal()as db:
  user=db.query(User).filter_by(account='alice').one()
  base=db.get(ChapterRevision,UUID(BASES[args.chapter]))
  original={b['id']:b for b in base.content_json['blocks']}
  rev=professional_repair.repair(db,user,base.id,Path(record['root']),FINDINGS[args.chapter],FORBIDDEN[args.chapter],
        checkpoint_dir=run/'checkpoints',expected_latest_revision_id=HEADS[args.chapter])
  ids=[c['id']for c in rev.content_json.get('claims',[])]
  assert len(ids)==len(set(ids)),'Duplicate persisted claim IDs'
  for b in rev.content_json['blocks']:
   if b['id']not in FINDINGS[args.chapter]:assert b==original[b['id']],'Non-target block changed'
  if args.chapter=='personnel':
   old=original['b9'];new=next(b for b in rev.content_json['blocks']if b['id']=='b9')
   assert new['headers']==old['headers'] and new['caption']==old['caption']
   assert len(new['rows'])==len(old['rows'])
   for before,after in zip(old['rows'],new['rows']):
    assert len(before)==len(after)
    if before[0]=='造价':assert before[:3]==after[:3] and before[4:]==after[4:]
    else:assert before==after
  else:
   # Correct the inherited false era assertion outside business prose; do not erase history.
   qs=[]
   for q in rev.open_questions or []:
    q=dict(q)
    if q.get('block_id')in ('s1b35','s1b36') and '2010' in str(q.get('question','')):
     q['question']='参考稿旧水能组合的统计期、指标定义及与县情数据的关系尚无充分证明；正文已省去该可选组合。后续若确需用于设计，须补原始统计依据。'
     q['review_basis_revision_id']=str(rev.id);q['review_basis_stale']=False
    qs.append(q)
   rev.open_questions=qs
  db.commit();result={'revision':cg.serialize_revision(rev)}
 (run/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
 (run/'final.txt').write_text('\n'.join(cg._block_search_text(b)for b in result['revision']['blocks']),encoding='utf-8')
 print('DONE',rev.revision,rev.id,'accepted=False',flush=True)

if __name__=='__main__':main()

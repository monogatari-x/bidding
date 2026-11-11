"""Frozen-input, no-business-DB A/B drafts. Never calls generation endpoints or persists chapters."""
import os,sys,json,hashlib,time,argparse
from pathlib import Path
from types import SimpleNamespace
BASE=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(BASE/'backend'))
parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--output',default='workbench/data/skill-quality-20261111')
parser.add_argument('--only',choices=['baseline','candidate'])
parser.add_argument('--model', help='Explicit override for a controlled model comparison')
parser.add_argument('--use-policy-target', action='store_true', help='Replay the revised outline length policy')
parser.add_argument('--sectional', action='store_true', help='Exercise the package-bound professional section profile')
args=parser.parse_args()
OUT=BASE/args.output;OUT.mkdir(parents=True,exist_ok=True)
os.environ['BIDPOC_DATABASE_URL']='sqlite:///'+str(OUT/'unused.db').replace('\\','/')
from app.services import skills,chapter_plan,chapter_generation as cg
from app.services import document_policy
from app.llm import AnthropicCompatClient, quality_client
frozen=BASE/'workbench/data/review-20261111'
d=json.loads((frozen/'chapter.json').read_bytes());context=json.loads((frozen/'context.json').read_bytes());rev=d['revisions'][-1]
project=SimpleNamespace(**d['project']);chapter=SimpleNamespace(**d['chapter'])
requirements=[SimpleNamespace(**r) for r in context['requirements'] if r['id'] in chapter.requirement_revision_ids]
facts=[SimpleNamespace(**r) for r in context['facts'] if r['id'] in rev['input_snapshot']['fact_revision_ids']]
blocks=[SimpleNamespace(**r) for r in context['sources'] if r['id'] in rev['input_snapshot']['source_block_ids']]
titles={b.id:'本项目磋商文件（DOCX虚拟页，不代表物理页码）' for b in blocks}
for label,root in [('baseline',None),('candidate',BASE/'backend/skill_candidates/20261111-proposal-v161')]:
 if args.only and label!=args.only:continue
 if (OUT/(label+'.json')).exists():print('SKIP existing draft',label,flush=True);continue
 client=AnthropicCompatClient(model=args.model) if args.model else quality_client()
 print('provider/requested model',client.provider,client.model,flush=True)
 skill=skills.load_skill(root=root)
 if args.use_policy_target:chapter.target_length=document_policy.default_target(chapter.title,chapter.section_key)
 selected=skills.generation_for_chapter(skill,chapter.title,section_key=chapter.section_key)
 g=skills.select_chapter_guidance(chapter.title,skill=skill,section_key=chapter.section_key)
 sections=rev['sub_outline']['sections'] if label=='baseline' else chapter_plan._assemble(chapter,chapter_plan._parse_recommended_structure(g['content']),[],set())
 if args.sectional:
  from app.services.section_generation import professional_sections
  sections=professional_sections(skill,project,chapter)
  if not sections:raise ValueError('No package-bound section profile')
 fragment=skills.build_prompt_fragment(skill,chapter.title,section_key=chapter.section_key)
 system,prompt=cg._build_chapter_prompt(project,chapter,requirements,facts,blocks,titles,skill_fragment=fragment,generation_brief=selected['generation_brief'],sub_outline_text='【本章二级结构，按顺序组织】'+json.dumps(sections,ensure_ascii=False))
 (OUT/(label+'-prompt.json')).write_text(json.dumps({'system':system,'user':prompt},ensure_ascii=False,indent=2),encoding='utf-8')
 started=time.monotonic()
 if args.sectional:
  from app.services.section_generation import generate_sections
  data,usage=generate_sections(cg._call_json,client,system,prompt,sections,cg._chapter_validator,checkpoint_dir=OUT/(label+'-sections'))
 else:
  result=client.chat(system,[{'role':'user','content':prompt}],max_tokens=18000)
  (OUT/(label+'-raw.txt')).write_text(result.text,encoding='utf-8')
  data=cg._extract_json(result.text);usage={'model':result.model,'input_tokens':result.input_tokens,'output_tokens':result.output_tokens}
 cg._chapter_validator(data)
 (OUT/(label+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
 record={'skill_hash':skill['content_hash'],'guidance':g['key'] if g else None,'brief_injected':bool(selected['generation_brief']),'requested_model':client.model,**usage,'seconds':round(time.monotonic()-started,2),'prompt_hash':hashlib.sha256((system+prompt).encode()).hexdigest(),'business_db_written':False}
 (OUT/(label+'-record.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding='utf-8');print(label,record,flush=True)

import sys,json
from uuid import UUID
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project,Chapter,User
from app.services import chapter_generation as cg
project_id = UUID(sys.argv[1]) if len(sys.argv)>1 else UUID('8e4b86dc-af19-460d-af71-a2fa41c3d371')
p=Path('var/quality'); p.mkdir(parents=True,exist_ok=True)
with SessionLocal() as db:
 project=db.query(Project).filter(Project.id==project_id).one()
 chapter=db.query(Chapter).filter(Chapter.project_id==project.id,Chapter.level==1,Chapter.archived.is_(False),Chapter.title.in_(['勘察设计说明和勘察设计方案','勘察设计方案'])).first()
 if chapter is None: raise RuntimeError('未找到核心方案章')
 user=db.query(User).filter(User.account=='alice').one()
 print('START',chapter.title,flush=True)
 result=cg.generate_chapter(db,user,chapter,instruction='按专业小节生成。依据本项目证据细化具体方法、适用条件、操作步骤、校核和成果，避免泛泛管理表述。')
 (p/(str(project_id)+'-sectional-result.json')).write_text(json.dumps(result,ensure_ascii=False,default=str,indent=2),encoding='utf-8')
 print('DONE',flush=True)


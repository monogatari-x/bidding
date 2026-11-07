import sys,json
from pathlib import Path
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project,Chapter,User
from app.services import chapter_generation as cg,docx_export
for pid in ["52e51056-f87e-4f83-9264-a95379f6e7a5","8e4b86dc-af19-460d-af71-a2fa41c3d371","9661102b-a1a5-46af-832c-80aeb1963d61"]:
 if (Path("var/quality")/pid/"export-with-org.json").exists():
  continue
 with SessionLocal() as db:
  p=db.get(Project,UUID(pid));u=db.query(User).filter(User.account=="alice").one()
  c=next(c for c in cg.active_chapters(db,p.id) if c.level==1 and ("组织机构" in c.title or "机构设置" in c.title))
  print("START",p.name,flush=True)
  result=cg.generate_chapter(db,u,c,instruction="提供拟定组织关系表，表头严格为岗位、上级岗位、职责。根岗位上级为无，其余父岗位必须在表内，避免循环与重复。程序据此绘制实际框图。仅拟定岗位安排，不编造具体人员或资质。")
  path=Path("var/quality")/pid;path.mkdir(parents=True,exist_ok=True)
  (path/"org.json").write_text(json.dumps(result,ensure_ascii=False,default=str,indent=2),encoding="utf-8")
  exported=docx_export.create_export(db,u,p,"review_draft")
  (path/"export-with-org.json").write_text(json.dumps(exported,ensure_ascii=False,default=str,indent=2),encoding="utf-8")
  print("DONE",p.name,flush=True)

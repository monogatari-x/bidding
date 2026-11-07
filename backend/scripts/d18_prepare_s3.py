import sys,json
from pathlib import Path
from uuid import UUID
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.db import SessionLocal
from app.models import Project,User
from app.services import outline_plan
with SessionLocal() as db:
 p=db.get(Project,UUID("9661102b-a1a5-46af-832c-80aeb1963d61"))
 u=db.query(User).filter(User.account=="alice").one()
 result=outline_plan.generate_outline(db,u,p)
 Path("var/quality/s3-outline.json").write_text(json.dumps(result,ensure_ascii=False,default=str,indent=2),encoding="utf-8")
 print("DONE",flush=True)

"""引用检查：SourceBlock 是否被要求/事实修订的 source_ids 引用。

source_ids 是 JSON 数组（元素为块 ID 字符串）。POC 规模下按项目取候选行后在
Python 里求交集，避免依赖各数据库的 JSON 查询语法（SQLite / PostgreSQL 双库一致）。
"""
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import FactRevision, RequirementRevision


def find_referencing_revisions(
    db: Session, block_ids: set[str], project_id: UUID | None = None
) -> dict:
    """返回 {"requirements": [...], "facts": [...], "referencing_types": [...]}。

    只返回引用了给定块 ID 的修订 ID（字符串），供 409 details 使用。
    """
    if not block_ids:
        return {"requirements": [], "facts": [], "referencing_types": []}

    req_q = db.query(RequirementRevision).filter(RequirementRevision.source_ids.isnot(None))
    fact_q = db.query(FactRevision).filter(FactRevision.source_ids.isnot(None))
    if project_id is not None:
        req_q = req_q.filter(RequirementRevision.project_id == project_id)
        fact_q = fact_q.filter(FactRevision.project_id == project_id)

    reqs = [str(r.id) for r in req_q.all() if block_ids.intersection(str(s) for s in (r.source_ids or []))]
    facts = [str(f.id) for f in fact_q.all() if block_ids.intersection(str(s) for s in (f.source_ids or []))]
    types = []
    if reqs:
        types.append("requirement")
    if facts:
        types.append("fact")
    return {"requirements": reqs, "facts": facts, "referencing_types": types}

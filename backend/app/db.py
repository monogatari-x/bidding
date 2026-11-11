"""数据库与会话。POC 用 create_all；Alembic 迁移在解析链路（D2）引入。"""
from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import settings


class Base(DeclarativeBase):
    pass


def _engine_kwargs() -> dict:
    if settings.database_url.startswith("sqlite"):
        # SQLite 需要 check_same_thread=False 供 FastAPI 多线程使用
        return {"connect_args": {"check_same_thread": False}}
    return {"pool_pre_ping": True}


engine = create_engine(settings.database_url, **_engine_kwargs())

if settings.database_url.startswith("sqlite"):
    # SQLite 默认不启用外键；打开后复合外键约束才真正生效（PostgreSQL 无此问题）
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _sqlite_fk_on(dbapi_conn, _record):
        cursor = dbapi_conn.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_columns() -> None:
    """POC 轻量加列：create_all 只建缺失的表，不会给已有表补列。

    D6 新增 needs_recheck 布尔列（SQLite 开发库与 PostgreSQL 开发/测试库都可能已存在旧表）。
    这里用 inspector 判存在后 ALTER，可重复执行；正式环境应由 Alembic 迁移接管。
    """
    from sqlalchemy import inspect, text

    boolean_default = "false" if engine.dialect.name.startswith("postgres") else "0"
    timestamp_type = (
        "TIMESTAMP WITH TIME ZONE" if engine.dialect.name.startswith("postgres") else "DATETIME"
    )
    wanted = {
        # D13：项目归档状态与列表排序时间（旧库补列，可重复执行）
        "projects": {
            "status": "VARCHAR(20) NOT NULL DEFAULT 'active'",
            "updated_at": timestamp_type,
        },
        "requirement_revisions": {
            "needs_recheck": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
        },
        "fact_revisions": {
            "needs_recheck": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
            "quote": "TEXT",
        },
        "source_block_corrections": {
            "old_quality": "VARCHAR(20)",
        },
        # D9：目录归档（重生成目录不删除旧章节与正文版本）
        # D11：目录来源与招标结构键（旧库补列，可重复执行）
        "chapters": {
            "archived": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
            "source": "VARCHAR(300)",
            "section_key": "VARCHAR(80)",
        },
        # D9：目录被重做后标记正文需复核
        "chapter_revisions": {
            "needs_recheck": f"BOOLEAN NOT NULL DEFAULT {boolean_default}",
            # D16：正文生成前的本章子大纲（内部骨架）
            "sub_outline": "JSON",
        },
        # D17：导出快照（正文 revision 集 + 问题单 hash）
        "export_jobs": {
            "snapshot": "JSON",
        },
        # D 包：OCR 结构化输出列（ocr-worker；可空、向后兼容，旧库补列可重复执行）
        "source_blocks": {
            "markdown": "TEXT",
            "html_tables": "JSON",
            "blocks_json": "JSON",
        },
    }
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    for table, columns in wanted.items():
        if table not in tables:
            continue
        existing = {col["name"] for col in inspector.get_columns(table)}
        for name, ddl in columns.items():
            if name in existing:
                continue
            with engine.begin() as conn:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}"))
    # D17：fact_revisions.status 扩展 conflict/gap。PostgreSQL 可直接重建 CHECK；
    # SQLite 无法原地改约束（新库由 create_all 建对；旧 SQLite 开发库建议重建）。
    if engine.dialect.name.startswith("postgres") and "fact_revisions" in tables:
        constraints = inspector.get_check_constraints("fact_revisions")
        current_status = next((c.get("sqltext", "") for c in constraints if c.get("name") == "ck_fact_status"), "")
        if not all("'" + value + "'" in current_status for value in ("candidate", "confirmed", "conflict", "gap", "rejected", "superseded")):
            with engine.begin() as conn:
                conn.execute(
                    text("ALTER TABLE fact_revisions DROP CONSTRAINT IF EXISTS ck_fact_status")
                )
                conn.execute(
                    text(
                        "ALTER TABLE fact_revisions ADD CONSTRAINT ck_fact_status CHECK "
                        "(status IN ('candidate','confirmed','conflict','gap','rejected','superseded'))"
                    )
                )
    # 旧项目行补 updated_at（新列先按创建时间回填，之后由 archive/create 显式更新）
    if "projects" in tables:
        with engine.begin() as conn:
            conn.execute(text("UPDATE projects SET updated_at = created_at WHERE updated_at IS NULL"))


def init_db() -> None:
    from pathlib import Path

    from app import models  # noqa: F401  确保模型注册

    if settings.database_url.startswith("sqlite"):
        # sqlite:///./var/poc.db → 确保 var/ 目录存在（SQLite 不会自建目录）
        raw = settings.database_url.split("///", 1)[1]
        parent = Path(raw).parent
        if str(parent) not in ("", "."):
            parent.mkdir(parents=True, exist_ok=True)
    Base.metadata.create_all(bind=engine)
    _ensure_columns()

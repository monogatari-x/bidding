"""应用入口。POC D1：健康检查 + 项目/标段/成果包接口 + 统一错误 + 预置账号。"""
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Depends
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app import errors
from app.db import SessionLocal, init_db
from app.routers import (
    blocks,
    blueprints,
    chapters,
    consistency,
    documents,
    exports,
    facts,
    ocr,
    packages,
    personnel,
    processing,
    projects,
    public_sources,
    requirements,
    skills,
)
from app.seed import seed_if_empty


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    db = SessionLocal()
    try:
        seed_if_empty(db)
        from app.services.processing import recover_interrupted
        recover_interrupted(db)
        from app.services.generation_jobs import recover_interrupted as recover_generation
        recover_generation(db)
    finally:
        db.close()
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="water-bid-poc", version="0.1.0-d1", lifespan=lifespan)

    @app.middleware("http")
    async def request_id_middleware(request: Request, call_next):
        request.state.request_id = errors.new_request_id()
        return await call_next(request)

    app.add_exception_handler(StarletteHTTPException, errors.http_exception_handler)
    app.add_exception_handler(RequestValidationError, errors.validation_exception_handler)
    app.add_exception_handler(Exception, errors.unhandled_exception_handler)

    from app.auth import get_current_user

    @app.get("/api/v1/auth/me")
    def auth_me(user=Depends(get_current_user)):
        return {"id": str(user.id), "account": user.account, "display_name": user.display_name,
                "tenant_id": str(user.tenant_id)}

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "app": "water-bid-poc", "stage": "D1"}

    app.include_router(projects.router, prefix="/api/v1")
    app.include_router(packages.router, prefix="/api/v1")
    app.include_router(documents.router, prefix="/api/v1")
    app.include_router(requirements.router, prefix="/api/v1")
    app.include_router(facts.router, prefix="/api/v1")
    app.include_router(blocks.router, prefix="/api/v1")
    app.include_router(ocr.router, prefix="/api/v1")
    app.include_router(chapters.router, prefix="/api/v1")
    app.include_router(blueprints.router, prefix="/api/v1")
    app.include_router(consistency.router, prefix="/api/v1")
    app.include_router(exports.router, prefix="/api/v1")
    app.include_router(skills.router, prefix="/api/v1")
    app.include_router(personnel.router, prefix="/api/v1")
    app.include_router(processing.router, prefix="/api/v1")
    app.include_router(public_sources.router, prefix="/api/v1")
    return app


app = create_app()

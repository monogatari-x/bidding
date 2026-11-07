"""统一错误结构：{code, message, details, request_id}。details 不得泄露无权对象信息。"""
import uuid

from fastapi import HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


def err(code: str, message: str, status: int, details: dict | None = None) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message, "details": details or {}})


async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    if isinstance(exc.detail, dict) and "code" in exc.detail:
        body = exc.detail
    else:
        body = {"code": "ERROR", "message": str(exc.detail), "details": {}}
    body["request_id"] = request.state.request_id
    return JSONResponse(status_code=exc.status_code, content=body)


async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        status_code=422,
        content={
            "code": "VALIDATION_ERROR",
            "message": "请求参数不合法",
            "details": {"errors": [
                {"loc": [str(x) for x in e.get("loc", [])], "msg": e.get("msg", "")}
                for e in exc.errors()
            ]},
            "request_id": request.state.request_id,
        },
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500,
        content={
            "code": "INTERNAL_ERROR",
            "message": "服务内部错误",
            "details": {},
            "request_id": request.state.request_id,
        },
    )


def new_request_id() -> str:
    return uuid.uuid4().hex[:16]

"""扫描页 OCR 端点（D2 主链路 PaddleOCR 的业务接入）。

只对最新文字层 ParseRun 的 review_page_nos（疑似扫描页）触发；
结果落 SourceBlock(block_type=ocr_page) + ParseRun(parser_id=paddleocr)。
有扫描页时返回202及持久化任务；逐页保存、复用同一任务，不再阻塞HTTP等待全部识别。
PaddleOCR仍由独立.venv-parsers环境执行；未更换OCR引擎。
"""
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.db import get_db
from app.errors import err
from app.models import Document, DocumentVersion, ParseRun, User
from app.services.access import require_project_access

router = APIRouter(tags=["ocr"])



class OcrPageItem(BaseModel):
    page_no: int
    chars: int
    text_head: str
    error: str | None


class OcrRunOut(BaseModel):
    parse_run: dict
    ocr_pages: list[OcrPageItem]


@router.post("/document-versions/{version_id}/ocr", response_model=OcrRunOut)
def ocr_review_pages(
    version_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.id == version_id, DocumentVersion.tenant_id == user.tenant_id)
        .first()
    )
    if version is None:
        raise err("NOT_FOUND", "版本不存在", 404)
    doc = db.query(Document).filter(Document.id == version.document_id).first()
    require_project_access(db, user, doc.project_id, min_role="writer")
    if version.mime != "application/pdf":
        raise err("UNSUPPORTED_TYPE_PENDING", "OCR 当前仅支持 PDF", 422)

    # 取最新文字层 run 的待核对页
    base_run = (
        db.query(ParseRun)
        .filter(
            ParseRun.document_version_id == version.id,
            ParseRun.parser_id == "pypdf-textlayer",
            ParseRun.status.in_(("succeeded", "needs_review")),
        )
        .order_by(ParseRun.created_at.desc())
        .first()
    )
    if base_run is None:
        raise err("NOT_PARSED", "请先完成文字层解析", 409)
    pages = base_run.review_page_nos or []
    if not pages:
        return OcrRunOut(parse_run=_run_dict(base_run), ocr_pages=[])

    # Compatibility entry: real work now uses the same durable task/lock as UI.
    # Do not run a second blocking OCR when a caller repeats the old endpoint.
    from app.routers.processing import ocr
    from fastapi.responses import JSONResponse
    return JSONResponse(status_code=202, content=ocr(version_id, user, db))


def _run_dict(run: ParseRun) -> dict:
    return {
        "id": str(run.id),
        "parser_id": run.parser_id,
        "parser_version": run.parser_version,
        "status": run.status,
        "total_pages": run.total_pages,
        "parsed_pages": run.parsed_pages,
        "failed_pages": run.failed_pages,
        "review_page_nos": run.review_page_nos or [],
        "errors": run.errors or [],
    }

"""文档上传、版本、适用范围与解析接口（D2）。

F1 约定落地：multipart 表单显式携带 scope；
- scope=project_common：lot_ids 必须为空；
- scope=selected_lots：lot_ids 至少 1 个且全部属于本项目。
"""
import mimetypes
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import settings
from app.db import get_db
from app.errors import err
from app.models import (
    Document,
    DocumentApplicability,
    DocumentVersion,
    Lot,
    ParseRun,
    SourceBlock,
    User,
)
from app.schemas import (
    DocumentOut,
    DocumentVersionDetailOut,
    LotOut,
    ParseRunOut,
)
from app.services import access, audit, parse_docx, parse_pdf, refs
from app.storage import open_object

router = APIRouter(tags=["documents"])

PDF_MIME = "application/pdf"
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ALLOWED_MIME_PREFIXES = ("application/pdf", "application/vnd.openxmlformats", "application/vnd.ms-excel", "application/msword", "image/")
MAX_UPLOAD_BYTES = 300 * 1024 * 1024  # 与统一基线一致：单文件上限 300MB


def _build_source_blocks(
    db: Session,
    user: User,
    run: ParseRun,
    version: DocumentVersion,
    pages_text: dict,
    extraction_quality: str = "textlayer",
    printed_page_prefix: str | None = None,
) -> int:
    """页级 SourceBlock 落库（幂等：先清本 ParseRun 旧块再插）。返回块数。"""
    import hashlib

    from app.models import SourceBlock

    db.query(SourceBlock).filter(
        SourceBlock.tenant_id == user.tenant_id,
        SourceBlock.parse_run_id == run.id,
    ).delete(synchronize_session=False)
    objs = []
    for page_no in sorted(pages_text):
        text = pages_text[page_no]
        objs.append(
            SourceBlock(
                tenant_id=user.tenant_id,
                parse_run_id=run.id,
                document_version_id=version.id,
                page_no=page_no,
                printed_page=f"{printed_page_prefix}{page_no}" if printed_page_prefix else None,
                block_type="page",
                text=text,
                content_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest(),
                extraction_quality=(
                    extraction_quality
                    if len(text.strip()) >= parse_pdf.BLANK_THRESHOLD_CHARS
                    else "empty_or_scan"
                ),
            )
        )
    db.add_all(objs)
    db.commit()
    return len(objs)


def _is_docx(version: DocumentVersion) -> bool:
    return version.mime == DOCX_MIME


@router.post("/document-versions/{version_id}/blocks", response_model=dict)
def rebuild_blocks(
    version_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """从存储的原件重建页级 SourceBlock（供已解析历史版本补块）。"""
    version = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.id == version_id, DocumentVersion.tenant_id == user.tenant_id)
        .first()
    )
    if version is None:
        raise err("NOT_FOUND", "版本不存在", 404)
    doc = db.query(Document).filter(Document.id == version.document_id).first()
    access.require_project_access(db, user, doc.project_id, min_role="writer")
    content = open_object(version.object_key)
    if version.mime == PDF_MIME:
        quality, prefix = "textlayer", None
        report = parse_pdf.parse_pdf_text_layer(content)
    elif _is_docx(version):
        quality, prefix = "docx", parse_docx.PRINTED_PAGE_PREFIX
        report = parse_docx.parse_docx_text(content)
    else:
        raise err("UNSUPPORTED_TYPE_PENDING", "当前仅支持 PDF / DOCX 建块", 422)
    run = (
        db.query(ParseRun)
        .filter(ParseRun.document_version_id == version.id, ParseRun.status.in_(("succeeded", "needs_review")))
        .order_by(ParseRun.created_at.desc())
        .first()
    )
    if run is None:
        raise err("NOT_PARSED", "请先触发解析", 409)
    created = _build_source_blocks(
        db, user, run, version, report.pages_text, extraction_quality=quality, printed_page_prefix=prefix
    )
    return {"blocks": created, "parse_run_id": str(run.id)}
def _check_signature(mime: str, head: bytes, filename: str) -> None:
    """文件签名校验（不能只看扩展名）。"""
    if mime == "application/pdf" and not head.startswith(b"%PDF"):
        raise err("FILE_SIGNATURE_MISMATCH", "文件内容不是有效 PDF", 415)
    if filename.lower().endswith((".docx", ".xlsx", ".doc", ".xls")) and not head.startswith(b"PK\x03\x04") and not head.startswith(b"\xd0\xcf\x11\xe0"):
        raise err("FILE_SIGNATURE_MISMATCH", "文件内容与 Office 格式不符", 415)


@router.get("/projects/{project_id}/lots", response_model=list[LotOut])
def list_lots(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = access.get_project_or_404(db, user.tenant_id, project_id)
    access.require_project_access(db, user, project.id, min_role="reviewer")
    return db.query(Lot).filter(Lot.project_id == project.id).order_by(Lot.code).all()


@router.get("/projects/{project_id}/documents", response_model=list[DocumentOut])
def list_documents(
    project_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = access.get_project_or_404(db, user.tenant_id, project_id)
    access.require_project_access(db, user, project.id, min_role="reviewer")
    docs = (
        db.query(Document)
        .filter(Document.project_id == project.id, Document.lifecycle_status != "deleted")
        .order_by(Document.created_at.desc())
        .all()
    )
    result = []
    for doc in docs:
        all_versions = (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.revision.desc())
            .all()
        )
        version = all_versions[0] if all_versions else None
        scope, lot_ids = "", []
        if version is not None:
            apps = (
                db.query(DocumentApplicability)
                .filter(DocumentApplicability.document_version_id == version.id)
                .all()
            )
            if apps and all(a.lot_id is None for a in apps):
                scope = "project_common"
            else:
                scope = "selected_lots"
                lot_ids = [str(a.lot_id) for a in apps if a.lot_id is not None]
        result.append(DocumentOut.from_document(doc, version, scope, lot_ids, versions=all_versions))
    return result


@router.post("/projects/{project_id}/documents", response_model=DocumentOut, status_code=201)
async def upload_document(
    project_id: UUID,
    file: UploadFile = File(...),
    role: str = Form(...),
    classification: str = Form(...),
    scope: str = Form(...),
    title: str | None = Form(default=None),
    document_id: UUID | None = Form(default=None),
    lot_ids: list[UUID] = Form(default=[]),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    project = access.get_project_or_404(db, user.tenant_id, project_id)
    access.require_project_access(db, user, project.id, min_role="writer")

    # ---- 字段校验 ----
    valid_roles = ("tender", "addendum", "base", "reference", "standard", "corporate")
    valid_cls = ("public", "redacted_allowed", "local_only", "unclassified")
    if role not in valid_roles:
        raise err("INVALID_ROLE", f"role 必须是 {valid_roles}", 422)
    if classification not in valid_cls:
        raise err("INVALID_CLASSIFICATION", f"classification 必须是 {valid_cls}", 422)
    if scope not in ("project_common", "selected_lots"):
        raise err("INVALID_SCOPE", "scope 必须是 project_common 或 selected_lots", 422)
    if scope == "project_common" and lot_ids:
        raise err("SCOPE_LOT_CONFLICT", "project_common 不能携带 lot_ids", 422)
    if scope == "selected_lots" and not lot_ids:
        raise err("SCOPE_LOT_REQUIRED", "selected_lots 至少指定一个标段", 422)

    # ---- 标段归属校验 ----
    lots: list[Lot] = []
    for lid in lot_ids:
        lot = access.claim_lot_for_project(db, user.tenant_id, project.id, lid)
        lots.append(lot)

    # ---- 读取与校验文件 ----
    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise err("FILE_TOO_LARGE", "文件超过 300MB 上限", 413)
    if not content:
        raise err("FILE_EMPTY", "文件为空", 422)
    mime = file.content_type or mimetypes.guess_type(file.filename or "")[0] or "application/octet-stream"
    if not mime.startswith(ALLOWED_MIME_PREFIXES):
        raise err("UNSUPPORTED_FILE_TYPE", f"不支持的文件类型：{mime}", 415)
    # DOCX 先按魔数验真：老版 .doc（OLE2）、RTF、HTML 改名/错标 MIME 的"假 DOCX"，
    # 在入库前就给出可操作的中文提示，而不是等到解析时抛 "File is not a zip file"。
    if mime == DOCX_MIME or (file.filename or "").lower().endswith(".docx"):
        problem = parse_docx.docx_format_problem(content)
        if problem:
            raise err("FILE_SIGNATURE_MISMATCH", problem, 415)
    _check_signature(mime, content[:8], file.filename or "")

    from app.storage import save

    object_key, sha256, size = save(content)

    # ---- 文档与版本 ----
    if document_id is not None:
        doc = db.query(Document).filter(
            Document.id == document_id,
            Document.tenant_id == user.tenant_id,
            Document.project_id == project.id,
            Document.lifecycle_status == "active",
        ).first()
        if doc is None:
            raise err("DOCUMENT_NOT_FOUND", "文档不存在或不属于本项目", 404)
        # role/classification 属于文档（非版本）：给已有文档传新版本时忽略表单值，
        # 防止"补遗被列为招标文件"。补遗的正确建模是独立 Document(role=addendum)+
        # affected_document_ids 指向原文档（后者为预留字段，见字段清单）。
        role, classification = doc.role, doc.classification
    else:
        doc = Document(
            tenant_id=user.tenant_id,
            project_id=project.id,
            role=role,
            title=(title or file.filename or "未命名")[:300],
            classification=classification,
            created_by=user.id,
        )
        db.add(doc)
        db.flush()
    last = (
        db.query(DocumentVersion)
        .filter(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.revision.desc())
        .first()
    )
    version = DocumentVersion(
        tenant_id=user.tenant_id,
        document_id=doc.id,
        revision=(last.revision + 1) if last else 1,
        predecessor_id=last.id if last else None,
        original_filename=(file.filename or "unnamed")[:500],
        object_key=object_key,
        sha256=sha256,
        size_bytes=size,
        mime=mime,
        created_by=user.id,
    )
    db.add(version)
    db.flush()

    # ---- 适用范围（一行一个获准标段；公共资料 lot_id 为空）----
    targets: list[UUID | None] = [None] if scope == "project_common" else [lot.id for lot in lots]
    for target in targets:
        db.add(
            DocumentApplicability(
                tenant_id=user.tenant_id,
                document_version_id=version.id,
                project_id=project.id,
                lot_id=target,
                confirmed_by=user.id,
            )
        )
    db.commit()
    db.refresh(doc)
    db.refresh(version)
    return DocumentOut.from_document(doc, version, scope, [str(l.id) for l in lots])


@router.post("/document-versions/{version_id}/parse", response_model=ParseRunOut)
def parse_document_version(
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
    access.require_project_access(db, user, doc.project_id, min_role="writer")

    content = open_object(version.object_key)

    # ---- 解析器分流：PDF 文字层 / DOCX 虚拟页；其他 Office 仍明确不支持 ----
    if version.mime == PDF_MIME:
        import pypdf

        parser_id = parse_pdf.PARSER_ID
        parser_ver = pypdf.__version__
        config_hash = f"blank_threshold={parse_pdf.BLANK_THRESHOLD_CHARS}"
        quality, prefix = "textlayer", None
        report = parse_pdf.parse_pdf_text_layer(content)
    elif _is_docx(version):
        parser_id = parse_docx.PARSER_ID
        parser_ver = parse_docx.parser_version()
        config_hash = f"virtual_page_chars={parse_docx.VIRTUAL_PAGE_CHARS}"
        quality, prefix = "docx", parse_docx.PRINTED_PAGE_PREFIX
        report = parse_docx.parse_docx_text(content)
    else:
        run = ParseRun(
            tenant_id=user.tenant_id,
            document_version_id=version.id,
            parser_id="pending",
            parser_version="-",
            status="failed",
            total_pages=0,
            parsed_pages=0,
            failed_pages=0,
            blank_pages=0,
            errors=[{"page_no": 0, "code": "UNSUPPORTED_TYPE_PENDING", "message": "当前仅支持 PDF 文字层与 DOCX 解析（旧版 .doc/.xls 不支持）"}],
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    # 幂等：同版本同解析器已成功/待核对则复用，不重复解析
    existing = (
        db.query(ParseRun)
        .filter(
            ParseRun.document_version_id == version.id,
            ParseRun.parser_id == parser_id,
            ParseRun.status.in_(("succeeded", "needs_review")),
        )
        .first()
    )
    if existing is not None:
        return existing

    status = "succeeded" if report.failed_pages == 0 and report.blank_pages == 0 else "needs_review"
    if report.total_pages == 0:
        status = "failed"
    run = ParseRun(
        tenant_id=user.tenant_id,
        document_version_id=version.id,
        parser_id=parser_id,
        parser_version=parser_ver,
        config_hash=config_hash,
        status=status,
        total_pages=report.total_pages,
        parsed_pages=report.parsed_pages,
        failed_pages=report.failed_pages,
        blank_pages=report.blank_pages,
        review_page_nos=report.review_page_nos,
        errors=report.errors,
        created_by=user.id,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    # 解析成功后自动生成页级 SourceBlock（失败不阻断解析结果返回）
    try:
        if run.status in ("succeeded", "needs_review"):
            _build_source_blocks(
                db, user, run, version, report.pages_text,
                extraction_quality=quality, printed_page_prefix=prefix,
            )
    except Exception as e:  # noqa: BLE001
        db.rollback()
        run.errors = (run.errors or []) + [{"page_no": 0, "code": "BLOCK_BUILD_FAILED", "message": str(e)[:200]}]
        db.commit()
        db.refresh(run)
    return run


def _block_ids_of_versions(db: Session, version_ids: list[UUID]) -> set[str]:
    if not version_ids:
        return set()
    rows = (
        db.query(SourceBlock.id)
        .filter(SourceBlock.document_version_id.in_(version_ids))
        .all()
    )
    return {str(r[0]) for r in rows}


@router.delete("/documents/{document_id}")
def delete_document(
    document_id: UUID,
    hard: bool = Query(default=False),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除资料。

    默认软删（lifecycle_status='deleted'，列表不再返回，原文与引用保留）；
    ?hard=true 仅在全文块未被任何要求/事实修订引用时物理删除，否则 409 并给出引用计数。
    """
    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.tenant_id == user.tenant_id)
        .first()
    )
    if doc is None:
        raise err("DOCUMENT_NOT_FOUND", "文档不存在", 404)
    access.require_project_access(db, user, doc.project_id, min_role="owner")

    versions = db.query(DocumentVersion).filter(DocumentVersion.document_id == doc.id).all()
    version_ids = [v.id for v in versions]

    if not hard:
        if doc.lifecycle_status == "deleted":
            return {"deleted": True, "mode": "soft", "document_id": str(doc.id), "already": True}
        doc.lifecycle_status = "deleted"
        audit.record(
            db, user, "document.soft_delete", "document", doc.id,
            {"title": doc.title, "versions": len(version_ids)},
        )
        db.commit()
        return {"deleted": True, "mode": "soft", "document_id": str(doc.id)}

    # ---- 硬删：先做引用检查 ----
    block_ids = _block_ids_of_versions(db, version_ids)
    referring = refs.find_referencing_revisions(db, block_ids, project_id=doc.project_id)
    if referring["requirements"] or referring["facts"]:
        raise err(
            "DOCUMENT_REFERENCED",
            "该资料的原文块已被要求/事实引用，不能物理删除；可改用软删除（仅从列表隐藏）",
            409,
            {
                "document_id": str(doc.id),
                "blocks": len(block_ids),
                "requirements": len(referring["requirements"]),
                "facts": len(referring["facts"]),
                "referencing_types": referring["referencing_types"],
                "requirement_ids": referring["requirements"][:20],
                "fact_ids": referring["facts"][:20],
            },
        )

    audit.record(
        db, user, "document.hard_delete", "document", doc.id,
        {
            "title": doc.title,
            "versions": len(version_ids),
            "blocks": len(block_ids),
            "parse_runs": db.query(ParseRun).filter(ParseRun.document_version_id.in_(version_ids)).count()
            if version_ids else 0,
        },
    )
    # 删除顺序：适用范围 → 原文块 → 解析记录 → 版本 → 文档
    if version_ids:
        db.query(DocumentApplicability).filter(
            DocumentApplicability.document_version_id.in_(version_ids)
        ).delete(synchronize_session=False)
        db.query(SourceBlock).filter(
            SourceBlock.document_version_id.in_(version_ids)
        ).delete(synchronize_session=False)
        db.query(ParseRun).filter(
            ParseRun.document_version_id.in_(version_ids)
        ).delete(synchronize_session=False)
        # 版本链自引用先解除，避免自引用外键在部分数据库上逐行校验失败
        db.query(DocumentVersion).filter(
            DocumentVersion.document_id == doc.id,
            DocumentVersion.predecessor_id.isnot(None),
        ).update({DocumentVersion.predecessor_id: None}, synchronize_session=False)
        db.query(DocumentVersion).filter(
            DocumentVersion.document_id == doc.id
        ).delete(synchronize_session=False)
    db.delete(doc)
    db.commit()
    return {"deleted": True, "mode": "hard", "document_id": str(document_id)}


@router.delete("/parse-runs/{run_id}")
def delete_parse_run(
    run_id: UUID,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除一条解析记录（含该次解析产出的原文块）。

    该记录的原文块若已被要求/事实引用，返回 409 PARSE_RUN_REFERENCED，不静默删除。
    """
    run = (
        db.query(ParseRun)
        .filter(ParseRun.id == run_id, ParseRun.tenant_id == user.tenant_id)
        .first()
    )
    if run is None:
        raise err("PARSE_RUN_NOT_FOUND", "解析记录不存在", 404)
    version = db.query(DocumentVersion).filter(DocumentVersion.id == run.document_version_id).first()
    if version is None:
        raise err("PARSE_RUN_NOT_FOUND", "解析记录对应的版本不存在", 404)
    doc = db.query(Document).filter(Document.id == version.document_id).first()
    if doc is None:
        raise err("DOCUMENT_NOT_FOUND", "解析记录对应的文档不存在", 404)
    access.require_project_access(db, user, doc.project_id, min_role="owner")

    block_rows = db.query(SourceBlock.id).filter(SourceBlock.parse_run_id == run.id).all()
    block_ids = {str(r[0]) for r in block_rows}
    referring = refs.find_referencing_revisions(db, block_ids, project_id=doc.project_id)
    if referring["requirements"] or referring["facts"]:
        raise err(
            "PARSE_RUN_REFERENCED",
            "该解析记录产出的原文块已被要求/事实引用，不能删除；请先处理引用条目",
            409,
            {
                "parse_run_id": str(run.id),
                "blocks": len(block_ids),
                "requirements": len(referring["requirements"]),
                "facts": len(referring["facts"]),
                "referencing_types": referring["referencing_types"],
                "requirement_ids": referring["requirements"][:20],
                "fact_ids": referring["facts"][:20],
            },
        )

    audit.record(
        db, user, "parse_run.delete", "parse_run", run.id,
        {
            "parser_id": run.parser_id,
            "parser_version": run.parser_version,
            "document_id": str(doc.id),
            "blocks": len(block_ids),
        },
    )
    db.query(SourceBlock).filter(SourceBlock.parse_run_id == run.id).delete(synchronize_session=False)
    db.delete(run)
    db.commit()
    return {"deleted": True, "parse_run_id": str(run_id), "blocks": len(block_ids)}


@router.get("/document-versions/{version_id}", response_model=DocumentVersionDetailOut)
def get_version(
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
    access.require_project_access(db, user, doc.project_id, min_role="reviewer")
    runs = (
        db.query(ParseRun)
        .filter(ParseRun.document_version_id == version.id)
        .order_by(ParseRun.created_at.desc())
        .all()
    )
    return DocumentVersionDetailOut.from_version(version, doc, runs)

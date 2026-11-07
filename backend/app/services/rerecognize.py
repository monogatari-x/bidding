"""D9 B5：P02 当前页“按意见重新识别”。

POC 范围：
- OCR 页（block_type=ocr_page）→ 重新跑 PaddleOCR 单页；
- PDF 文字层页 → 重新跑 pypdf 单页；
- DOCX 虚拟页/其他 → 保留当前文本，仅按意见让模型校对；
- 结果写 SourceBlockCorrection（不覆盖历史）、写审计，并把引用该页的要求/事实标 needs_recheck。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.errors import err
from app.llm import LLMError
from app.models import Document, DocumentVersion, FactRevision, RequirementRevision, SourceBlock, SourceBlockCorrection, User
from app.services import audit
from app.services import chapter_generation as cg

PARSERS_PY = Path(__file__).resolve().parent.parent.parent / ".venv-parsers" / "Scripts" / "python.exe"
OCR_SCRIPT = Path(__file__).resolve().parent.parent.parent / "scripts" / "ocr_pages.py"
OCR_TIMEOUT_SECONDS = 900
MAX_INSTRUCTION = 4000


def _instruction(instruction: str | None) -> str:
    text = (instruction or "").strip()
    if not text:
        raise err("INSTRUCTION_REQUIRED", "请填写修改意见后再提交", 422)
    if len(text) > MAX_INSTRUCTION:
        raise err("INSTRUCTION_TOO_LONG", f"修改意见不能超过 {MAX_INSTRUCTION} 字", 422)
    return text


def _run_ocr_page(pdf_bytes: bytes, page_no: int) -> tuple[str, str | None]:
    with tempfile.TemporaryDirectory(prefix="bidpoc-rerecog-") as td:
        pdf_path = Path(td) / "src.pdf"
        pdf_path.write_bytes(pdf_bytes)
        out_path = Path(td) / "out.json"
        cmd = [str(PARSERS_PY), str(OCR_SCRIPT), str(pdf_path), str(out_path), str(page_no)]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=OCR_TIMEOUT_SECONDS)  # noqa: S603
        except subprocess.TimeoutExpired:
            return "", f"OCR 超过 {OCR_TIMEOUT_SECONDS}s 上限"
        if not out_path.exists():
            return "", f"OCR 子进程失败：{proc.stderr.decode(errors='replace')[:300]}"
        try:
            data = json.loads(out_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return "", f"OCR 输出无法解析：{exc}"
    if data.get("init_error"):
        return "", str(data["init_error"])[:300]
    page = (data.get("pages") or {}).get(str(page_no)) or {}
    if page.get("error"):
        return "", str(page["error"])[:300]
    return str(page.get("text") or ""), None


def _pdf_page_text(pdf_bytes: bytes, page_no: int) -> tuple[str, str | None]:
    try:
        from app.services.parse_pdf import io_bytes

        import pypdf

        reader = pypdf.PdfReader(io_bytes(pdf_bytes))
        if page_no < 1 or page_no > len(reader.pages):
            return "", f"页号 {page_no} 超出 PDF 页数 {len(reader.pages)}"
        return reader.pages[page_no - 1].extract_text() or "", None
    except Exception as exc:  # noqa: BLE001
        return "", f"{type(exc).__name__}: {str(exc)[:200]}"


def _apply_instruction(
    source_text: str, instruction: str, warnings: list[str]
) -> tuple[str | None, dict | None]:
    """让模型只按意见校对识别文本；数值不得超出“识别文本 + 意见”范围。"""

    def validator(data: dict) -> None:
        if not isinstance(data.get("text"), str):
            raise ValueError("缺少 text 字符串")

    system = (
        "你是招标文件页面文字校对助手。只输出一个合法 JSON 对象，不要 Markdown、不要解释。\n"
        "任务：在不改变原意的前提下，按用户修改意见修正页面识别文本。\n"
        "硬约束：\n"
        "1. 只能修正识别错误与按意见调整；不得新增原文没有的事实或数值；\n"
        "2. 所有数值必须出现在“当前识别文本”或“用户意见”中；\n"
        '输出结构：{"text":"校对后的整页文本","notes":["修改说明"]}'
    )
    prompt = (
        "【当前识别文本】\n"
        + source_text[:12000]
        + "\n\n【用户修改意见】\n"
        + instruction
        + "\n\n请输出校对后的整页文本。只输出 JSON。"
    )
    allowed = {cg._normalize_number(x) for x in cg._numbers_in(source_text + instruction)}
    try:
        client = cg.AnthropicCompatClient()
    except LLMError as exc:
        warnings.append(f"模型未配置，修改意见未应用：{exc}")
        return None, None
    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    bad: list[str] = []
    for attempt in range(2):
        try:
            data, usage = cg._call_json(
                client, system, prompt, validator, max_tokens=8192, purpose="page-rerecognize"
            )
        except LLMError as exc:
            warnings.append(f"模型校对失败，已保留重新识别结果：{exc.code} {exc}")
            return None, usage_total
        usage_total["model"] = usage.get("model") or usage_total["model"]
        usage_total["input_tokens"] += int(usage.get("input_tokens") or 0)
        usage_total["output_tokens"] += int(usage.get("output_tokens") or 0)
        usage_total["retries"] += int(usage.get("retries") or 0)
        text = str(data.get("text") or "").strip()
        bad = [
            n for n in cg._numbers_in(text) if cg._normalize_number(n) not in allowed
        ]
        if not bad:
            return text, usage_total
        if attempt == 0:
            prompt += (
                "\n\n【上一次输出出现了原文和意见中都没有的数值，必须删除或改正】\n"
                + ", ".join(dict.fromkeys(bad))
            )
    warnings.append(f"模型输出含无法核实的数值 {', '.join(dict.fromkeys(bad))}，已保留重新识别结果。")
    return None, usage_total


def _referencing_revisions(db: Session, project_id: UUID, block_id: UUID):
    target = str(block_id)
    reqs = (
        db.query(RequirementRevision)
        .filter(
            RequirementRevision.project_id == project_id,
            RequirementRevision.status.in_(("candidate", "confirmed")),
            RequirementRevision.source_ids.isnot(None),
        )
        .all()
    )
    facts = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed")),
            FactRevision.source_ids.isnot(None),
        )
        .all()
    )
    hit_reqs = [r for r in reqs if target in {str(s) for s in (r.source_ids or [])}]
    hit_facts = [f for f in facts if target in {str(s) for s in (f.source_ids or [])}]
    return hit_reqs, hit_facts


def rerecognize_block(
    db: Session,
    user: User,
    block: SourceBlock,
    doc: Document,
    version: DocumentVersion,
    instruction: str | None,
) -> dict:
    text = _instruction(instruction)
    warnings: list[str] = []
    usage = None
    mode = "llm_only"
    recognition_error = None

    from app.storage import open_object

    try:
        content = open_object(version.object_key) if version.object_key else b""
    except FileNotFoundError:
        raise err(
            "SOURCE_FILE_MISSING",
            "原件文件不存在，无法重新识别本页",
            409,
            {"object_key": version.object_key},
        )
    if block.block_type == "ocr_page":
        mode = "ocr"
        recognized, recognition_error = _run_ocr_page(content, block.page_no)
    elif version.mime == "application/pdf" and block.block_type == "page":
        mode = "pypdf"
        recognized, recognition_error = _pdf_page_text(content, block.page_no)
    else:
        recognized = block.text or ""
        warnings.append("该页类型不支持重新 OCR/解析，已保留当前文本，仅按意见校对。")

    if recognition_error:
        raise err(
            "RERECOGNIZE_FAILED",
            f"重新识别失败：{recognition_error}",
            500,
            {"mode": mode, "page_no": block.page_no},
        )
    if not recognized.strip():
        recognized = block.text or ""
        warnings.append("重新识别结果为空，已保留当前文本。")

    corrected, usage = _apply_instruction(recognized, text, warnings)
    if corrected is not None:
        recognized = corrected

    old_text = block.text or ""
    changed = recognized != old_text
    if not changed:
        return {
            "changed": False,
            "block": {
                "id": str(block.id),
                "page_no": block.page_no,
                "text": block.text,
                "extraction_quality": block.extraction_quality,
            },
            "old_text": old_text,
            "new_text": recognized,
            "mode": mode,
            "warnings": warnings,
            "usage": usage,
            "requirements_marked": 0,
            "facts_marked": 0,
        }

    req_hits, fact_hits = _referencing_revisions(db, doc.project_id, block.id)
    correction = SourceBlockCorrection(
        tenant_id=user.tenant_id,
        block_id=block.id,
        old_text=old_text,
        new_text=recognized,
        old_quality=block.extraction_quality,
        actor_id=user.id,
        reason=f"按意见重新识别：{text}",
        created_by=user.id,
    )
    db.add(correction)
    block.text = recognized
    block.content_sha256 = hashlib.sha256(recognized.encode("utf-8")).hexdigest()
    block.extraction_quality = "corrected"
    for row in req_hits + fact_hits:
        row.needs_recheck = True

    audit.record(
        db,
        user,
        "source_block.rerecognize",
        "source_block",
        block.id,
        {
            "document_id": str(doc.id),
            "document_version_id": str(version.id),
            "page_no": block.page_no,
            "mode": mode,
            "instruction": text,
            "chars_before": len(old_text),
            "chars_after": len(recognized),
            "requirements_marked": len(req_hits),
            "facts_marked": len(fact_hits),
            "model": (usage or {}).get("model"),
            "input_tokens": (usage or {}).get("input_tokens", 0),
            "output_tokens": (usage or {}).get("output_tokens", 0),
            "warnings": warnings,
        },
    )
    db.commit()
    db.refresh(block)
    return {
        "changed": True,
        "block": {
            "id": str(block.id),
            "page_no": block.page_no,
            "text": block.text,
            "extraction_quality": block.extraction_quality,
        },
        "correction_id": str(correction.id),
        "old_text": old_text,
        "new_text": recognized,
        "mode": mode,
        "warnings": warnings,
        "usage": usage,
        "requirements_marked": len(req_hits),
        "facts_marked": len(fact_hits),
    }

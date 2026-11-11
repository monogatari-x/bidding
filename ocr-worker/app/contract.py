"""OCR worker 结果契约。

设计要点（依据 docs/2026-11-10-工作台内部系统入口与OCR升级-一期实施计划书.md §4.1）：
- schema_version 标识契约版本；engine/包版本与配置指纹随结果落盘，缓存键与之绑定。
- 每页一个 page result；text 为权威引用文本（线性化），markdown/html_tables/blocks 为辅助视图。
- 表格/公式/图像带复核标记（review），模型结果不得冒充人工复核。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

SCHEMA_VERSION = "1.0"

# 版面块类型白名单
BLOCK_TYPES = {"title", "text", "table", "figure", "formula", "header", "footer", "separator"}

# 任务级状态机
JOB_STATES = {"queued", "loading", "running", "completed", "partial", "failed", "cancelled"}


def config_fingerprint(params: dict[str, Any], engine_versions: dict[str, str]) -> str:
    """配置指纹：缓存键组成部分。params 或引擎版本任一变化 → 新指纹 → 新解析版本，不覆盖旧结果。"""
    payload = {"params": params, "engine": engine_versions}
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def make_block(
    page_no: int,
    index: int,
    block_type: str,
    bbox: list[float] | None,
    text: str = "",
    *,
    reading_order: int | None = None,
    table_ref: str | None = None,
    cells: list[dict] | None = None,
    crop_ref: str | None = None,
    review: bool = False,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    if block_type not in BLOCK_TYPES:
        raise ValueError(f"unknown block_type: {block_type}")
    block: dict[str, Any] = {
        "block_id": f"p{page_no}-b{index:02d}",
        "type": block_type,
        "reading_order": reading_order if reading_order is not None else index,
    }
    if bbox is not None:
        if len(bbox) != 4:
            raise ValueError("bbox must be [x1,y1,x2,y2]")
        block["bbox"] = [round(float(v), 1) for v in bbox]
        block["bbox_unit"] = "px"  # 渲染后像素坐标；坐标口径见 page_meta.render_scale
    if text:
        block["text"] = text
    if table_ref:
        block["table_ref"] = table_ref
    if cells is not None:
        block["cells"] = cells
    if crop_ref:
        block["crop_ref"] = crop_ref
    if review:
        block["review"] = True
    if extra:
        block.update(extra)
    return block


def make_page_result(
    page_no: int,
    *,
    status: str,
    text: str,
    page_meta: dict[str, Any],
    blocks: list[dict[str, Any]] | None = None,
    markdown: str | None = None,
    html_tables: dict[str, str] | None = None,
    formulas: list[str] | None = None,
    review_flags: list[str] | None = None,
    cross_page_tables: list[dict[str, Any]] | None = None,
    elapsed_ms: int = 0,
    cache_hit: bool = False,
    error: dict[str, str] | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "page_no": int(page_no),
        "status": status,  # ok | failed
        "text": text,
        "char_count": len(text),
        "page_meta": page_meta,
        "elapsed_ms": int(elapsed_ms),
        "cache_hit": bool(cache_hit),
    }
    if blocks is not None:
        result["blocks"] = blocks
    if markdown is not None:
        result["markdown"] = markdown
    if html_tables:
        result["html_tables"] = html_tables
    if formulas:
        result["formulas"] = formulas
    if review_flags:
        result["review_flags"] = review_flags
    if cross_page_tables:
        result["cross_page_tables"] = cross_page_tables
    if error:
        result["error"] = error
    return result


def validate_page(result: dict[str, Any]) -> list[str]:
    """轻量结构校验，返回问题列表（空 = 通过）。写入缓存前必须通过。"""
    issues: list[str] = []
    for key in ("page_no", "status", "text", "page_meta", "elapsed_ms"):
        if key not in result:
            issues.append(f"missing key: {key}")
    if result.get("status") not in ("ok", "failed"):
        issues.append(f"bad status: {result.get('status')}")
    if result.get("status") == "failed" and not result.get("error"):
        issues.append("failed page requires error")
    blocks = result.get("blocks") or []
    seen_ids: set[str] = set()
    for b in blocks:
        bid = b.get("block_id", "")
        if not bid:
            issues.append("block missing block_id")
        if bid in seen_ids:
            issues.append(f"duplicate block_id: {bid}")
        seen_ids.add(bid)
        if b.get("type") not in BLOCK_TYPES:
            issues.append(f"block {bid} bad type: {b.get('type')}")
        if "bbox" in b and len(b["bbox"]) != 4:
            issues.append(f"block {bid} bad bbox")
    tables = result.get("html_tables") or {}
    for ref in (b.get("table_ref") for b in blocks if b.get("table_ref")):
        if ref not in tables:
            issues.append(f"block references unknown table: {ref}")
    return issues


def engine_info(
    *,
    pipeline: str,
    paddleocr: str,
    paddlex: str,
    paddlepaddle: str,
    device: str,
    models_fingerprint: str = "",
) -> dict[str, str]:
    return {
        "pipeline": pipeline,
        "paddleocr": paddleocr,
        "paddlex": paddlex,
        "paddlepaddle": paddlepaddle,
        "device": device,
        "models_fingerprint": models_fingerprint,
    }

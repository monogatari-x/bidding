"""D17：越界输入防护（F07 / 验收 T11）。

生成任务包如果命中历史库/其他项目片段（其他项目名、地区名、规范分区名），
且这些实体不在本项目招标文件语料中 → ``FOREIGN_ENTITY``（blocker），
并从证据包中剔除，避免旧项目事实被当成当前项目事实。

机制通用：
- 其他项目名：同租户下其它 Project.name 的完整名称与高辨识度片段；
- 地区名：从其它项目名中提取的“X县/X市/X区/X州/X镇/X乡”；
- 规范分区：罗马数字分区（如 Ⅲ区）与常见分区词（盆地腹部区等）；
- 本项目招标文件（tender/addendum）全文作为允许语料，出现即不算越界。
"""
from __future__ import annotations

import re
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Document, DocumentVersion, Project, SourceBlock

PLACE_RE = re.compile(r"[一-龥]{2,10}(?:县|市|区|州|镇|乡|旗)")
ROMAN_ZONE_RE = re.compile(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ]\s*区")
ZONE_WORDS = ("盆地腹部区", "川西平原区", "盆周山地区", "丘陵平原区", "山前平原区")
NORMALIZE_RE = re.compile(r"\s+")


def _normalize(text: str | None) -> str:
    return NORMALIZE_RE.sub("", str(text or ""))


def tender_corpus(db: Session, project_id: UUID) -> str:
    rows = (
        db.query(SourceBlock.text)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(
            Document.project_id == project_id,
            Document.role.in_(("tender", "addendum")),
        )
        .all()
    )
    return "\n".join(row[0] or "" for row in rows)


def build_whitelist(db: Session, project: Project, tender_text: str | None = None) -> dict:
    corpus = tender_text if tender_text is not None else tender_corpus(db, project.id)
    others = (
        db.query(Project)
        .filter(Project.tenant_id == project.tenant_id, Project.id != project.id)
        .all()
    )
    foreign_names: set[str] = set()
    place_tokens: set[str] = set()
    for other in others:
        name = _normalize(other.name)
        if len(name) >= 6:
            foreign_names.add(name)
        for token in PLACE_RE.findall(other.name or ""):
            token_norm = _normalize(token)
            if len(token_norm) >= 2:
                place_tokens.add(token_norm)
    zones = set(ROMAN_ZONE_RE.findall(corpus or ""))
    zones.update(word for word in ZONE_WORDS if word in (corpus or ""))
    return {
        "project_name": _normalize(project.name),
        "tender_norm": _normalize(corpus),
        "foreign_names": foreign_names,
        "place_tokens": place_tokens,
        "zone_tokens": zones,
    }


def detect_entities(text: str, whitelist: dict) -> list[dict]:
    """返回文本中的越界实体（不在本项目招标语料中的其他项目名/地区/分区）。"""
    normalized = _normalize(text)
    corpus = whitelist.get("tender_norm") or ""
    project_name = whitelist.get("project_name") or ""
    hits: list[dict] = []
    for name in whitelist.get("foreign_names") or []:
        if name and name in normalized and name not in corpus and name not in project_name:
            hits.append({"type": "other_project", "entity": name})
    for token in whitelist.get("place_tokens") or []:
        if token and token in normalized and token not in corpus and token not in project_name:
            hits.append({"type": "place", "entity": token})
    for token in whitelist.get("zone_tokens") or []:
        token_norm = _normalize(token)
        if token_norm and token_norm in normalized and token_norm not in corpus:
            hits.append({"type": "zone", "entity": token_norm})
    # 原文里没有出现过的罗马数字分区，一律视为越界（历史模板残留）
    for match in ROMAN_ZONE_RE.finditer(normalized):
        token_norm = _normalize(match.group(0))
        if token_norm not in corpus and not any(hit["entity"] == token_norm for hit in hits):
            hits.append({"type": "zone", "entity": token_norm})
    # 去重
    seen = set()
    unique = []
    for hit in hits:
        key = (hit["type"], hit["entity"])
        if key in seen:
            continue
        seen.add(key)
        unique.append(hit)
    return unique


def _block_text(block) -> str:
    if isinstance(block, dict):
        btype = block.get("type")
        if btype in ("heading", "paragraph"):
            return str(block.get("text") or "")
        if btype == "list":
            return "\n".join(str(item) for item in (block.get("items") or []))
        if btype == "table":
            parts = [str(block.get("caption") or "")]
            parts.extend(str(item) for item in (block.get("headers") or []))
            for row in block.get("rows") or []:
                parts.extend(str(item) for item in (row or []))
            return "\n".join(parts)
        return str(block.get("text") or "")
    return str(getattr(block, "text", "") or "")


def filter_evidence_blocks(
    db: Session,
    project: Project,
    blocks: list,
    *,
    whitelist: dict | None = None,
) -> tuple[list, list[dict]]:
    """从证据包中剔除含越界实体的块，并返回 FOREIGN_ENTITY issue。"""
    if not blocks:
        return blocks, []
    if whitelist is None:
        whitelist = build_whitelist(db, project)
    version_ids = {getattr(block, "document_version_id", None) for block in blocks}
    versions = db.query(DocumentVersion).filter(DocumentVersion.id.in_(version_ids)).all()
    docs = db.query(Document).filter(Document.id.in_({v.document_id for v in versions})).all()
    title_by_version = {
        version.id: next((doc.title for doc in docs if doc.id == version.document_id), "")
        for version in versions
    }
    kept = []
    issues: list[dict] = []
    for block in blocks:
        entities = detect_entities(_block_text(block), whitelist)
        if not entities:
            kept.append(block)
            continue
        issues.append(
            {
                "code": "FOREIGN_ENTITY",
                "severity": "blocker",
                "status": "found",
                "block_id": str(getattr(block, "id", "")),
                "message": (
                    f"证据块含与本项目招标文件不符的实体："
                    f"{'、'.join(hit['entity'] for hit in entities)}；已从证据包剔除。"
                ),
                "detail": {
                    "entities": entities,
                    "page_no": getattr(block, "page_no", None),
                    "document_title": title_by_version.get(
                        getattr(block, "document_version_id", None), ""
                    ),
                    "rule_source": "foreign_entity",
                },
            }
        )
    return kept, issues


def detect_foreign_entities(blocks: list[dict], whitelist: dict) -> list[dict]:
    """生成后检查正文块中的越界实体。"""
    issues: list[dict] = []
    for block in blocks or []:
        entities = detect_entities(_block_text(block), whitelist)
        if not entities:
            continue
        issues.append(
            {
                "code": "FOREIGN_ENTITY",
                "severity": "blocker",
                "status": "found",
                "block_id": str(block.get("id") or ""),
                "message": (
                    f"正文出现与本项目无关的实体：{'、'.join(hit['entity'] for hit in entities)}；"
                    "疑似历史库/其他项目残留，请删除或核实。"
                ),
                "detail": {"entities": entities, "rule_source": "foreign_entity"},
            }
        )
    return issues

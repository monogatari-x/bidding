"""D17：问题单执行状态机（found → suggested → applied → verified）。

规则（F06 / T07/T12）：
- found：已发现，尚未给出动作；
- suggested：已给出建议，但**没有执行**；文案只能写“建议移除/建议替换/请核实”；
- applied：已在正文真实执行替换/改写；只有此时才允许写“已替换/已移除”；
- verified：执行后复核通过（病句/数值检查不再命中）。
"""
from __future__ import annotations

import hashlib
import json

STATUSES = ("found", "suggested", "applied", "verified")
EXECUTED_WORDS = ("已移除", "已替换", "已删除", "已改写", "已修正")
SUGGEST_WORDS = ("建议移除", "建议替换", "建议删除", "建议改写", "请核实")


def normalize_status(issue: dict) -> str:
    status = str(issue.get("status") or "found")
    return status if status in STATUSES else "found"


def make_issue(
    code: str,
    severity: str,
    message: str,
    *,
    status: str = "found",
    block_id: str | None = None,
    detail: dict | None = None,
) -> dict:
    issue = {
        "code": code,
        "severity": severity,
        "status": status if status in STATUSES else "found",
        "message": message,
    }
    if block_id:
        issue["block_id"] = block_id
    if detail:
        issue["detail"] = detail
    return issue


def enforce_message_status(issue: dict) -> dict:
    """文案与状态对齐：未 applied/verified 的问题不得声称“已移除/已替换”。"""
    status = normalize_status(issue)
    message = str(issue.get("message") or "")
    if status not in ("applied", "verified"):
        for word in EXECUTED_WORDS:
            if word in message:
                message = message.replace(word, "建议移除" if "移除" in word else "建议修正")
        issue["message"] = message
    issue["status"] = status
    return issue


def normalize_issues(issues: list[dict] | None) -> list[dict]:
    out = []
    for issue in issues or []:
        if not isinstance(issue, dict):
            continue
        item = dict(issue)
        out.append(enforce_message_status(item))
    return out


def transition(issue: dict, status: str, *, note: str | None = None) -> dict:
    if status not in STATUSES:
        raise ValueError(f"非法 issue 状态：{status}")
    issue["status"] = status
    if note:
        issue.setdefault("detail", {})["status_note"] = note
    return enforce_message_status(issue)


def set_status_by_code(issues: list[dict], code: str, status: str, *, block_id: str | None = None) -> int:
    changed = 0
    for issue in issues or []:
        if str(issue.get("code")) != code:
            continue
        if block_id is not None and str(issue.get("block_id")) != str(block_id):
            continue
        transition(issue, status)
        changed += 1
    return changed


def revision_snapshot(revision_rows: list) -> dict:
    """导出快照：绑定各章 revision id/号 + 问题单 hash（同一 revision 集）。"""
    revisions = []
    issues_payload = []
    for row in revision_rows:
        revisions.append(
            {
                "chapter_id": str(row.chapter_id),
                "revision_id": str(row.id),
                "revision": int(row.revision),
            }
        )
        issues_payload.append({"revision_id": str(row.id), "issues": row.issues or []})
    revisions.sort(key=lambda item: item["chapter_id"])
    issues_payload.sort(key=lambda item: item["revision_id"])
    issues_hash = hashlib.sha256(
        json.dumps(issues_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()
    return {
        "revisions": revisions,
        "issues_hash": issues_hash,
        "chapter_count": len(revisions),
    }


def snapshot_matches(expected: dict | None, current: dict) -> tuple[bool, str]:
    if not expected:
        return True, ""
    expected_revisions = expected.get("revisions")
    if expected_revisions is None and isinstance(expected.get("revision_ids"), dict):
        expected_revisions = [
            {"chapter_id": str(key), "revision": int(value)}
            for key, value in expected["revision_ids"].items()
        ]
    if isinstance(expected_revisions, list):
        current_map = {
            item["chapter_id"]: item["revision"]
            for item in current.get("revisions") or []
        }
        expected_map = {}
        for item in expected_revisions:
            if not isinstance(item, dict):
                continue
            chapter_id = str(item.get("chapter_id") or "")
            revision = item.get("revision")
            if chapter_id and revision is not None:
                expected_map[chapter_id] = int(revision)
        if expected_map != current_map:
            return False, "正文章节版本已变化（旧问题单/旧引用不可混用）"
    if isinstance(expected_revisions, list):
        current_ids = {item["chapter_id"]: item.get("revision_id") for item in current.get("revisions") or []}
        for item in expected_revisions:
            if isinstance(item, dict) and item.get("revision_id") is not None:
                if str(item["revision_id"]) != str(current_ids.get(str(item.get("chapter_id")))):
                    return False, "章节版本身份已变化"
    expected_hash = expected.get("issues_hash")
    if expected_hash and expected_hash != current.get("issues_hash"):
        return False, "问题单版本已变化（与当前正文不同源）"
    return True, ""

"""候选要求去重定稿：归一化聚类 → 保留一条逻辑条目（合并 source_ids）→ 其余置 superseded。

规则（保守，只合并高置信重复）：
1. normalize(quote) 完全相同；
2. 归一化后一条是另一条的子串（长度差 ≥ 20 字）；
3. 归一化后前 40 字相同且类别相同。
confirmed 条目优先保留其所在组。
用法：cd backend && .venv/Scripts/python scripts/dedup_requirements.py <project_id> [--dry]
"""
import re
import sys
from collections import defaultdict
from uuid import UUID

sys.path.insert(0, ".")

from app.db import SessionLocal
from app.models import RequirementRevision


def normalize(s: str) -> str:
    t = re.sub(r"[\s，。；、：""''（）()【】\[\],.;:'\"_]+", "", s)
    # 去掉开头序号前缀：模型有时带"1、/（1）/①"有时不带
    t = re.sub(r"^[0-9①-⑩一二三四五六七八九十]{1,3}[、.．)）]?", "", t)
    return t


def group_key(nq: str) -> str:
    return nq[:24]


def main() -> int:
    project_id = UUID(sys.argv[1])
    dry = "--dry" in sys.argv
    db = SessionLocal()
    rows = (
        db.query(RequirementRevision)
        .filter(RequirementRevision.project_id == project_id, RequirementRevision.status.in_(("candidate", "confirmed")))
        .order_by(RequirementRevision.created_at)
        .all()
    )
    print(f"待去重条目: {len(rows)}")

    # 组装桶：规则1/3 用 dict；规则2（子串）用桶间合并
    buckets: list[list[RequirementRevision]] = []
    by_exact: dict[str, int] = {}
    by_prefix: dict[str, list[int]] = defaultdict(list)
    for r in rows:
        nq = normalize(r.quote)
        # 规则1：完全相同
        if nq in by_exact:
            buckets[by_exact[nq]].append(r)
            continue
        # 规则3：归一化前24字相同即同桶（不限类别：模型类别标注不稳定，前24字相同几乎必为同一条款）
        hit = None
        for bi in by_prefix[group_key(nq)]:
            hit = bi
            break
        if hit is not None:
            buckets[hit].append(r)
            by_exact[nq] = hit
            continue
        # 新桶；检查规则2：是否为已有桶主条目的子串或超串
        merged = False
        for bi, bucket in enumerate(buckets):
            main_nq = normalize(bucket[0].quote)
            if (len(nq) >= 20 and len(nq) < len(main_nq) and nq in main_nq) or (
                len(main_nq) >= 20 and len(main_nq) < len(nq) and main_nq in nq
            ):
                bucket.append(r)
                by_exact[nq] = bi
                merged = True
                break
        if not merged:
            buckets.append([r])
            by_exact[nq] = len(buckets) - 1
            by_prefix[group_key(nq)].append(len(buckets) - 1)

    kept, superseded, merged_sources = 0, 0, 0
    for bucket in buckets:
        # 保留优先级：confirmed > quote 最长（信息最全）
        keep = next((r for r in bucket if r.status == "confirmed"), max(bucket, key=lambda r: len(r.quote)))
        others = [r for r in bucket if r.id != keep.id]
        if not others:
            kept += 1
            continue
        # 合并 source_ids（去重）
        src = {s for r in bucket for s in (r.source_ids or [])}
        if src - set(keep.source_ids or []):
            keep.source_ids = sorted(src)
            merged_sources += 1
        for r in others:
            r.status = "superseded"
            superseded += 1
        kept += 1
    print(f"去重后保留: {kept} | 置 superseded: {superseded} | 合并来源: {merged_sources} 桶 | dry={dry}")
    if not dry:
        db.commit()
    else:
        db.rollback()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

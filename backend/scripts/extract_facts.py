"""D4/D17 事实抽取：页块 → 滑窗 → LLM 结构化抽取 → 规则法规模/范围补全 → 候选事实落库。

D17 新增（通用机制）：
- 规模类事实（治理河长/疏浚/新建堤防/基础加固/护岸）按“总量 + 分段”解析，
  conditions 记 total/segment/segment_name；
- 服务阶段 scope（service_stage_scope）、合同范围（contract_scope）、服务期限；
- 分段枚举完整性：声明 N 段但只取到 M 段 → status='gap'，对枚举页 ±1 页定向补抽；
- 总量 vs 分量一致性：冲突事实 status='conflict'，保留双值双来源，不凑平。

用法（在 backend 目录）：
  BIDPOC_DATABASE_URL=... .venv/Scripts/python -u scripts/extract_facts.py <project_id>
  # 只对指定页做 LLM 抽取（规则法仍扫描全文）：--focus-pages 9,10,14
  # 只跑规则法（不调 LLM，用于离线/回归）：--rules-only
"""
import argparse
import json
import re
import sys
from pathlib import Path
from uuid import UUID, uuid4

sys.path.insert(0, ".")

from app.db import SessionLocal, _ensure_columns
from app.llm import AnthropicCompatClient
from app.models import Document, DocumentVersion, FactRevision, SourceBlock
from app.services import consistency_rules
from app.services import fact_completeness as fc

WINDOW = 7000
OVERLAP = 400
STATS_PATH = Path("D:/Glow/Projects/Temp/bidding-poc/extract_facts_stats.json")

# key -> (默认描述对象, value_type, 单位提示)
FACT_META = {
    "bid_deadline": ("投标截止时间", "date"),
    "service_duration": ("服务期限（工期）", "duration"),
    "bid_validity": ("投标有效期", "duration"),
    "bid_bond_amount": ("投标保证金", "decimal"),
    "tender_no": ("项目/招标编号", "text"),
    "quality_standard": ("质量标准", "text"),
    "project_scale": ("工程规模", "text"),
    # D17：合同范围 / 规模指标
    "service_stage_scope": ("服务阶段（合同范围）", "text"),
    "contract_scope": ("合同工作范围", "text"),
    "river_length": ("治理河长", "decimal"),
    "dredging_length": ("疏浚平整河道", "decimal"),
    "embankment_length": ("新建堤防", "decimal"),
    "foundation_reinforcement": ("基础加固", "decimal"),
    "bank_protection": ("护岸", "decimal"),
    "scale_gap": ("规模分段缺口", "text"),
}

CONDITION_KEYS = (
    "start_event",
    "stage",
    "condition",
    "frequency",
    "vertical_datum",
    "station",
    "total",
    "segment",
    "segment_name",
    "declared_segments",
    "metric_key",
    "detail",
)

PROMPT = """你是水利工程设计招标文件的事实抽取器。只依据给定文本抽取，逐字摘录原文，不得编造、不得改写数字。

只抽取以下关键事实（key 必须用给定值）：
- bid_deadline：投标截止时间（value_type=date，value 保留原文日期写法）
- service_duration：工期/服务期限（value_type=duration，value 只写数字，unit 写天/日历天/月）
- bid_validity：投标有效期（value_type=duration，value 只写数字，unit 写天/日历天/月）
- bid_bond_amount：投标保证金金额（value_type=decimal，value 只写数字，unit 写元/万元）
- tender_no：项目编号或招标编号（value_type=text，value 逐字抄编号）
- quality_standard：质量标准（value_type=text）
- project_scale：工程规模（value_type=text，如库容、治理长度等）
- service_stage_scope：招标范围中的服务阶段（value_type=text，如“实施阶段的勘察设计”）
- contract_scope：招标范围/服务内容的工作范围原文（value_type=text）

每条输出一个对象：
{"key": "...", "object_label": "该事实的对象（如 勘察设计服务期限）",
 "value_type": "...", "value": "值（数字/日期/文本）", "unit": "单位或null",
 "quote": "原文逐字摘录（≤150字，必须来自给定文本，数字与单位不得改动）",
 "conditions": {"start_event":null,"stage":null,"condition":null,"frequency":null,"vertical_datum":null,"station":null}}

规则：
- value 与 unit 必须分开；金额只写数字（如 50000），单位写"元"；期限只写数字（如 30），单位写"日历天"。
- 期限必须尽量从原文找出起算条件，填到 conditions.start_event；找不到就留 null，不要猜。
- 同一事实只抽一次；没有的事实不要输出；不要输出 key 以外的条目。
- 服务阶段必须逐字来自“招标范围/服务期限”条款，不得把行业全过程阶段写成项目范围。
- 只输出 JSON 数组，不要其他文字。找不到任何事实时输出 []。"""


def normalize(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def make_windows(blocks: list, doc_title: str) -> list[dict]:
    windows, cur, cur_pages, size = [], [], [], 0
    for b in blocks:
        page_text = f"【{doc_title} 第{b.page_no}页】\n{b.text}"
        cur.append(page_text)
        cur_pages.append(b.page_no)
        size += len(page_text)
        if size >= WINDOW:
            windows.append({"pages": cur_pages, "text": "\n".join(cur)})
            tail = cur[-1] if len(cur) > 1 else ""
            cur, cur_pages, size = [tail], [cur_pages[-1]], len(tail)
    if cur and (not windows or len(cur) > 1):
        windows.append({"pages": cur_pages, "text": "\n".join(cur)})
    return windows


def extract_window(client, text: str, wi: int = 0) -> list[dict]:
    r = client.chat(
        system=PROMPT,
        messages=[{"role": "user", "content": f"招标文件节选：\n\n{text}"}],
        max_tokens=4096,
        thinking=False,  # 结构化抽取必须关思考，否则输出额度被 thinking 吃光
    )
    out = r.text.strip()
    m = re.search(r"\[.*\]", out, re.S)
    if not m:
        print(f"    [窗{wi}] 无JSON数组 | 正文{len(out)}字 thinking{len(r.thinking)}字 out_tokens={r.output_tokens}")
        if out:
            print(f"    正文头100字: {out[:100]}")
        return []
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError as e:
        print(f"    [窗{wi}] JSON解析失败({e}) | 正文{len(out)}字 | 尾50字: ...{out[-50:]}")
        return []


def split_number_unit(value: str, unit: str | None) -> tuple[str, str | None]:
    """把模型偶尔写在一起的“30日历天”拆成 30 + 日历天；只做拆分，不改数字。"""
    m = re.match(r"^\s*([-+]?\d[\d,]*(?:\.\d+)?)\s*(\D.*)?$", value or "")
    if not m:
        return value, unit
    num = m.group(1)
    suffix = (m.group(2) or "").strip()
    return num, (unit or suffix or None)


def norm_conditions(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for k in CONDITION_KEYS:
        value = raw.get(k)
        if value in (None, ""):
            out[k] = None
        elif isinstance(value, (bool, int, float, list, dict)):
            out[k] = value
        else:
            out[k] = str(value).strip()
    return out


def load_blocks(db, project_id: UUID):
    """role=tender 的最新版本，按 sha256 去重；返回 [(doc, version, blocks)]。"""
    docs = (
        db.query(Document)
        .filter(Document.project_id == project_id, Document.role == "tender")
        .order_by(Document.created_at)
        .all()
    )
    picked, seen_sha = [], set()
    for doc in docs:
        version = (
            db.query(DocumentVersion)
            .filter(DocumentVersion.document_id == doc.id)
            .order_by(DocumentVersion.revision.desc())
            .first()
        )
        if version is None:
            continue
        if version.sha256 in seen_sha:
            print(f"  跳过重复文件（sha256 相同）：{doc.title} v{version.revision}")
            continue
        seen_sha.add(version.sha256)
        blocks = (
            db.query(SourceBlock)
            .filter(
                SourceBlock.document_version_id == version.id,
                SourceBlock.block_type == "page",
            )
            .order_by(SourceBlock.page_no)
            .all()
        )
        if blocks:
            picked.append((doc, version, blocks))
    return picked


def _dedup_token(key, value, unit, conditions) -> tuple:
    conditions = conditions or {}
    return (
        str(key),
        normalize(str(value or "")),
        str(unit or ""),
        str(conditions.get("segment") or ""),
        "1" if conditions.get("total") else "0",
    )


def _existing_tokens(db, project_id: UUID) -> set:
    rows = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed", "conflict", "gap")),
        )
        .all()
    )
    return {_dedup_token(r.key, r.value, r.unit, r.conditions) for r in rows}


def _locate_source(blocks: list, quote: str):
    """把 quote 回链到页块；优先单页，其次相邻两页（跨页条目）。返回 (page_no, [blocks])。"""
    qn = normalize(quote)
    if not qn:
        return None, []
    for index, block in enumerate(blocks):
        if qn in normalize(block.text):
            # 跨页条目：命中页自动附加下一页
            extra = fc.cross_page_append(blocks, block)
            return block.page_no, extra
    for index in range(len(blocks) - 1):
        combined = normalize((blocks[index].text or "") + "\n" + (blocks[index + 1].text or ""))
        if qn in combined:
            return blocks[index].page_no, [blocks[index], blocks[index + 1]]
    return None, []


def _add_fact(
    db,
    *,
    tenant_id,
    project_id,
    token_set,
    stats,
    key,
    object_label,
    value_type,
    value,
    unit,
    quote,
    conditions,
    source_ids,
    page_no,
    status="candidate",
):
    token = _dedup_token(key, value, unit, conditions)
    if token in token_set:
        stats["duplicates"] += 1
        return None
    token_set.add(token)
    fact = FactRevision(
        logical_id=uuid4(),
        revision=1,
        tenant_id=tenant_id,
        project_id=project_id,
        scope_type="project_common",
        lot_id=None,
        key=key,
        object_label=object_label,
        value_type=value_type,
        value=value,
        unit=unit,
        quote=quote,
        conditions=conditions,
        claim_type="source_fact",
        source_ids=[str(x) for x in source_ids],
        status=status,
    )
    db.add(fact)
    stats["valid"] += 1
    stats["by_key"][key] = stats["by_key"].get(key, 0) + 1
    stats["facts"].append(
        {
            "key": key,
            "object_label": object_label,
            "value": value,
            "unit": unit,
            "page": page_no,
            "status": status,
            "conditions": conditions,
            "quote": quote,
            "source_ids": [str(x) for x in source_ids],
        }
    )
    return fact


def _full_text(blocks: list) -> str:
    return "\n".join(b.text or "" for b in blocks)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("project_id")
    parser.add_argument("--focus-pages", default="", help="只对这些页做 LLM 抽取，如 9,10,14")
    parser.add_argument("--rules-only", action="store_true", help="只跑规则法，不调 LLM")
    args = parser.parse_args()
    project_id = UUID(args.project_id)
    # D17：确保旧库的 fact_revisions.status CHECK 已含 conflict/gap（幂等）
    _ensure_columns()
    db = SessionLocal()
    docs = load_blocks(db, project_id)
    if not docs:
        print(f"project={project_id} 没有 role=tender 的页块，先上传并解析招标文件")
        return 1

    all_blocks = [b for _, _, blocks in docs for b in blocks]
    tenant_id = all_blocks[0].tenant_id
    print(f"project={project_id} 文档={len(docs)} 页块={len(all_blocks)}")
    for doc, version, blocks in docs:
        print(f"  - {doc.title} v{version.revision} sha={version.sha256[:12]} 块={len(blocks)}")

    focus_pages = {
        int(value) for value in re.findall(r"\d+", args.focus_pages or "")
    }
    client = None if args.rules_only else AnthropicCompatClient()
    page_norm = {b.id: normalize(b.text) for b in all_blocks}
    by_page = {}
    for b in all_blocks:
        by_page.setdefault((str(b.document_version_id), b.page_no), []).append(b)

    existing = _existing_tokens(db, project_id)
    stats = {
        "project_id": str(project_id),
        "documents": [
            {"title": d.title, "version_id": str(v.id), "revision": v.revision, "sha256": v.sha256}
            for d, v, _ in docs
        ],
        "blocks": len(all_blocks),
        "windows": 0,
        "total": 0,
        "valid": 0,
        "suspicious": 0,
        "duplicates": 0,
        "by_key": {},
        "suspicious_items": [],
        "facts": [],
        "rules_only": bool(args.rules_only),
        "focus_pages": sorted(focus_pages),
        "gaps": [],
        "reextract": [],
        "consistency": [],
        "scope": {},
    }

    # ---- 1. LLM 滑窗抽取 ----
    wi = 0
    if client is not None:
        for doc, version, blocks in docs:
            windows = make_windows(blocks, doc.title)
            stats["windows"] += len(windows)
            print(f"  {doc.title}: 窗口={len(windows)}")
            for win in windows:
                wi += 1
                if focus_pages and not (set(win["pages"]) & focus_pages):
                    continue
                items = extract_window(client, win["text"], wi)
                for it in items:
                    stats["total"] += 1
                    key = str(it.get("key") or "").strip()
                    if key not in FACT_META:
                        stats["suspicious"] += 1
                        stats["suspicious_items"].append(
                            {"window": wi, "key": key, "reason": "unknown_key", "quote": str(it.get("quote") or "")[:80]}
                        )
                        continue
                    quote = str(it.get("quote") or "").strip()
                    qn = normalize(quote)
                    hit = next(
                        (b for b in blocks if qn and (b.id in page_norm and qn in page_norm[b.id])),
                        None,
                    )
                    if hit is None:
                        stats["suspicious"] += 1
                        stats["suspicious_items"].append(
                            {"window": wi, "key": key, "reason": "quote_not_found", "quote": quote[:80]}
                        )
                        continue

                    label_default, value_type = FACT_META[key]
                    object_label = str(it.get("object_label") or label_default).strip()[:200]
                    value = it.get("value")
                    value = None if value in (None, "") else str(value).strip()
                    unit = it.get("unit")
                    unit = None if unit in (None, "") else str(unit).strip()[:50]
                    if value is not None and value_type in ("decimal", "integer", "duration"):
                        value, unit = split_number_unit(value, unit)
                    if value_type in ("text", "date"):
                        unit = None
                    conditions = norm_conditions(it.get("conditions"))
                    src_blocks = fc.cross_page_append(blocks, hit)
                    _add_fact(
                        db,
                        tenant_id=tenant_id,
                        project_id=project_id,
                        token_set=existing,
                        stats=stats,
                        key=key,
                        object_label=object_label,
                        value_type=value_type,
                        value=value,
                        unit=unit,
                        quote=quote,
                        conditions=conditions,
                        source_ids=[b.id for b in src_blocks],
                        page_no=hit.page_no,
                    )
                db.commit()
                print(f"  窗{wi}/{stats['windows']}: 抽取{len(items)}条（累计有效{stats['valid']}，可疑{stats['suspicious']}，重复{stats['duplicates']}）")

    # ---- 2. 规则法补全：规模总量/分段 + 服务阶段/期限（全文扫描，不依赖页码） ----
    for doc, version, blocks in docs:
        full_text = _full_text(blocks)
        candidates = fc.extract_scale_facts_from_document(full_text)
        candidates.extend(fc.extract_scope_facts_from_document(full_text))
        for item in candidates:
            page_no, src_blocks = _locate_source(blocks, item.get("quote") or "")
            if not src_blocks:
                stats["suspicious"] += 1
                stats["suspicious_items"].append(
                    {
                        "window": "rules",
                        "key": item.get("key"),
                        "reason": "quote_not_located",
                        "quote": str(item.get("quote") or "")[:80],
                    }
                )
                continue
            _add_fact(
                db,
                tenant_id=tenant_id,
                project_id=project_id,
                token_set=existing,
                stats=stats,
                key=item["key"],
                object_label=item["object_label"],
                value_type=item["value_type"],
                value=item["value"],
                unit=item["unit"],
                quote=item["quote"],
                conditions=item.get("conditions") or {},
                source_ids=[b.id for b in src_blocks],
                page_no=page_no,
            )
        db.commit()

    # ---- 3. 分段枚举完整性：缺口 → 枚举页 ±1 页定向补抽 ----
    fact_rows = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed", "conflict", "gap")),
        )
        .all()
    )
    fact_dicts = [
        {
            "id": str(row.id),
            "key": row.key,
            "object_label": row.object_label,
            "value": row.value,
            "unit": row.unit,
            "conditions": row.conditions or {},
            "source_ids": row.source_ids or [],
            "status": row.status,
        }
        for row in fact_rows
    ]
    for doc, version, blocks in docs:
        full_text = _full_text(blocks)
        gaps = fc.check_segment_completeness(fact_dicts, full_text)
        stats["gaps"].extend(gaps)
        for gap in gaps:
            declaration = fc.find_declared_segments(full_text)
            if declaration is None:
                continue
            # 枚举声明所在页
            decl_page, decl_blocks = _locate_source(blocks, declaration["declaration_quote"])
            anchor = decl_blocks[0].page_no if decl_blocks else (blocks[0].page_no if blocks else 1)
            page_text, page_blocks = fc.adjacent_pages_corpus(blocks, anchor, span=1)
            existing_summary = [
                {
                    "key": row["key"],
                    "segment": (row.get("conditions") or {}).get("segment"),
                    "value": row.get("value"),
                    "unit": row.get("unit"),
                }
                for row in fact_dicts
                if (row.get("conditions") or {}).get("segment") not in (None, "")
            ]
            outcome = {"items": [], "error": "rules_only"} if client is None else fc.targeted_reextract(
                client, page_text, gap, existing_summary, declared=declaration["declared"]
            )
            stats["reextract"].append(
                {
                    "key": gap["key"],
                    "missing_segments": gap["missing_segments"],
                    "anchor_page": anchor,
                    "items": outcome.get("items") or [],
                    "error": outcome.get("error"),
                }
            )
            for item in outcome.get("items") or []:
                _, src_blocks = _locate_source(blocks, item.get("quote") or "")
                if not src_blocks:
                    continue
                label = next((label for key, label, _ in fc.SCALE_METRICS if key == item["key"]), item["key"])
                _add_fact(
                    db,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    token_set=existing,
                    stats=stats,
                    key=item["key"],
                    object_label=f"{label}（第{item['segment']}段）",
                    value_type="decimal",
                    value=item["value"],
                    unit=item.get("unit"),
                    quote=item["quote"],
                    conditions={
                        "total": False,
                        "segment": str(item["segment"]),
                        "declared_segments": declaration["declared"],
                    },
                    source_ids=[b.id for b in src_blocks],
                    page_no=src_blocks[0].page_no,
                )
            db.commit()
            # 复检：补到则不建 gap；补不到保留 gap 事实并写明已检索相邻页
            refreshed = [
                {
                    "key": row.key,
                    "conditions": row.conditions or {},
                }
                for row in db.query(FactRevision)
                .filter(
                    FactRevision.project_id == project_id,
                    FactRevision.status.in_(("candidate", "confirmed", "conflict")),
                )
                .all()
            ]
            remaining = fc.check_segment_completeness(refreshed, full_text)
            unresolved = next((g for g in remaining if g["key"] == gap["key"]), None)
            if unresolved:
                _add_fact(
                    db,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    token_set=existing,
                    stats=stats,
                    key="scale_gap",
                    object_label=gap["object_label"],
                    value_type="text",
                    value=None,
                    unit=None,
                    quote=gap.get("source_quote"),
                    conditions={
                        "metric_key": gap["key"],
                        "declared_segments": gap["declared_segments"],
                        "found_segments": unresolved["found_segments"],
                        "missing_segments": unresolved["missing_segments"],
                        "detail": unresolved["detail"] + "已检索相邻页未取得。",
                    },
                    source_ids=[],
                    page_no=anchor,
                    status="gap",
                )
                db.commit()

    # ---- 4. 数值一致性：总量 vs 分量；冲突写回事实状态 ----
    fact_rows = (
        db.query(FactRevision)
        .filter(
            FactRevision.project_id == project_id,
            FactRevision.status.in_(("candidate", "confirmed", "conflict")),
        )
        .all()
    )
    results = consistency_rules.check_numeric_consistency(fact_rows)
    consistency_rules.apply_results_to_facts(fact_rows, results)
    stats["consistency"] = results
    db.commit()

    scope_row = next(
        (row for row in fact_rows if row.key in ("service_stage_scope", "service_stage")), None
    )
    if scope_row:
        stats["scope"] = {
            "stage": scope_row.value,
            "fact_id": str(scope_row.id),
            "status": scope_row.status,
            "page": stats["facts"][-1].get("page") if stats["facts"] else None,
        }

    STATS_PATH.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if STATS_PATH.exists():
        try:
            merged = json.loads(STATS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            merged = {}
    merged[str(project_id)] = stats
    STATS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 5. 打印事实表（便于人工抽查回链） ----
    print("=" * 80)
    print(f"事实表（project={project_id}，共 {len(stats['facts'])} 条本轮入库）")
    for item in stats["facts"]:
        unit = item.get("unit") or ""
        cond = item.get("conditions") or {}
        segment = cond.get("segment")
        total = "总" if cond.get("total") else (f"第{segment}段" if segment else "")
        print(
            f"  {item['key']:<24} {str(item.get('value') or ''):>10}{unit:<4} "
            f"{item.get('status'):<10} {total:<6} p{item.get('page')} | {item.get('object_label')}"
        )
    print("=" * 80)
    print("一致性检查：")
    for item in results:
        print(
            f"  [{item['status']:<10}] {item['object_label']}：总量 {item['total']['value']}{item['unit']} "
            f"vs 分段合计 {item['sum']}{item['unit']}，差 {item['diff']}（{item['relative_diff'] * 100:.2f}%）"
        )
    if stats["gaps"]:
        print("分段完整性缺口：", json.dumps(stats["gaps"], ensure_ascii=False))
    print(json.dumps({k: v for k, v in stats.items() if k not in ("suspicious_items", "facts")}, ensure_ascii=False))
    if stats["suspicious_items"]:
        print("suspicious 前5条:", json.dumps(stats["suspicious_items"][:5], ensure_ascii=False))
    print(f"统计已写入 {STATS_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

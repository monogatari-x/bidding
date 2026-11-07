"""D3 要求抽取：页块 → 滑窗 → LLM 结构化抽取 → 候选要求落库（candidate）。

防幻觉自检：每条 quote 归一化后必须在某页块文本中出现，否则标 suspicious（不入库 counted separately）。
用法：
  cd backend && .venv/Scripts/python scripts/extract_requirements.py <project_id> [window_chars]
"""
import json
import re
import sys
from uuid import UUID, uuid4

sys.path.insert(0, ".")

from app.config import settings
from app.db import SessionLocal
from app.llm import AnthropicCompatClient
from app.models import Project, RequirementRevision, SourceBlock

WINDOW = 7000
OVERLAP = 400

PROMPT = """你是水利工程设计招标文件的要求抽取器。只依据给定文本抽取，逐字摘录原文，不得编造、不得改写数字。

抽取以下类别的独立要求条目：
- eligibility 资格条件（资质、业绩、人员、财务等准入门槛）
- rejection 否决/废标条款（不满足即否决投标）
- scoring 评分项（评标办法中的得分项与分值）
- service 服务范围与技术要求
- deliverable 成果与交付要求
- schedule 进度/工期/服务期限要求
- format 投标文件格式要求（密封、份数、页数、字体、暗标、签章等）
- personnel 人员配置要求
- other 其他实质性要求

每条输出一个对象：
{"category": "...", "quote": "原文逐字摘录（≤150字，必须来自给定文本，数字/单位不得改动）",
 "page": 页号整数, "mandatory": true/false（是否硬性/实质性要求）,
 "is_disqualifying": true/false（不满足是否导致否决/废标）,
 "score": 分值数字字符串或null（仅评分项）, "note": "一句话说明（可空）"}

规则：同一要求只抽一次；评分办法表格逐项抽取（每项一条，带分值）；只输出 JSON 数组，不要其他文字。"""


def normalize(s: str) -> str:
    return re.sub(r"\s+", "", s)


def make_windows(blocks: list) -> list[dict]:
    """页块拼成滑窗，窗口内保留页号标记。"""
    windows, cur, cur_pages, size = [], [], [], 0
    for b in blocks:
        page_text = f"【第{b.page_no}页】\n{b.text}"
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
        max_tokens=16384,
        thinking=False,  # 抽取任务无需长思考；thinking 会吃光输出额度
    )
    out = r.text.strip()
    m = re.search(r"\[.*\]", out, re.S)
    if not m:
        print(f"    [窗{wi}] 无JSON数组 | stop原因=正文{len(out)}字 thinking{len(r.thinking)}字 out_tokens={r.output_tokens}")
        if out:
            print(f"    正文头100字: {out[:100]}")
        return []
    try:
        data = json.loads(m.group(0))
        return data if isinstance(data, list) else []
    except json.JSONDecodeError as e:
        print(f"    [窗{wi}] JSON解析失败({e}) | 正文{len(out)}字 | 尾50字: ...{out[-50:]}")
        return []


def main() -> int:
    project_id = UUID(sys.argv[1])
    window_chars = int(sys.argv[2]) if len(sys.argv) > 2 else WINDOW
    db = SessionLocal()
    from app.models import Document, DocumentVersion

    blocks = (
        db.query(SourceBlock)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .filter(Document.project_id == project_id)
        .order_by(SourceBlock.page_no)
        .all()
    )
    print(f"project={project_id} 页块={len(blocks)}")
    windows = make_windows(blocks)
    print(f"窗口={len(windows)}（每窗≈{window_chars}字）")

    client = AnthropicCompatClient()
    all_page_norm = {b.page_no: normalize(b.text) for b in blocks}  # 全档页映射：quote 允许跨窗/页偏移
    stats = {"total": 0, "valid": 0, "suspicious": 0, "by_cat": {}, "suspicious_items": []}
    for wi, win in enumerate(windows, 1):
        items = extract_window(client, win["text"], wi)
        page_norm = all_page_norm
        for it in items:
            stats["total"] += 1
            quote = (it.get("quote") or "").strip()
            qn = normalize(quote)
            hit_page = None
            for pno, ptext in page_norm.items():
                if qn and qn in ptext:
                    hit_page = pno
                    break
            if hit_page is None:
                stats["suspicious"] += 1
                stats["suspicious_items"].append({"window": wi, "quote": quote[:80], "claimed_page": it.get("page")})
                continue
            # source_ids：claim 页 + 前后页（quote 跨页容错）
            src_ids = [b.id for b in blocks if b.page_no in (hit_page, hit_page + 1)]
            req = RequirementRevision(
                logical_id=uuid4(),
                revision=1,
                tenant_id=blocks[0].tenant_id,
                project_id=project_id,
                category=it.get("category") if it.get("category") in (
                    "eligibility", "rejection", "scoring", "service", "deliverable",
                    "schedule", "format", "personnel", "other") else "other",
                quote=quote[:2000],
                interpretation=(it.get("note") or "")[:500] or None,
                mandatory=bool(it.get("mandatory")),
                is_disqualifying=bool(it.get("is_disqualifying")),
                score=str(it["score"])[:20] if it.get("score") is not None else None,
                source_ids=[str(s) for s in src_ids],
                status="candidate",
            )
            db.add(req)
            stats["valid"] += 1
            stats["by_cat"][req.category] = stats["by_cat"].get(req.category, 0) + 1
        db.commit()
        print(f"  窗{wi}/{len(windows)}: 抽取{len(items)}条（累计有效{stats['valid']}，可疑{stats['suspicious']}）")
    print(json.dumps({k: v for k, v in stats.items() if k != "suspicious_items"}, ensure_ascii=False))
    if stats["suspicious_items"]:
        print("suspicious 前5条:", json.dumps(stats["suspicious_items"][:5], ensure_ascii=False))
    open(f"D:/Glow/Projects/Temp/bidding-poc/extract_{project_id}_stats.json", "w", encoding="utf-8").write(
        json.dumps(stats, ensure_ascii=False, indent=2, default=str)
    )
    return 0


def r_in(client) -> str:
    return ""


if __name__ == "__main__":
    raise SystemExit(main())

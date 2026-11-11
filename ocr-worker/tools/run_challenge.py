"""把挑战集提交到 ocr-worker，收集结果并产出复核包。

用法：
    python tools/run_challenge.py --base http://127.0.0.1:8100 --challenge work/challenge/manifest.json \
        --upload-dir work/challenge/pdfs --out work/challenge/results [--mode structured]

流程：
    1. 按 pdf 分组提交任务（上传 PDF 原件，指定页号集合）
    2. 轮询至终态，拉取每页结果 JSON 与裁图
    3. 汇总报告：逐页耗时、char_count、review_flags、缓存命中
    4. 复核包：每 case 生成 report.md（页图路径 + markdown/表格/公式 + 待核清单），
       供人工对照原页图核对（原页视觉结论须由人或可读图模型给出）
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections import defaultdict
from pathlib import Path

import httpx


def wait_terminal(client, job_id, timeout=1800):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r = client.get(f"/v1/jobs/{job_id}")
        r.raise_for_status()
        record = r.json()
        if record["state"] in ("completed", "partial", "failed", "cancelled"):
            return record
        time.sleep(1.0)
    raise TimeoutError(f"job {job_id} not terminal in {timeout}s")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8100")
    ap.add_argument("--token", default="")
    ap.add_argument("--challenge", required=True)
    ap.add_argument("--upload-dir", required=True, help="PDF 原件所在目录（与 manifest 的 pdf 字段文件名对应）")
    ap.add_argument("--out", required=True)
    ap.add_argument("--mode", default="structured")
    args = ap.parse_args()

    challenge = json.loads(Path(args.challenge).read_text(encoding="utf-8"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    upload_dir = Path(args.upload_dir)

    headers = {"Authorization": f"Bearer {args.token}"} if args.token else {}
    base = args.base.rstrip("/")

    by_pdf = defaultdict(list)
    for case in challenge["cases"]:
        by_pdf[case["pdf"]].append(case)

    summary = {"mode": args.mode, "jobs": [], "cases": []}
    with httpx.Client(base_url=base, headers=headers, timeout=120) as client:
        for pdf_name, cases in by_pdf.items():
            pdf_path = upload_dir / Path(pdf_name).name
            pages = sorted({p for c in cases for p in [pp["page"] for pp in c["pages"]]})
            print(f"[SUBMIT] {pdf_path.name} pages={pages}")
            with pdf_path.open("rb") as f:
                r = client.post("/v1/jobs",
                                files={"file": (pdf_path.name, f, "application/pdf")},
                                data={"mode": args.mode, "pages": ",".join(map(str, pages))})
            r.raise_for_status()
            job_id = r.json()["job_id"]
            record = wait_terminal(client, job_id)
            result = client.get(f"/v1/jobs/{job_id}/result").json()
            summary["jobs"].append({"pdf": pdf_name, "job_id": job_id, "state": record["state"],
                                    "progress": record["progress"], "error": record.get("error")})
            (out / f"job-{job_id}.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

            for case in cases:
                lines = [f"# case {case['id']}（{case.get('category')}）",
                         f"- pdf: `{Path(pdf_name).name}` sha256={case['pdf_sha256'][:16]}…",
                         f"- job: {job_id} state={record['state']}",
                         f"- 期望: {case.get('expect', '')}", ""]
                for pg in case["pages"]:
                    page = result["pages"].get(str(pg["page"]))
                    if page is None:
                        lines += [f"## 第{pg['page']}页：无结果", ""]
                        continue
                    lines.append(f"## 第{pg['page']}页（{page['elapsed_ms']}ms, cache_hit={page['cache_hit']}, {page['char_count']}字）")
                    # 原页图复制进本目录，md 预览可直接渲染
                    src_img = Path(args.challenge).parent / pg["image"]
                    if src_img.is_file():
                        shutil.copy2(src_img, out / pg["image"])
                    lines.append(f"![原页图 {pg['image']}]({pg['image']})")
                    for flag in page.get("review_flags") or []:
                        lines.append(f"- ⚠ 待核: {flag}")
                    for b in page.get("blocks") or []:
                        if b.get("crop_ref"):
                            lines.append(f"![裁图 {b['type']} {b['block_id']}]({b['crop_ref']})")
                    md_text = page.get("markdown") or ""
                    if md_text:
                        # 直接嵌入（所见即所得渲染），源码放折叠区供核对原始字节
                        lines += ["", "### 页面内容（渲染）", "", md_text, "",
                                  "<details><summary>markdown 源码（核对原始输出用）</summary>",
                                  "", "```markdown", md_text, "```", "", "</details>", ""]
                    blocks_by_ref = {b.get("table_ref"): b for b in page.get("blocks") or [] if b.get("table_ref")}
                    for ref, html in (page.get("html_tables") or {}).items():
                        # 清洗过的 HTML 直接内嵌（预览原生渲染表格），不再放代码围栏
                        lines += ["", f"### 表格 {ref}", "", html, ""]
                        cells = (blocks_by_ref.get(ref) or {}).get("cells") or []
                        empty_rows = {}
                        for c in cells:
                            if not str(c.get("text") or "").strip():
                                empty_rows.setdefault(c.get("row"), 0)
                                empty_rows[c.get("row")] += 1
                        if empty_rows:
                            detail = ", ".join(f"第{r}行×{n}格" for r, n in sorted(empty_rows.items(), key=lambda x: int(x[0])))
                            lines.append(f"- ⚠ 本表有 {sum(empty_rows.values())} 个空单元格（{detail}）——对照原页图判定是原表空格还是提取丢失")
                    if page.get("formulas"):
                        lines += ["", "### 公式 LaTeX", ""] + [f"- `{f_}`" for f_ in page["formulas"]]
                    lines.append("")
                report_path = out / f"case-{case['id']}.md"
                report_path.write_text("\n".join(lines), encoding="utf-8")
                # 拉取裁图到 out/artifacts/（复核包自包含）
                for pg in case["pages"]:
                    page = result["pages"].get(str(pg["page"]))
                    for b in (page or {}).get("blocks") or []:
                        if b.get("crop_ref"):
                            dst = out / b["crop_ref"]
                            if not dst.exists():
                                art = client.get(f"/v1/jobs/{job_id}/artifacts/{Path(b['crop_ref']).name}")
                                if art.status_code == 200:
                                    dst.parent.mkdir(parents=True, exist_ok=True)
                                    dst.write_bytes(art.content)
                summary["cases"].append({"case": case["id"], "report": report_path.name,
                                         "job_state": record["state"]})
                print(f"[CASE] {case['id']} -> {report_path.name}")

    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"summary -> {out / 'summary.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

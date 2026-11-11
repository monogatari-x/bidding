"""从挑战清单渲染页面图片并生成带 hash 的挑战集 manifest。

用法：
    python tools/select_challenge.py --manifest tools/challenge_manifest.json --out work/challenge

manifest 格式（cases[].pdf 相对仓库根）：
    {"cases": [{"id": "...", "pdf": "...", "pages": [n...], "category": "...", "expect": "..."}]}

输出：
    out/manifest.json   —— 含 pdf sha256、渲染参数、逐 case 页图相对路径
    out/<caseid>-p<n>.png —— 渲染页图（scale=2，与生产渲染参数一致）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
RENDER_SCALE = 2.0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--manifest", default=str(Path(__file__).parent / "challenge_manifest.json"))
    ap.add_argument("--out", default=str(REPO_ROOT / "work" / "challenge"))
    args = ap.parse_args()

    import pypdfium2 as pdfium

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    sha_cache: dict[str, str] = {}
    rendered: dict[str, dict] = {}
    cases_out = []
    for case in manifest["cases"]:
        pdf_path = REPO_ROOT / case["pdf"]
        if not pdf_path.is_file():
            print(f"[MISS] {case['id']}: {pdf_path}")
            continue
        if case["pdf"] not in sha_cache:
            sha_cache[case["pdf"]] = sha256_file(pdf_path)
        doc = pdfium.PdfDocument(str(pdf_path))
        pages_info = []
        try:
            for page_no in case["pages"]:
                page = doc[page_no - 1]
                png_name = f"{case['id']}-p{page_no}.png"
                bitmap = page.render(scale=RENDER_SCALE)
                bitmap.to_pil().save(out / png_name)
                pages_info.append({"page": page_no, "image": png_name})
            w, h = doc[0].get_size()
        finally:
            doc.close()
        rendered.setdefault(case["pdf"], {"sha256": sha_cache[case["pdf"]], "size_px": [round(w * RENDER_SCALE), round(h * RENDER_SCALE)]})
        cases_out.append({**case, "pdf_sha256": sha_cache[case["pdf"]], "pages": pages_info})
        print(f"[OK] {case['id']}: {len(pages_info)} 页已渲染")

    result = {
        "generated_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
        "render_scale": RENDER_SCALE,
        "pdfs": rendered,
        "cases": cases_out,
    }
    (out / "manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"manifest -> {out / 'manifest.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

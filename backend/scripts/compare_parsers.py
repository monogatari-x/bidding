"""D2 解析器对照：真实难页上跑 pypdf / Docling / PaddleOCR 三方（RAGFlow DeepDoc 走 API 单独出）。

页选择：每文件 4 扫描/空白页 + 4 评分页 + 3 否决页 + 1 普通页。
指标：
- 文字层页：Docling vs pypdf 的字符数比、bigram 重叠率（pypdf 文字层为基准）
- 扫描页：PaddleOCR 提取字符数（无基准，看能否取到文字）
- 耗时
用法：cd backend && .venv-parsers/Scripts/python scripts/compare_parsers.py
"""
import io
import json
import time
from pathlib import Path

import pypdf

ROOT = Path(r"D:/Glow/Projects/bidding/docs/data/中标项目参考")
OUT = Path(r"D:/Glow/Projects/Temp/bidding-poc/parser_compare_local.json")

CASES = [
    {"pdf": ROOT / "2025.11.13 A1 凯运+威远县越溪河防洪治理工程勘察设计" / "凯运+招标文件+威远县越溪河防洪治理工程勘察设计.pdf",
     "label": "weiyuan", "scan": [3, 7, 93, 97], "text": [44, 48, 54, 55, 18, 20, 22, 60]},
    {"pdf": ROOT / "2026.01.14 A1 河南+四川省越西河越西县段防洪治理工程" / "河南+招标文件+四川省越西河越西县段防洪治理工程.pdf",
     "label": "yuexi", "scan": [6, 8, 117, 124], "text": [50, 54, 55, 58, 22, 25, 31, 70]},
]


def bigram_overlap(a: str, b: str) -> float:
    def grams(s):
        s = "".join(s.split())
        return {s[i:i+2] for i in range(len(s)-1)}
    ga, gb = grams(a), grams(b)
    if not ga or not gb:
        return 0.0
    return len(ga & gb) / len(ga | gb)


def pypdf_pages(pdf: Path, pages: list[int]) -> dict[int, str]:
    reader = pypdf.PdfReader(io.BytesIO(pdf.read_bytes()))
    out = {}
    for p in pages:
        try:
            out[p] = (reader.pages[p-1].extract_text() or "").strip()
        except Exception:  # noqa: BLE001
            out[p] = ""
    return out


def render_pages(pdf: Path, pages: list[int], scale=2.0):
    import pypdfium2 as pdfium

    doc = pdfium.PdfDocument(str(pdf))
    for p in pages:
        bmp = doc[p-1].render(scale=scale)
        yield p, bmp.to_pil()


def main() -> int:
    report = {"cases": []}

    # ---- Docling（指定页范围，一次冷加载）----
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    for case in CASES:
        all_pages = case["scan"] + case["text"]
        entry = {"label": case["label"], "pages": all_pages, "parsers": {}}

        t0 = time.time()
        pyp = pypdf_pages(case["pdf"], all_pages)
        entry["parsers"]["pypdf"] = {"seconds": round(time.time()-t0, 1)}

        # Docling 页范围（Docling 结构导出不带可靠页归属，用同页集合的总字符量对比）
        opts = PdfPipelineOptions()
        conv = DocumentConverter(
            format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts, page_ranges=all_pages)}
        )
        t1 = time.time()
        doc_result = conv.convert(case["pdf"])
        entry["parsers"]["docling"] = {"seconds": round(time.time()-t1, 1)}
        md = doc_result.document.export_to_markdown()
        entry["parsers"]["docling"]["markdown_chars"] = len(md)
        entry["pypdf_same_pages_total_chars"] = sum(len(pyp[p]) for p in all_pages)

        # ---- PaddleOCR 只跑扫描页 ----
        from paddleocr import PaddleOCR
        ocr = PaddleOCR(use_doc_orientation_classify=False, use_doc_unwarping=False,
                        use_textline_orientation=False, enable_mkldnn=False)
        t2 = time.time()
        ocr_pages = {}
        for pno, img in render_pages(case["pdf"], case["scan"]):
            import numpy as np
            res = ocr.predict(np.array(img))
            texts = []
            for r in res:
                texts.extend(r.get("rec_texts", []) or [])
            ocr_pages[pno] = "\n".join(texts)
        entry["parsers"]["paddleocr_scan"] = {
            "seconds": round(time.time()-t2, 1),
            "pages": {str(k): {"chars": len(v), "head": v[:80]} for k, v in ocr_pages.items()},
        }

        # ---- 文字层页：pypdf 基准统计 ----
        entry["text_pages"] = {
            str(p): {"chars": len(pyp[p]), "head": pyp[p][:60]} for p in case["text"]
        }
        entry["scan_pages_pypdf_chars"] = {str(p): len(pyp[p]) for p in case["scan"]}
        report["cases"].append(entry)
        print(f"{case['label']}: pypdf {entry['parsers']['pypdf']['seconds']}s | "
              f"docling {entry['parsers']['docling']['seconds']}s (md {entry['parsers']['docling']['markdown_chars']} chars) | "
              f"paddle {entry['parsers']['paddleocr_scan']['seconds']}s")

    OUT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"report -> {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

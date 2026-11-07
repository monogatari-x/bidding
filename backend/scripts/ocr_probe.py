"""PaddleOCR 探针：对合成扫描件跑 OCR，验证链路并输出识别报告（JSON）。

用法：.venv-parsers/Scripts/python scripts/ocr_probe.py [pdf路径]
首次运行会自动下载 PP-OCR 模型（国内源，约几十 MB）。
"""
import json
import sys
import time
from pathlib import Path

PDF = sys.argv[1] if len(sys.argv) > 1 else r"D:/Glow/Projects/Temp/bidding-poc/synthetic-scan.pdf"

# 期望文字（来自 make_scanned_pdf 的原始内容，用于比对）
EXPECTED = [
    ["第三章 评标办法", "30 日历天", "45 天"],
    ["评分标准", "35 分", "10 分", "15 分", "60 分"],
    ["资格要求", "乙级", "2 项"],
]


def main() -> int:
    from paddleocr import PaddleOCR

    t0 = time.time()
    ocr = PaddleOCR(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        enable_mkldnn=False,  # paddle3.4 oneDNN PIR 兼容问题，CPU 走原生算子
    )
    init_seconds = round(time.time() - t0, 1)

    t1 = time.time()
    result = ocr.predict(PDF)
    ocr_seconds = round(time.time() - t1, 1)

    pages_text = []
    for page in result:
        texts = page.get("rec_texts", []) or []
        pages_text.append("\n".join(texts))

    # 关键词命中统计（忽略空格差异）
    def norm(s: str) -> str:
        return s.replace(" ", "").replace("\n", "")

    joined = [norm(p) for p in pages_text]
    hit, miss = [], []
    for i, page_expect in enumerate(EXPECTED):
        for kw in page_expect:
            (hit if (i < len(joined) and norm(kw) in joined[i]) else miss).append(f"p{i+1}:{kw}")

    report = {
        "pdf": PDF,
        "ocr": "paddleocr-PP-OCRv5(默认)",
        "init_seconds": init_seconds,
        "ocr_seconds": ocr_seconds,
        "pages": len(pages_text),
        "chars_per_page": [len(p) for p in pages_text],
        "keywords_hit": hit,
        "keywords_missed": miss,
        "hit_rate": f"{len(hit)}/{len(hit) + len(miss)}",
        "page_texts_preview": [p[:120] for p in pages_text],
    }
    out = Path(r"D:/Glow/Projects/Temp/bidding-poc/ocr_probe_report.json")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("pages", "chars_per_page", "keywords_hit", "keywords_missed", "hit_rate", "init_seconds", "ocr_seconds")}, ensure_ascii=False, indent=1))
    print(f"report -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

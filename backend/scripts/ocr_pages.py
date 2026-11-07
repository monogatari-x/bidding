"""对指定页跑 PaddleOCR（在 .venv-parsers 环境运行，由主服务 subprocess 调用）。

输入：argv[1]=PDF路径 argv[2]=输出JSON路径 argv[3..]=页号列表（1-based）
输出 JSON：{"pages": {"3": {"text": "...", "chars": 237, "error": null}, ...}, "elapsed_seconds": 116.0}
主服务只读输出文件，不解析 stdout（规避 Windows 编码问题）。
"""
import json
import os
import sys
import time
from pathlib import Path


def save_result(path, result):
    path = Path(path)
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
    os.replace(tmp, path)


def main() -> int:
    pdf_path, out_path, pages = sys.argv[1], sys.argv[2], [int(p) for p in sys.argv[3:]]
    result = {"pages": {}, "elapsed_seconds": 0.0}
    t0 = time.time()
    try:
        import numpy as np
        import pypdfium2 as pdfium
        import paddleocr as _pocr
        from paddleocr import PaddleOCR

        result["paddleocr_version"] = _pocr.__version__

        ocr = PaddleOCR(
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            enable_mkldnn=False,  # paddle 3.4 oneDNN PIR 兼容 bug，见 D2 交底
        )
        doc = pdfium.PdfDocument(pdf_path)
        for pno in pages:
            if not (1 <= pno <= len(doc)):
                result["pages"][str(pno)] = {"text": "", "chars": 0, "error": "PAGE_OUT_OF_RANGE"}
                save_result(out_path, result)
                continue
            try:
                img = doc[pno - 1].render(scale=2.0).to_pil()
                res = ocr.predict(np.array(img))
                texts = []
                for r in res:
                    texts.extend(r.get("rec_texts", []) or [])
                text = "\n".join(texts)
                result["pages"][str(pno)] = {"text": text, "chars": len(text), "error": None}
            except Exception as e:  # noqa: BLE001  单页失败不终止
                result["pages"][str(pno)] = {"text": "", "chars": 0, "error": f"{type(e).__name__}: {str(e)[:150]}"}
            save_result(out_path, result)
    except Exception as e:  # noqa: BLE001  初始化失败
        result["init_error"] = f"{type(e).__name__}: {str(e)[:200]}"
    result["elapsed_seconds"] = round(time.time() - t0, 1)
    save_result(out_path, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

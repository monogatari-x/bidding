"""真实样本清单：hash、大小、页数、PDF 文字层检测、DOCX 轻量结构统计。

输出到 docs/data/sample-manifest.json（该目录已被 .gitignore 排除，敏感资料不入库）。
用法：cd backend && .venv/Scripts/python scripts/sample_manifest.py
"""
import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(r"D:/Glow/Projects/bidding/docs/data/中标项目参考")
OUT = Path(r"D:/Glow/Projects/bidding/docs/data/sample-manifest.json")


def sha256_of(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def pdf_stats(p: Path) -> dict:
    import io

    import pypdf

    reader = pypdf.PdfReader(io.BytesIO(p.read_bytes()))
    pages = len(reader.pages)
    text_chars, blank = 0, 0
    sample_pages = []
    for i, page in enumerate(reader.pages, 1):
        try:
            t = (page.extract_text() or "").strip()
        except Exception:  # noqa: BLE001
            t = ""
            blank += 1
            continue
        text_chars += len(t)
        if len(t) < 10:
            blank += 1
        elif len(sample_pages) < 3:
            sample_pages.append({"page": i, "chars": len(t), "head": t[:60]})
    return {"pages": pages, "text_chars": text_chars, "blank_or_scan_pages": blank, "sample_pages": sample_pages}


def docx_stats(p: Path) -> dict:
    with zipfile.ZipFile(p) as z:
        names = z.namelist()
        media = [n for n in names if n.startswith("word/media/")]
        doc = z.read("word/document.xml")
    return {"media_files": len(media), "document_xml_bytes": len(doc)}


def main() -> int:
    manifest = []
    for proj_dir in sorted(ROOT.iterdir()):
        if not proj_dir.is_dir():
            continue
        for f in sorted(proj_dir.iterdir()):
            if not f.is_file():
                continue
            entry = {
                "project": proj_dir.name,
                "file": f.name,
                "role_guess": (
                    "tender" if "招标文件" in f.name else
                    "scheme" if f.name in ("方案.docx",) or "勘察设计方案" in f.name else
                    "bid_final" if "投标文件" in f.name else "other"
                ),
                "size_bytes": f.stat().st_size,
                "sha256": sha256_of(f),
            }
            try:
                if f.suffix.lower() == ".pdf":
                    entry["kind"] = "pdf"
                    entry.update(pdf_stats(f))
                elif f.suffix.lower() == ".docx":
                    entry["kind"] = "docx"
                    entry.update(docx_stats(f))
            except Exception as e:  # noqa: BLE001
                entry["error"] = f"{type(e).__name__}: {str(e)[:150]}"
            manifest.append(entry)
            print(f"{proj_dir.name[:20]:<22} {f.name[:40]:<42} {entry.get('kind','?'):<5} {json.dumps({k:v for k,v in entry.items() if k in ('pages','text_chars','blank_or_scan_pages','media_files','document_xml_bytes','error')}, ensure_ascii=False)}")
    OUT.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nmanifest -> {OUT} ({len(manifest)} files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

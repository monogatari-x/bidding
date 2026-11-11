"""修复 scp 截断的挑战 PDF 文件名 + sha256 校验（服务器端执行）。

用法（服务器上）：
    python3 tools/_fix_truncated_names.py --upload-dir work/challenge/pdfs

逻辑：读 tools/challenge_manifest.json 里每个 pdf 的原名与 sha256；
上传目录中存在「原名的前缀截断版」则改名回原名；全部就位后逐一校验 sha256。
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload-dir", default="work/challenge/pdfs")
    ap.add_argument("--manifest", default="tools/challenge_manifest.json")
    args = ap.parse_args()
    upload = Path(args.upload_dir)
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))

    expected = {}  # basename -> sha256
    for case in manifest["cases"]:
        base = Path(case["pdf"]).name
        expected[base] = case["pdf_sha256"]

    renamed, ok, missing = [], [], []
    for base, sha in expected.items():
        target = upload / base
        if target.is_file():
            ok.append(base)
            continue
        # 前缀匹配截断名（排除同名已完整文件）
        candidates = [p for p in upload.iterdir()
                      if p.is_file() and base.startswith(p.name) and p.name != base]
        # 还有正在传的部分文件：名字完全不同（.pdf 后缀被截掉），按前缀可能匹配不上
        if not candidates:
            # 尝试去掉后缀的前缀匹配（scp 截断可能连 .pdf 都丢了）
            stem = base[:-4] if base.endswith(".pdf") else base
            candidates = [p for p in upload.iterdir()
                          if p.is_file() and stem.startswith(p.name) and p.name != base]
        if candidates:
            src = candidates[0]
            src.rename(target)
            renamed.append(f"{src.name} -> {base}")
            ok.append(base)
        else:
            missing.append(base)

    for r in renamed:
        print("[RENAME]", r)

    print(f"[CHECK] 共 {len(expected)} 个，就位 {len(ok)}，缺失 {len(missing)}")
    for base in missing:
        print("[MISS]", base)

    bad = []
    for base in sorted(ok):
        actual = sha256_file(upload / base)
        mark = "OK " if actual == expected[base] else "BAD"
        if actual != expected[base]:
            bad.append(base)
        print(f"[SHA-{mark}] {base[:44]}")

    if missing or bad:
        print(f"RESULT: FAIL (missing={len(missing)}, sha_bad={len(bad)})")
        return 1
    print("RESULT: ALL-PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

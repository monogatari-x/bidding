"""生成/覆盖 backend/templates/院技术标模板.docx（D10）。

用法（在 backend 目录）：
    .venv/Scripts/python scripts/build_template.py

脚本幂等：重复执行直接覆盖模板文件；模板只含版式与 {{占位符}}，不含真实项目内容。
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.docx_template import DEFAULT_TEMPLATE_PATH, build_template  # noqa: E402


def main() -> int:
    target = build_template()
    print(f"template written: {target}")
    print(f"size: {target.stat().st_size} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

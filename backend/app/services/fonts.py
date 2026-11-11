"""跨平台中文字体解析。

PNG 图示（组织框图、方法流程图）需要支持中文的字体。生产容器是精简 Linux
镜像，既没有 Windows 的 C:/Windows/Fonts/msyh.ttc，也不一定装了
fonts-wqy/fonts-noto；硬编码单一 Windows 路径会让整份 Word 导出直接 500。

解析顺序：
1. 环境变量 BIDPOC_CJK_FONT 指定的文件（运维可在不重建镜像的情况下指向挂载字体）；
2. backend/assets/fonts/ 下随代码部署的字体（容器内即 /app/backend/assets/fonts/，
   该目录与 backend 一起挂载，放一个 ttf/ttc 即可生效，无需改代码）；
3. 各平台常见中文字体路径。

找不到时返回 None，由调用方降级（表格/文字），不得中断导出。
"""
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
BUNDLED_FONT_DIR = BACKEND_DIR / "assets" / "fonts"

_CANDIDATES = (
    # Linux：Noto / 文泉驿 / Arphic / Droid fallback（Debian/Ubuntu 常见包）
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJKsc-Regular.otf",
    "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/truetype/arphic/uming.ttc",
    "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    # Windows
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyh.ttf",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    # macOS
    "/System/Library/Fonts/PingFang.ttc",
    "/System/Library/Fonts/STHeiti Light.ttc",
)


def find_cjk_font() -> Path | None:
    """返回第一个可用的中文字体文件路径；都没有时返回 None。"""
    override = os.environ.get("BIDPOC_CJK_FONT", "").strip()
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path
        logger.warning("BIDPOC_CJK_FONT 指向的字体文件不存在：%s", override)
    if BUNDLED_FONT_DIR.is_dir():
        for pattern in ("*.ttc", "*.ttf", "*.otf"):
            for path in sorted(BUNDLED_FONT_DIR.glob(pattern)):
                if path.is_file():
                    return path
    for candidate in _CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            return path
    return None

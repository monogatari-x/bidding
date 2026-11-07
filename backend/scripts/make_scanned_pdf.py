"""生成合成"扫描件"PDF：文字渲染成图片嵌入页面（无文字层），用于 OCR 链路验证。

用法：.venv-parsers/Scripts/python scripts/make_scanned_pdf.py [输出路径]
"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen import canvas

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",   # 微软雅黑（本地测试输入用，不随产品分发）
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\arial.ttf",
]

PAGES = [
    ["第三章 评标办法", "本项目服务期限为 30 日历天，", "成果提交时间：合同签订后 45 天内。"],
    ["表3-1 评分标准（节选）", "技术方案 35 分；质量保证体系 10 分；", "人员配置 15 分，共 60 分。"],
    ["投标人资格要求：", "具备水利行业设计乙级及以上资质，", "近三年完成类似项目不少于 2 项。"],
]


def load_font(size: int) -> ImageFont.FreeTypeFont:
    for p in FONT_CANDIDATES:
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    raise RuntimeError("未找到可用字体")


def render_page(lines: list[str], index: int) -> Image.Image:
    img = Image.new("RGB", (1240, 1754), color=(250, 250, 248))  # A4 @150dpi
    d = ImageDraw.Draw(img)
    font = load_font(40)
    y = 140
    for line in lines:
        d.text((90, y), line, fill=(20, 20, 20), font=font)
        y += 78
    d.rectangle((80, 90, 1160, y), outline=(180, 180, 180), width=2)
    return img


def main() -> int:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else r"D:/Glow/Projects/Temp/bidding-poc/synthetic-scan.pdf")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp_imgs = []
    c = canvas.Canvas(str(out), pagesize=(595.27, 841.89))  # A4 pt
    for i, lines in enumerate(PAGES):
        img_path = out.parent / f"_scan_p{i}.png"
        render_page(lines, i).save(img_path)
        tmp_imgs.append(img_path)
        c.drawImage(str(img_path), 0, 0, width=595.27, height=841.89)
        c.showPage()
    c.save()
    print(f"synthetic scanned pdf -> {out}")
    # 自检：pypdf 确认无文字层
    import io

    import pypdf

    reader = pypdf.PdfReader(io.BytesIO(out.read_bytes()))
    texts = [(p.extract_text() or "").strip() for p in reader.pages]
    print(f"pages={len(texts)} textlayer_chars={[len(t) for t in texts]} (应全为 0 → 无文字层)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

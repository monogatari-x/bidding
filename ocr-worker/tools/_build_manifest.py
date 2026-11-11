"""生成挑战集 manifest（一次性构建脚本，产物为 tools/challenge_manifest.json）。"""
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
base = REPO / "docs/data/公司资料/25水工规范"


def find(prefix: str) -> str:
    hits = [p for p in base.glob("*.pdf") if p.name.replace("∕", "/").startswith(prefix)]
    assert len(hits) == 1, (prefix, hits)
    return hits[0].relative_to(REPO).as_posix()


manifest = {"cases": [
    {"id": "scan-watermark-clauses", "pdf": find("NBT 11015"), "pages": [12],
     "category": "扫描正文+水印+条号", "expect": "2.0.35~2.0.37 词条，中英混排，斜排水印不干扰正文"},
    {"id": "scan-body-units", "pdf": find("水利水电工程合理使用年限"), "pages": [18, 26],
     "category": "扫描正文+单位", "expect": "A.7.1~A.7.3 条号，1×10⁻⁴cm/s 类科学计数法，p18 稀疏页"},
    {"id": "formula-subscript-dense", "pdf": find("水工混凝土结构设计规范 SL 191"), "pages": [62],
     "category": "公式密集+下标", "expect": "(6.5.8)~(6.5.11) 公式组，KV≤0.25fcbh0 类下标，式中变量说明"},
    {"id": "figure-engineering-drawing", "pdf": find("水工混凝土结构设计规范 SL 191"), "pages": [120],
     "category": "工程图+图注", "expect": "图9.6.6/9.6.7 尺寸标注图，图块裁切保留，条号文本完整"},
    {"id": "landscape-double-greek", "pdf": find("水工建筑物荷载设计规范 DL 5077"), "pages": [10, 11],
     "category": "双联横排+希腊字母", "expect": "左右双联版式，γφλ 希腊字母变量表，(5.2.3-1) 分式公式"},
    {"id": "landscape-number-table", "pdf": find("海堤工程设计规范 GB"), "pages": [70, 71],
     "category": "横排数字表+跨页候选", "expect": "Cs1=1.5Cv 系数表 19 列，数字逐位正确，p71 观察跨页续表"},
    {"id": "garbled-textlayer", "pdf": find("SL285"), "pages": [12],
     "category": "文字层乱码", "expect": "文字层乱码（glyph mapping 损坏），OCR 接管后产出可读文本，条号 3.3.2~3.4.7"},
    {"id": "garbled-textlayer-2", "pdf": find("碾压式土石坝设计规范 SL 274"), "pages": [30],
     "category": "文字层乱码2", "expect": "同上，另取一页盲测"},
    {"id": "scoring-table-crosspage", "pdf": "work/challenge/pdfs/招标文件-水利.pdf", "pages": [29, 30, 31],
     "category": "评分表+跨页", "expect": "评标办法前附表，评分项-分值-条件成组，跨 p29~31 连续表格"},
    {"id": "electronic-textlayer", "pdf": find("NB／T 10858"), "pages": [20],
     "category": "电子版对照（分流基线）", "expect": "文字层健全页，分流策略应保留文字层，不强制 OCR"},
]}

out = Path(__file__).parent / "challenge_manifest.json"
out.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
print("manifest 写入完成，cases:", len(manifest["cases"]))

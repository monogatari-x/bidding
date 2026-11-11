"""引擎适配层：basic（GPU 基础文字）与 structured（PP-StructureV3）两种模式。

paddle 系依赖只在方法内惰性导入——本地（无 paddle）可跑全部非引擎测试；
GPU 不可用时按显式错误失败，绝不静默回退成无结构结果。
"""
from __future__ import annotations

import io
import time
from typing import Any

from . import contract
from .linearize import linearize_text
from .mdmath import normalize_math
from .sanitize import sanitize_table_html


class EngineError(RuntimeError):
    code = "OCR_ENGINE_ERROR"

    def __init__(self, message: str = "", code: str | None = None) -> None:
        super().__init__(message or self.code)
        if code:
            self.code = code


class EngineUnavailable(EngineError):
    code = "OCR_ENGINE_UNAVAILABLE"


def _pkg_version(module_name: str) -> str:
    try:
        import importlib.metadata as md

        return md.version(module_name)
    except Exception:
        return "unknown"


def engine_versions() -> dict[str, str]:
    return {
        "paddleocr": _pkg_version("paddleocr"),
        "paddlex": _pkg_version("paddlex"),
        "paddlepaddle": _pkg_version("paddlepaddle") or _pkg_version("paddlepaddle-gpu"),
    }


def default_params(mode: str, *, render_scale: float, doc_orientation: bool,
                   doc_unwarping: bool, textline_orientation: bool) -> dict[str, Any]:
    return {
        "mode": mode,
        "render_scale": render_scale,
        "use_doc_orientation_classify": doc_orientation,
        "use_doc_unwarping": doc_unwarping,
        "use_textline_orientation": textline_orientation,
        "formula_extract": "v2",  # latex_blocks 条目过滤规则版本；变更即失效旧缓存
        "table_grid_check": "v1",  # 表格网格宽度一致性校验版本；变更即失效旧缓存
        "math_normalize": "v1",  # markdown 公式定界符归一化版本；变更即失效旧缓存
    }


def _grid_width_issues(cells: list[dict]) -> str | None:
    """表格网格宽度一致性校验。

    规整表格每行总宽（含 rowspan/colspan 占位）应一致；上游 PP-StructureV3 的
    rowspan 常见错误是"多跨一行"，指纹是：被多跨的行首个单元格被迫右移一格，
    该行宽度比其余行大。检测到即返回问题描述，供 review_flags。
    """
    if not cells:
        return None
    width: dict[int, int] = {}
    for c in cells:
        for r in range(int(c.get("row", 0)), int(c.get("row", 0)) + int(c.get("rowspan", 1))):
            width[r] = max(width.get(r, 0), int(c.get("col", 0)) + int(c.get("colspan", 1)))
    if not width:
        return None
    widths = set(width.values())
    if len(widths) > 1:
        detail = ", ".join(f"第{r}行={w}列" for r, w in sorted(width.items()) if w != min(widths))
        return f"表格网格宽度不一致（基准{min(widths)}列；{detail}），rowspan 可能多跨或单元格丢失，需人工核对"
    return None


class BaseEngine:
    mode = ""

    def __init__(self, device: str) -> None:
        self.device = device
        self._loaded = False

    def warm_up(self) -> None:
        """加载管线并用小图跑一页，失败直接抛 EngineUnavailable。"""
        raise NotImplementedError

    def run_page(self, image_bytes: bytes, page_no: int) -> dict:
        raise NotImplementedError

    @property
    def loaded(self) -> bool:
        return self._loaded


class BasicEngine(BaseEngine):
    """基础 OCR：逐行文本 + 行级 bbox。对应现行 ocr_pages.py 的能力，输出走同一契约。"""

    mode = "basic"

    def warm_up(self) -> None:
        try:
            from paddleocr import PaddleOCR  # noqa: 惰性导入
            import numpy as np
        except Exception as exc:
            raise EngineUnavailable(f"basic engine import failed: {exc}") from exc
        try:
            self._pipe = PaddleOCR(
                use_doc_orientation_classify=False,
                use_doc_unwarping=False,
                use_textline_orientation=False,
                enable_mkldnn=False,  # 与生产 config_hash「mkldnn=off」保持一致
                device=self.device,
            )
            tiny = np.full((64, 320, 3), 255, dtype=np.uint8)
            self._pipe.predict(tiny)
            self._loaded = True
        except Exception as exc:
            raise EngineUnavailable(f"basic engine init failed: {exc}") from exc

    def run_page(self, image_bytes: bytes, page_no: int) -> dict:
        import numpy as np
        from PIL import Image

        t0 = time.monotonic()
        img = np.array(Image.open(io.BytesIO(image_bytes)).convert("RGB"))
        out = self._pipe.predict(img)
        r = out[0]
        texts = [str(t) for t in (r.json["res"].get("rec_texts") or [])]
        boxes = r.json["res"].get("rec_boxes") or []
        blocks = []
        for i, t in enumerate(texts):
            bbox = None
            if i < len(boxes):
                x1, y1, x2, y2 = [float(v) for v in boxes[i][:4]]
                bbox = [x1, y1, x2, y2]
            blocks.append(contract.make_block(page_no, i, "text", bbox, t))
        page_meta = {"width_px": int(img.shape[1]), "height_px": int(img.shape[0]), "render_scale": None}
        result = contract.make_page_result(
            page_no, status="ok", text=linearize_text(blocks), page_meta=page_meta,
            blocks=blocks, elapsed_ms=int((time.monotonic() - t0) * 1000),
        )
        return result


class StructuredEngine(BaseEngine):
    """PP-StructureV3：版面块 + Markdown + HTML 表格 + 公式 LaTeX + 裁图复核。"""

    mode = "structured"

    def __init__(self, device: str, params: dict[str, Any]) -> None:
        super().__init__(device)
        self.params = params

    def warm_up(self) -> None:
        try:
            from paddleocr import PPStructureV3  # noqa: 惰性导入
            import numpy as np
        except Exception as exc:
            raise EngineUnavailable(f"structured engine import failed: {exc}") from exc
        try:
            self._pipe = PPStructureV3(
                use_doc_orientation_classify=bool(self.params.get("use_doc_orientation_classify")),
                use_doc_unwarping=bool(self.params.get("use_doc_unwarping")),
                use_textline_orientation=bool(self.params.get("use_textline_orientation")),
                device=self.device,
            )
            tiny = np.full((64, 320, 3), 255, dtype=np.uint8)
            self._pipe.predict(tiny)
            self._loaded = True
        except Exception as exc:
            raise EngineUnavailable(f"structured engine init failed: {exc}") from exc

    # -- 单页 --
    def run_page(self, image_bytes: bytes, page_no: int, crop_dir=None) -> dict:
        import numpy as np
        from PIL import Image

        t0 = time.monotonic()
        pil_img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
        img = np.array(pil_img)
        out = self._pipe.predict(img)
        r = out[0]
        res = r.json["res"]

        blocks: list[dict] = []
        html_tables: dict[str, str] = {}
        formulas: list[str] = []
        review_flags: list[str] = []
        crops: list[tuple[str, list[float]]] = []

        # 1) 表格：r.html {table_1: html} → 清洗 + cells
        raw_tables = dict(r.html or {})
        table_san: dict[str, tuple[str, list[dict]]] = {}
        grid_bad: set[str] = set()
        for ref, raw in raw_tables.items():
            try:
                clean, cells = sanitize_table_html(raw)
                table_san[ref] = (clean, cells)
                html_tables[ref] = clean
                grid_issue = _grid_width_issues(cells)
                if grid_issue:
                    grid_bad.add(ref)
                    review_flags.append(f"{ref} {grid_issue}")
            except ValueError as exc:
                review_flags.append(f"{ref} html 清洗失败：{exc}")

        # 2) 版面分区 → blocks（标题/正文/表格/公式/图）
        layout = res.get("parsing_res_list") or []
        order = 0
        for i, seg in enumerate(layout):
            seg_type = str(seg.get("block_label") or "text")
            bbox = [float(v) for v in (seg.get("block_bbox") or [0, 0, 0, 0])]
            btype = self._map_block_type(seg_type)
            content = str(seg.get("block_content") or "").strip()
            block = contract.make_block(page_no, i, btype, bbox, content, reading_order=order)
            if btype == "table":
                # 找对应 table_N 引用（按出现顺序对齐 raw_tables 的键序）
                ref = f"table_{sum(1 for b in blocks if b['type'] == 'table') + 1}"
                if ref in table_san:
                    block["table_ref"] = ref
                    block["cells"] = table_san[ref][1]
                    if ref in grid_bad:
                        block["review"] = True  # 网格不一致，下游消费前须人工核对
                else:
                    block["review"] = True
                    review_flags.append(f"p{page_no}-b{i:02d} 表格结构缺失，需人工核对")
            elif btype == "formula":
                block["review"] = True  # 公式一律待核：LaTeX 正确 ≠ 识别正确
            elif btype == "figure":
                block["review"] = False
                crops.append((block["block_id"], bbox))
            blocks.append(block)
            order += 1

        # 3) 公式 LaTeX 汇总（latex_blocks 是全页内容清单：text/paragraph_title/formula，
        #    只有 type=='formula' 条目的 content 是 LaTeX——实测 paddleocr 3.7.0 形态）
        raw = (r.latex or {}).get("latex_blocks") or []
        formulas = []
        for x in raw:
            if isinstance(x, dict):
                if x.get("type") == "formula":
                    c = str(x.get("content") or "").strip()
                    if c:
                        formulas.append(c)
            else:
                s = str(x).strip()
                if s:
                    formulas.append(s)
        if formulas:
            n_formula_blocks = sum(1 for b in blocks if b["type"] == "formula")
            if len(formulas) != n_formula_blocks:
                review_flags.append(f"公式数({len(formulas)})与公式块数({n_formula_blocks})不一致，需人工核对")

        # 4) figure/formula 裁图（复核证据，必须持久化）
        if crop_dir is not None:
            for block_id, bbox in crops:
                x1, y1, x2, y2 = [max(0, int(v)) for v in bbox]
                x2 = min(x2, pil_img.width)
                y2 = min(y2, pil_img.height)
                if x2 - x1 < 2 or y2 - y1 < 2:
                    continue
                crop_path = crop_dir / f"{block_id}.png"
                pil_img.crop((x1, y1, x2, y2)).save(crop_path)
                for b in blocks:
                    if b["block_id"] == block_id:
                        b["crop_ref"] = f"artifacts/{crop_path.name}"

        # 5) 未被版面分区覆盖的表格兜底（parsing_res_list 偶尔漏表）
        covered_refs = {b["table_ref"] for b in blocks if b.get("table_ref")}
        for ref, (clean, cells) in table_san.items():
            if ref not in covered_refs:
                block = contract.make_block(
                    page_no, len(blocks), "table", None, "", reading_order=order)
                block["table_ref"] = ref
                block["cells"] = cells
                block["review"] = True
                review_flags.append(f"{ref} 未出现在版面分区中，已兜底收录，需人工核对")
                blocks.append(block)
                order += 1

        page_meta = {"width_px": int(pil_img.width), "height_px": int(pil_img.height),
                     "render_scale": self.params.get("render_scale")}
        result = contract.make_page_result(
            page_no, status="ok", text=linearize_text(blocks), page_meta=page_meta,
            blocks=blocks,
            # 定界符归一化：PP-StructureV3 输出的 $ 后/$$ 前带空格会导致大量渲染器不渲染公式
            markdown=normalize_math(str((r.markdown or {}).get("markdown_texts") or "")),
            html_tables=html_tables, formulas=formulas, review_flags=review_flags,
            elapsed_ms=int((time.monotonic() - t0) * 1000),
        )
        return result

    @staticmethod
    def _map_block_type(seg_type: str) -> str:
        table = {
            "title": "title", "text": "text", "doc_title": "title",
            "table": "table", "figure": "figure", "image": "figure",
            "formula": "formula", "seal": "figure",
            "header": "header", "footer": "footer", "number": "text",
            "aside_text": "text", "appendix": "text",
        }
        return table.get(seg_type, "text")


def create_engine(mode: str, device: str, params: dict[str, Any]) -> BaseEngine:
    if mode == "basic":
        return BasicEngine(device)
    if mode == "structured":
        return StructuredEngine(device, params)
    raise EngineError(f"unknown mode: {mode}", code="OCR_BAD_REQUEST")

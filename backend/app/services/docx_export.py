"""D10/D12：技术标 Word（DOCX）导出。

导出的是 **POC 审阅草稿（review_draft）**，不是正式投标文件：
- 封面与页脚明确写“POC 技术标样稿 / 非正式投标文件”；
- D12：正文以一级章节为单位渲染，二级小节标题来自一级章节正文 blocks 的
  heading(level=2)，不重复输出二级 Chapter；仅当一级章节无正文时写“本章待编写”；
- 附“本次覆盖范围说明”（一级章节清单、招标文件结构覆盖、技术标评分项、
  商务/报价/规则说明，均取 compute_coverage 实际值）；
- review_draft 附“引用来源”附录，正文用 [n] 角标；
- reviewed_sample（已审样稿）需要全部包含章节审批有效，POC 未实现审批流，明确拒绝而不是冒充。

只读项目数据：导出过程不改章节、版本、要求、事实或原文。
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.shared import Pt

from app.config import settings
from app.errors import err
from app.models import (
    Chapter,
    ChapterRevision,
    Document as DocumentModel,
    DocumentVersion,
    ExportJob,
    Lot,
    Project,
    SourceBlock,
    User,
)
from app.services import audit
from app.services import chapter_generation as cg
from app.services import issue_state
from app.services import outline_plan
from app.services.docx_template import DEFAULT_TEMPLATE_PATH, add_field, build_template

BACKEND_DIR = Path(__file__).resolve().parents[2]
MODE_REVIEW_DRAFT = "review_draft"
MODE_REVIEWED_SAMPLE = "reviewed_sample"
SUPPORTED_MODES = (MODE_REVIEW_DRAFT, MODE_REVIEWED_SAMPLE)
DISCLAIMER = (
    "本文件为 POC 审阅草稿（review_draft），仅用于内部审查与流程验证，"
    "不是正式投标文件，不得直接用于投标。"
)
MODE_LABEL = {MODE_REVIEW_DRAFT: "审阅草稿", MODE_REVIEWED_SAMPLE: "已审样稿"}
_FILENAME_BAD = re.compile(r'[\\/:*?"<>|\r\n\t]+')


# ---------------------------------------------------------------------------
# 路径与模板
# ---------------------------------------------------------------------------


def export_root() -> Path:
    if settings.export_dir:
        return Path(settings.export_dir)
    return BACKEND_DIR / "var" / "exports"


def ensure_template() -> Path:
    """模板缺失时按脚本同款逻辑生成，避免导出直接因缺文件失败。"""
    if not DEFAULT_TEMPLATE_PATH.is_file():
        build_template(DEFAULT_TEMPLATE_PATH)
    return DEFAULT_TEMPLATE_PATH


def resolve_export_file(job: ExportJob) -> Path:
    root = export_root().resolve()
    path = Path(job.file_path)
    try:
        path.resolve().relative_to(root)
    except (ValueError, OSError):
        raise err("EXPORT_FILE_INVALID", "导出文件路径不合法", 500)
    if not path.is_file():
        raise err("EXPORT_FILE_MISSING", "导出文件不存在或已被清理，请重新导出", 410)
    return path


# ---------------------------------------------------------------------------
# 目录排序 / 版本 / 引用
# ---------------------------------------------------------------------------


def ordered_chapters(
    db,
    project_id: UUID,
    *,
    level1_only: bool = False,
    chapters: list[Chapter] | None = None,
) -> list[tuple[Chapter, str]]:
    """按树顺序返回 (章节, 编号)。

    D12：`level1_only=True` 时只返回一级章节（parent_id 为空），按 order_no 重新编号
    1..N。二级小节标题已由生成正文写入一级章节的 blocks（heading level=2），
    导出时不再把二级 Chapter 当独立正文输出，避免标题重复。
    """
    if chapters is None:
        chapters = cg.active_chapters(db, project_id)
    by_parent: dict[UUID | None, list[Chapter]] = {}
    for ch in chapters:
        by_parent.setdefault(ch.parent_id, []).append(ch)
    for items in by_parent.values():
        items.sort(key=lambda x: (x.order_no, x.created_at or datetime.min))

    if level1_only:
        return [(ch, str(idx)) for idx, ch in enumerate(by_parent.get(None, []), start=1)]

    ordered: list[tuple[Chapter, str]] = []
    seen: set[UUID] = set()

    def walk(parent_id, prefix: str) -> None:
        for idx, ch in enumerate(by_parent.get(parent_id, []), start=1):
            if ch.id in seen:
                continue
            seen.add(ch.id)
            number = f"{prefix}{idx}"
            ordered.append((ch, number))
            walk(ch.id, f"{number}.")

    walk(None, "")
    # 父章节缺失/跨层异常的孤儿：按 order_no 补在后面
    for ch in chapters:
        if ch.id not in seen:
            seen.add(ch.id)
            ordered.append((ch, str(len(ordered) + 1)))
    return ordered


def latest_revisions(db, chapter_ids: list[UUID]) -> dict[UUID, ChapterRevision]:
    if not chapter_ids:
        return {}
    rows = (
        db.query(ChapterRevision)
        .filter(ChapterRevision.chapter_id.in_(chapter_ids))
        # D16 口径：导出与所有消费路径一致，只取 revision 号最大的版本
        .order_by(ChapterRevision.chapter_id, ChapterRevision.revision.desc())
        .all()
    )
    latest: dict[UUID, ChapterRevision] = {}
    for row in rows:
        latest.setdefault(row.chapter_id, row)
    return latest


def select_export_revisions(
    db, chapter_ids: list[UUID], tenant_id: UUID,
    selection: dict[UUID, UUID] | None = None,
) -> dict[UUID, ChapterRevision]:
    """Resolve exact draft overrides without changing chapter history or approval state."""
    revisions = latest_revisions(db, chapter_ids)
    active_ids = set(chapter_ids)
    for raw_chapter_id, raw_revision_id in (selection or {}).items():
        try:
            chapter_id = UUID(str(raw_chapter_id))
            revision_id = UUID(str(raw_revision_id))
        except (TypeError, ValueError, AttributeError):
            raise err("EXPORT_REVISION_SELECTION_INVALID", "导出章节或版本标识无效", 422)
        if chapter_id not in active_ids:
            raise err("EXPORT_REVISION_SELECTION_INVALID", "所选版本不属于本次导出的有效章节", 422)
        row = db.query(ChapterRevision).filter(
            ChapterRevision.id == revision_id,
            ChapterRevision.chapter_id == chapter_id,
            ChapterRevision.tenant_id == tenant_id,
        ).first()
        if row is None or row.needs_recheck:
            raise err("EXPORT_REVISION_SELECTION_INVALID", "所选章节版本不可用或需要重新核对", 422)
        revisions[chapter_id] = row
    return revisions


def _content(revision: ChapterRevision | None) -> tuple[list[dict], list[dict], list[dict]]:
    if revision is None:
        return [], [], []
    content = revision.content_json or {}
    blocks = content.get("blocks") or []
    claims = content.get("claims") or []
    questions = revision.open_questions or []
    return blocks, claims, questions


def _has_body(revision: ChapterRevision | None) -> bool:
    blocks, _, _ = _content(revision)
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        if btype in ("heading", "paragraph") and str(block.get("text") or "").strip():
            return True
        if btype == "list" and any(str(x).strip() for x in (block.get("items") or [])):
            return True
        if btype == "table" and (block.get("headers") or []):
            return True
        if btype in ("image", "figure"):
            return True
    return False


def collect_citations(
    ordered: list[tuple[Chapter, str]], revisions: dict[UUID, ChapterRevision]
) -> tuple[list[str], dict[str, dict]]:
    """按章节/block/claim 首次出现顺序编号，返回 (id 顺序, 元数据)。"""
    order: list[str] = []
    meta: dict[str, dict] = {}
    for chapter, _ in ordered:
        blocks, claims, _ = _content(revisions.get(chapter.id))
        block_ids = {
            str(block.get("id")) for block in blocks if isinstance(block, dict) and block.get("id")
        }
        for block in blocks:
            if not isinstance(block, dict):
                continue
            bid = str(block.get("id") or "")
            for claim in claims:
                if not isinstance(claim, dict) or str(claim.get("block_id")) != bid:
                    continue
                for sid in claim.get("source_ids") or []:
                    sid = str(sid)
                    if not sid:
                        continue
                    quote = str(claim.get("quote") or "").strip()
                    quote_type = str(claim.get("quote_type") or "verbatim")
                    if quote_type not in ("verbatim", "paraphrase"):
                        quote_type = "verbatim"
                    if sid not in meta:
                        meta[sid] = {
                            "number": len(order) + 1,
                            "quote": quote,
                            "quote_type": quote_type,
                            "items": [{"quote": quote, "quote_type": quote_type}],
                            "chapter_title": chapter.title,
                        }
                        order.append(sid)
                    else:
                        item = {"quote": quote, "quote_type": quote_type}
                        if quote and item not in meta[sid].setdefault("items", []):
                            meta[sid]["items"].append(item)
                        if len(quote) > len(meta[sid]["quote"]):
                            meta[sid]["quote"] = quote
                        # 同一来源既有逐字又有概括时，正文角标仍按逐字优先展示
                        if quote_type == "verbatim":
                            meta[sid]["quote_type"] = "verbatim"
        # claim 指向了不存在的 block：不写入正文角标，但附录仍保留可追溯
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            if str(claim.get("block_id")) in block_ids:
                continue
            for sid in claim.get("source_ids") or []:
                sid = str(sid)
                if sid and sid not in meta:
                    quote_type = str(claim.get("quote_type") or "verbatim")
                    if quote_type not in ("verbatim", "paraphrase"):
                        quote_type = "verbatim"
                    quote = str(claim.get("quote") or "").strip()
                    meta[sid] = {
                        "number": len(order) + 1,
                        "quote": quote,
                        "quote_type": quote_type,
                        "items": [{"quote": quote, "quote_type": quote_type}],
                        "chapter_title": chapter.title,
                    }
                    order.append(sid)
    return order, meta


def _source_index(db, project_id: UUID, source_ids: list[str]) -> dict[str, dict]:
    if not source_ids:
        return {}
    uuids = []
    for value in source_ids:
        try:
            uuids.append(UUID(str(value)))
        except (ValueError, TypeError):
            continue
    if not uuids:
        return {}
    rows = (
        db.query(SourceBlock, DocumentModel.title)
        .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
        .join(DocumentModel, DocumentModel.id == DocumentVersion.document_id)
        .filter(SourceBlock.id.in_(uuids), DocumentModel.project_id == project_id)
        .all()
    )
    return {
        str(block.id): {
            "document_title": title or "（未命名资料）",
            "page_no": block.page_no,
            "printed_page": block.printed_page,
        }
        for block, title in rows
    }


# ---------------------------------------------------------------------------
# DOCX 渲染
# ---------------------------------------------------------------------------


def _clear_body(doc: Document) -> None:
    body = doc.element.body
    for child in list(body):
        if child.tag == qn("w:sectPr"):
            continue
        body.remove(child)


def _add_plain(doc: Document, text: str, *, style: str = "Body", indent: bool = True):
    paragraph = doc.add_paragraph(style=style)
    if not indent:
        paragraph.paragraph_format.first_line_indent = Pt(0)
        # D44/A2：Body 样式是两端对齐，短行（URL、页码、括注）会被拉成大字距。
        # 清单/附录类段落统一左对齐，避免“URL : http://…”式拉伸。
        paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    paragraph.add_run(text)
    return paragraph


def _add_section_title(doc: Document, text: str):
    """D44/A1：用“段前分页”取代独立分页段落。

    旧实现 `doc.add_page_break()` 会新增一个只含分页符的空段落；当上一节正好排满
    一页时，该空段落单独落到下一页，再被下一页分页符推走，形成整页空白（D43 p187）。
    改为让目标标题自身 `page_break_before=True`，不再产生额外空段落。
    """
    paragraph = doc.add_paragraph(text, style="Section Title")
    paragraph.paragraph_format.page_break_before = True
    return paragraph


_CITATION_TAIL = re.compile(r"(?P<punct>[。！？!?]+[”’」』】）)]*|[”’」』】）)]+)$")

# D36：引用孤行根治的粘连字符。
# D33 用 U+2060 WORD JOINER 粘住“引用标+标点”，但实测 Word 在 CJK→ASCII 括号
# 边界仍允许换行（单 run/双 run、加 kinsoku/autoSpace 段落属性均无效），全文仍有
# 18 处“引用标+标点”孤立成行。改为把 U+FEFF ZERO WIDTH NO-BREAK SPACE 紧接在
# 正文末字符之后（中间不能隔 WJ），Word 才不再在该处断行；71 种行长密集复验 0 处。
# U+FEFF 零宽不可见，不改变字形；上标样式、编号与 collect_citations 逻辑不变。
_NO_BREAK_GLUE = "﻿"

# R4（GPT 复核退回）：PROFESSIONAL_REVIEW 的 message 是面向模型的修复指令长文本，
# 导出时不得输出；但该问题本身（业务问题、所在块、当前状态）必须保留可见。
# 过滤的是“指令文本”，不是“问题条目”。
_INTERNAL_ISSUE_CODES = frozenset({"PROFESSIONAL_REVIEW"})


def _is_internal_issue(issue) -> bool:
    """D36/R4：该 issue 的 message 是否为内部修复指令（渲染时隐藏 message 正文）。"""
    if not isinstance(issue, dict):
        return False
    return str(issue.get("code") or "").strip().upper() in _INTERNAL_ISSUE_CODES


def _issue_visible_text(issue) -> str:
    """R4：审阅附录中可显示的问题文本。

    - 普通 issue：message/question 原样；
    - PROFESSIONAL_REVIEW：优先用业务摘要 summary；缺失时给中性业务说明（含块号），
      绝不输出 message 里的模型修复指令长文本。
    """
    if not isinstance(issue, dict):
        return str(issue).strip()
    if _is_internal_issue(issue):
        summary = str(issue.get("summary") or issue.get("business_summary") or "").strip()
        if summary:
            return summary
        block_id = str(issue.get("block_id") or "").strip()
        suffix = f"（块 {block_id}）" if block_id else ""
        return f"专业审读提出的正文问题{suffix}；具体修改指令不在审阅草稿中输出，处理状态见括注。"
    return str(issue.get("message") or issue.get("question") or "").strip()


def _issue_disposition(issue: dict) -> str:
    """D36/R4 渲染层：已处理项标注真实去向（不改 issue 数据）。

    R4：不得把“执行过修改”显示成“已修复”：
    - GENERATION_FAILED_BLOCK_REMOVED → 已移除，待补足；
    - GENERATION_FALLBACK_TO_PRIOR / superseded_by_fallback → 已沿用第 N 版旧稿，待复核；
    - status=applied → 已执行修改，待复核；
    - status=verified → 复核通过；
    - 其余（found/suggested）：仍待处理，返回空串由调用方按原状态显示。
    """
    if not isinstance(issue, dict):
        return ""
    code = str(issue.get("code") or "").strip().upper()
    detail = issue.get("detail") if isinstance(issue.get("detail"), dict) else {}
    if code == "GENERATION_FAILED_BLOCK_REMOVED":
        return "已移除，待补足"
    if code == "GENERATION_FALLBACK_TO_PRIOR":
        revision = detail.get("source_revision") or detail.get("fallback_source_revision")
        if revision not in (None, ""):
            return f"已沿用第{revision}版旧稿，待复核"
        return "已沿用旧稿，待复核"
    if detail.get("superseded_by_fallback"):
        revision = detail.get("fallback_source_revision") or detail.get("source_revision")
        if revision not in (None, ""):
            return f"已沿用第{revision}版旧稿，待复核"
        return "已沿用旧稿，待复核"
    status = str(issue.get("status") or "found")
    if status == "applied":
        return "已执行修改，待复核"
    if status == "verified":
        return "复核通过"
    return ""


# D44/A2：待确认事项渲染层的中文化/去重/排序（只改显示，不改 revision 数据）。
# 内部代码（PROFESSIONAL_REVIEW / FOREIGN_ENTITY / blocker / missing_fact …）不得
# 进入导出物；但问题本身、所在块与处理状态仍必须可见（沿用 D37/R4 原则）。
_ISSUE_CODE_LABELS = {
    "CLAIM_VERBATIM_DOWNGRADED": "引文降级",
    "CLAIM_QUOTE_MISMATCH": "引文与来源不符",
    "CLAIM_QUOTE_MISSING": "缺少引文",
    "CLAIM_MISSING_FACT": "缺少事实依据",
    "CLAIM_MISSING_SOURCE": "缺少来源",
    "CLAIM_ID_DUPLICATED": "引注编号重复",
    "CLAIM_FABRICATED_NUMBER": "引文数值无依据",
    "CLAIM_UNSUPPORTED_NUMBER": "引文数值超出来源",
    "CLAIM_QUOTE_TYPE_INVALID": "引文类型无效",
    "CLAIM_PARAPHRASE_NO_SOURCE": "概括未指出来源",
    "CLAIM_PARAPHRASE_QUOTED": "概括误作逐字引用",
    "FOREIGN_ENTITY": "外部项目实体",
    "PROFESSIONAL_REVIEW": "专业审读",
    "EVIDENCE_REGEN_REQUIRED": "证据待补",
    "GENERATION_FAILED_BLOCK_REMOVED": "生成失败已移除",
    "GENERATION_FALLBACK_TO_PRIOR": "沿用旧稿",
    "STYLE_META_NARRATIVE": "元叙述",
    "STYLE_PLACEHOLDER_IN_TEXT": "正文占位符",
    "STYLE_LIST_DUMP": "清单式罗列",
    "STYLE_LONG_SENTENCE": "长句未断句",
    "STYLE_DEFENSIVE": "防御性表述",
    "STYLE_RESIDUAL_LATIN": "残留英文词",
    "SENTENCE_ANOMALY": "病句",
    "POWER_PARITY_INCONSISTENT": "水能配对不一致",
    "POWER_CALIBER_MIXED": "水能口径混用",
    "REGIONAL_INDICATOR_INCONSISTENT": "区域指标多值",
    "REGIONAL_INDICATOR_PENDING_USED": "使用待定指标值",
    "REGIONAL_INDICATOR_NOT_SELECTED": "未采用核定值",
    "REGIONAL_INDICATOR_YEAR_UNSUPPORTED": "统计年度不符",
    "REGIONAL_INDICATOR_PRECISION": "同指标精度不一",
    "REGIONAL_INDICATOR_NECESSITY_RESTATED": "必要性复述经济数据",
    "CHAPTER_LENGTH_OUT_OF_RANGE": "篇幅超出范围",
    "RESEARCH_COVERAGE_GAP": "公开资料未覆盖主题",
    "RESEARCH_UNAVAILABLE": "公开资料不可用",
    "BROKEN_NUMERIC_REPLACEMENT": "数值替换病句",
    "SKILL_WORK_CONDITION_MISSING": "缺少工作条件",
}
_SEVERITY_LABELS = {"blocker": "阻断", "major": "重要", "minor": "提示"}
_CATEGORY_LABELS = {
    "missing_fact": "资料缺项",
    "generation_failed": "生成未通过",
    "claim": "引用校验",
    "claim_missing_fact": "引用缺事实依据",
    "style": "文风",
    "regional_indicator": "区域指标",
    # D44/A2：待确认事项的分类必须条条可见。此前只映射 6 个分类，其余
    # （missing_resource、conflicting_fact …）在渲染层静默丢状态，不符合
    # D37/R4“问题与状态都可见”。这里补齐生成侧实际产出的全部分类。
    "missing_resource": "资料未获取",
    "missing_source": "缺少来源依据",
    "missing_evidence": "缺少来源依据",
    "missing_policy": "政策依据待补",
    "scope_ambiguity": "范围待明确",
    "unclear_scope": "范围待明确",
    "scope_uncertainty": "范围待明确",
    "scope_clarification": "范围待明确",
    "scope_boundary": "范围界限待明确",
    "source_scope": "来源范围待明确",
    "data_scope": "数据范围待明确",
    "conflicting_fact": "数据口径冲突",
    "conflict": "数据口径冲突",
    "fact_conflict": "数据口径冲突",
    "conflicting_value": "数据口径冲突",
    "conflict_value": "数据口径冲突",
    "conflicting_source": "来源口径冲突",
    "numeric_conflict": "数值冲突",
    "data_conflict": "数据冲突",
    "data_consistency": "数据一致性待核",
    "standard_version": "标准版本待核",
    "outdated_source": "资料时效待核",
    "outdated_data": "资料时效待核",
    "rounding": "取整口径待核",
    "rounding_difference": "取整口径待核",
}
# 未收录分类的兜底说明：宁可写“待确认”，也不让条目看起来没有问题状态。
_CATEGORY_FALLBACK_LABEL = "待确认"
# 视觉项 3-3：原始标记“【修改前记录，需按新正文复核】”是内部修订流程用语，读者看不懂
# 也不需要知道；换成面向读者的状态说明，保留“需复核”这一动作信息（D37/R4 状态不藏）。
_STALE_REVIEW_NOTE = "（待按新正文复核）"
_NATURAL_SPLIT = re.compile(r"(\d+)")


def _block_sort_key(block_id) -> tuple:
    """块号自然排序：s1b2 < s1b10；UUID 等非数字串按字典序稳定排序。"""
    text = str(block_id or "")
    parts = _NATURAL_SPLIT.split(text)
    return tuple((0, int(part)) if part.isdigit() else (1, part) for part in parts)


def _sanitize_visible_text(text: str) -> str:
    """D44/A2：把校验器行文里的内部英文术语翻成中文。

    这些词是校验程序/模型的内部术语（verbatim / claim / source_ids /
    repeated_ngram …），出现在审阅草稿里读者看不懂。只替换术语本身，
    问题内容、数值、块号与状态一律保留（D37/R4：藏的是内部标记，不是问题）。
    """
    value = str(text or "")
    for pattern, replacement in _INTERNAL_TERM_REPLACEMENTS:
        value = pattern.sub(replacement, value)
    # 替换后“中文 空格 中文”的空格去掉，避免留下“引文的 原文”式断句。
    value = re.sub(r"(?<=[一-鿿，。；：、）])\s+(?=[一-鿿，。；：、（])", "", value)
    return value.strip()


# 顺序敏感：长词在前（“verbatim claim” 先于 “verbatim”）。
_INTERNAL_TERM_REPLACEMENTS: tuple[tuple["re.Pattern[str]", str], ...] = (
    (re.compile(r"verbatim\s+claim", re.IGNORECASE), "逐字引文"),
    (re.compile(r"paraphrase\s*[（(]\s*作者概括[^）)]*[）)]", re.IGNORECASE), "作者概括"),
    (re.compile(r"project_fact\s*类\s*claim", re.IGNORECASE), "项目事实类引文"),
    (re.compile(r"source_ids?", re.IGNORECASE), "来源编号"),
    (re.compile(r"fact_refs?|fact_id", re.IGNORECASE), "事实编号"),
    (re.compile(r"block_id", re.IGNORECASE), "块号"),
    (re.compile(r"repeated_ngram", re.IGNORECASE), "重复片段"),
    (re.compile(r"stacked_de", re.IGNORECASE), "叠句"),
    (re.compile(r"normative_requirement", re.IGNORECASE), "规范性要求"),
    (re.compile(r"verbatim", re.IGNORECASE), "逐字引文"),
    (re.compile(r"paraphrase", re.IGNORECASE), "作者概括"),
    (re.compile(r"\bcitations?\b", re.IGNORECASE), "引用"),
    (re.compile(r"\bclaims?\b", re.IGNORECASE), "引文"),
    (re.compile(r"\bquote\b", re.IGNORECASE), "原文"),
    (re.compile(r"\bblocks?\b", re.IGNORECASE), "块"),
    (re.compile(r"\bscope\b", re.IGNORECASE), "范围"),
    (re.compile(r"\bids?\b", re.IGNORECASE), "编号"),
)


_LATIN_BREAK_RE = re.compile(r"(?<=[A-Za-z0-9])([/\-.·])(?=[A-Za-z0-9])")


def _glue_latin_tokens(text: str) -> str:
    """D44/A2：长英文/编号 token 不跨行断字。

    Word 会在 `/`、`-`、`.`、`·` 处断行（如 “tb10005/” 与 “p2690” 被拆两行）；
    在这些分隔符后插入零宽粘合符，取消该处的断行机会（同 D36 引用孤行做法）。
    小数点（两侧都是数字的 “.”）不插，避免把 “2256.47” 变成一个带不可见字符的串。
    """
    def repl(match: re.Match) -> str:
        separator = match.group(1)
        if separator == ".":
            start = match.start()
            end = match.end()
            before = text[start - 1] if start > 0 else ""
            after = text[end] if end < len(text) else ""
            if before.isdigit() and after.isdigit():
                return separator
        return separator + _NO_BREAK_GLUE

    return _LATIN_BREAK_RE.sub(repl, str(text or ""))


def _question_entry(question) -> dict | None:
    if isinstance(question, dict):
        text = str(question.get("question") or question.get("message") or "").strip()
        category = str(question.get("category") or "").strip()
        block_id = str(question.get("block_id") or "")
        phase = str(question.get("phase") or "").strip()
        stale = bool(question.get("review_basis_stale"))
        if question.get("known_information"):
            text += " 已提供的资料：" + str(question["known_information"]) + "；其余条件仍需实际核验。"
    else:
        text, category, block_id, phase, stale = str(question).strip(), "", "", "", False
    if not text:
        return None
    text = _sanitize_visible_text(text)
    notes = []
    label = _CATEGORY_LABELS.get(category.lower(), "")
    if not label and category and re.search(r"[一-鿿]", category):
        label = category  # 已是中文的分类原样保留
    if label:
        notes.append(label)
    if phase and re.search(r"[一-鿿]", phase):
        notes.append(phase)
    if stale:
        notes.append(_STALE_REVIEW_NOTE.strip("（）"))
    if not notes:
        # 分类缺失或未收录时也要给出状态，避免条目看起来只是普通叙述。
        notes.append(_CATEGORY_FALLBACK_LABEL)
    return {
        # 真实缺项置顶；其余校验类靠后。
        "tier": 0 if category.lower() in ("missing_fact", "generation_failed") else 1,
        "block_id": block_id,
        "text": text,
        "note": "；".join(notes),
        "dedupe": re.sub(r"\s+", "", text),
    }


def _issue_entry(issue) -> dict | None:
    if isinstance(issue, dict):
        text = _issue_visible_text(issue)
        code = str(issue.get("code") or "").strip()
        severity = str(issue.get("severity") or "").strip()
        block_id = str(issue.get("block_id") or "")
        stale = bool(issue.get("review_basis_stale"))
    else:
        text, code, severity, block_id, stale = str(issue).strip(), "", "", "", False
    if not text:
        return None
    text = _sanitize_visible_text(text)
    disposition = _issue_disposition(issue) if isinstance(issue, dict) else ""
    code_label = _ISSUE_CODE_LABELS.get(code.upper(), "")
    severity_label = _SEVERITY_LABELS.get(severity.lower(), "")
    if disposition:
        tags = [part for part in (code_label, severity_label) if part]
        note = "；".join(parts for parts in ("/".join(tags), disposition) if parts)
    else:
        status = str(issue.get("status") or "found") if isinstance(issue, dict) else "found"
        status_label = {
            "found": "已发现",
            "suggested": "建议修改（未执行）",
            "applied": "已执行",
            "verified": "复核通过",
        }.get(status, status if re.search(r"[一-鿿]", status) else "")
        tags = [part for part in (code_label, severity_label, status_label) if part]
        note = "/".join(tags)
    if stale:
        note = "；".join(part for part in (note, _STALE_REVIEW_NOTE.strip("（）")) if part)
    tier = 0 if code.upper() in (
        "GENERATION_FAILED_BLOCK_REMOVED",
        "GENERATION_FALLBACK_TO_PRIOR",
        "EVIDENCE_REGEN_REQUIRED",
    ) else 1
    return {
        "tier": tier,
        "block_id": block_id,
        "text": text,
        "note": ("校验问题：" + note) if note else "校验问题",
        "dedupe": re.sub(r"\s+", "", text),
    }


def _render_pending_items(doc: Document, questions, issues) -> None:
    """D44/A2：去重 → 分层 → 按块号稳定排序 → 左对齐编号输出。"""
    entries: list[dict] = []
    for question in questions:
        entry = _question_entry(question)
        if entry:
            entries.append(entry)
    for issue in issues:
        entry = _issue_entry(issue)
        if entry:
            entries.append(entry)
    entries.sort(key=lambda item: (item["tier"], _block_sort_key(item["block_id"])))
    seen: set[str] = set()
    ordered: list[dict] = []
    for entry in entries:
        # 完全相同文本的条目只留一条（含 STYLE_LIST_DUMP 同文 20 条、同一
        # FOREIGN_ENTITY 文本重复多次等）。
        if entry["dedupe"] in seen:
            continue
        seen.add(entry["dedupe"])
        ordered.append(entry)
    paragraphs = []
    for idx, entry in enumerate(ordered, start=1):
        suffix = f"（{entry['note']}）" if entry["note"] else ""
        line = _glue_latin_tokens(f"{idx}. {entry['text']}{suffix}")
        paragraphs.append(_add_plain(doc, line, indent=False))
    # D44/A1 续：章末清单不允许“最后一页只剩一条”。一级章另起页后，上一章清单的
    # 尾巴可能单独落在一页（渲染复验第 35 页只有第 13 条，近乎空白）。从末尾两两
    # 成对设置 keep_with_next，使末条至少与上一条同页，不再出现单条孤页。
    for index in range(len(paragraphs) - 2, -1, -2):
        paragraphs[index].paragraph_format.keep_with_next = True


def _append_citation_marks(paragraph, source_ids: list[str], citation_meta: dict[str, dict]) -> None:
    numbers = []
    seen: set[str] = set()
    for sid in source_ids:
        info = citation_meta.get(str(sid))
        if info is None or str(sid) in seen:
            continue
        seen.add(str(sid))
        numbers.append(str(info["number"]))
    if numbers:
        marks="["+",".join(sorted(numbers,key=int))+"]"
        # D33：引用标置于句末标点之前（中文引注惯例），句末标点整体移到引用标之后。
        # D36：正文末字符与引用标之间必须用 U+FEFF 粘连（见 _NO_BREAK_GLUE 注释），
        # 否则 Word 会在 CJK→ASCII 括号边界断行，出现“引用标+标点”孤行。
        # 编号顺序、上标样式与 collect_citations 逻辑不变。
        tail = None
        if paragraph.runs:
            last = paragraph.runs[-1]
            text = last.text
            match = _CITATION_TAIL.search(text)
            if match and match.start() > 0:
                tail = match.group("punct")
                last.text = text[: match.start()] + _NO_BREAK_GLUE
            else:
                last.text = text + _NO_BREAK_GLUE
        run = paragraph.add_run("⁠" + "⁠".join(marks) + "⁠")
        run.font.superscript = True
        if tail:
            tail_run = paragraph.add_run(tail)
            tail_run.bold = run.bold
            tail_run.italic = run.italic
            tail_run.underline = run.underline


def _block_citation_ids(claims: list[dict], block_id: str) -> list[str]:
    ids: list[str] = []
    for claim in claims:
        if not isinstance(claim, dict) or str(claim.get("block_id")) != block_id:
            continue
        for sid in claim.get("source_ids") or []:
            sid = str(sid)
            if sid and sid not in ids:
                ids.append(sid)
    return ids


def _render_blocks(
    doc: Document,
    blocks: list[dict],
    claims: list[dict],
    citation_meta: dict[str, dict],
) -> None:
    for block in blocks:
        if not isinstance(block, dict):
            continue
        btype = block.get("type")
        bid = str(block.get("id") or "")
        cite_ids = _block_citation_ids(claims, bid)

        if btype == "heading":
            text = str(block.get("text") or "").strip()
            if not text:
                continue
            try:
                level = max(2, min(3, int(block.get("level", 2))))
            except (TypeError, ValueError):
                level = 2
            doc.add_paragraph(text, style=f"Heading {level}")
        elif btype == "paragraph":
            text = str(block.get("text") or "").strip()
            if not text:
                continue
            paragraph = doc.add_paragraph(style="Body")
            paragraph.add_run(text)
            _append_citation_marks(paragraph, cite_ids, citation_meta)
        elif btype == "list":
            items = [str(x).strip() for x in (block.get("items") or []) if str(x).strip()]
            if not items:
                continue
            ordered = bool(block.get("ordered", False))
            last = None
            for idx, item in enumerate(items, start=1):
                paragraph = doc.add_paragraph(style="Body")
                paragraph.paragraph_format.first_line_indent = Pt(0)
                paragraph.paragraph_format.left_indent = Pt(28)
                prefix = f"{idx}. " if ordered else "· "
                paragraph.add_run(prefix + item)
                last = paragraph
            if last is not None:
                _append_citation_marks(last, cite_ids, citation_meta)
        elif btype == "table":
            from app.services.org_diagram import render_org_table
            diagram = render_org_table(block)
            if diagram:
                from docx.shared import Inches
                org_caption=doc.add_paragraph("拟定岗位组织关系图（人员落实情况见资源核对表）", style="Figure Caption")
                org_caption.paragraph_format.keep_with_next=True
                from PIL import Image
                with Image.open(diagram) as picture:
                    width_px,height_px=picture.size
                diagram.seek(0)
                # Keep even a 24-post indented chart inside the printable page.
                width_in=min(6.0,8.0*width_px/height_px)
                doc.add_paragraph().add_run().add_picture(diagram, width=Inches(width_in))
            headers = [str(x) for x in (block.get("headers") or [])]
            if not headers:
                continue
            caption = str(block.get("caption") or "").strip()
            caption_paragraph = None
            if caption:
                caption_paragraph = doc.add_paragraph(caption, style="Figure Caption")
                caption_paragraph.paragraph_format.keep_with_next = True
            table = doc.add_table(rows=1, cols=len(headers))
            table.style = "Table Grid"
            # 长表续页保留列名，单项设备/成果记录优先在同页完整显示。
            from docx.oxml import OxmlElement
            header_props = table.rows[0]._tr.get_or_add_trPr()
            header_props.append(OxmlElement('w:tblHeader'))
            for col, header in enumerate(headers):
                cell = table.rows[0].cells[col]
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                paragraph = cell.paragraphs[0]
                paragraph.style = doc.styles["Table Text"]
                paragraph.paragraph_format.keep_with_next = True
                run = paragraph.add_run(header)
                run.bold = True
            for row in block.get("rows") or []:
                values = list(row) if isinstance(row, list) else []
                record = table.add_row()
                record._tr.get_or_add_trPr().append(OxmlElement('w:cantSplit'))
                cells = record.cells
                for col in range(min(len(headers), len(cells))):
                    cell = cells[col]
                    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                    paragraph = cell.paragraphs[0]
                    paragraph.style = doc.styles["Table Text"]
                    paragraph.add_run(str(values[col]) if col < len(values) else "")
            if cite_ids:
                # D36：表格引用原先在表格下方单独成行（引用孤行）。表题存在时并入表题
                # （中文表格“表题[注]”惯例）；无表题时写成带标签的来源注，仍不出现只含
                # 引用标的独立行。
                if caption_paragraph is not None:
                    _append_citation_marks(caption_paragraph, cite_ids, citation_meta)
                else:
                    paragraph = doc.add_paragraph(style="Figure Caption")
                    paragraph.add_run("资料来源：")
                    _append_citation_marks(paragraph, cite_ids, citation_meta)
        elif btype in ('equation', 'diagram'):
            from app.services.method_assets import validate_frozen
            from app.services.method_asset_render import append_equation, diagram_text_lines, render_diagram
            from docx.shared import Inches
            asset = validate_frozen(block)
            caption = doc.add_paragraph(block['caption'], style='Figure Caption')
            caption.paragraph_format.keep_with_next = True
            paragraph = doc.add_paragraph()
            paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
            if btype == 'equation':
                append_equation(paragraph, block)
                doc.add_paragraph(asset['variables'], style='Table Text')
            else:
                picture = render_diagram(block)
                if picture is None:
                    # 服务端无中文字体：图解降级为文字，导出继续，不整份失败。
                    paragraph.add_run('；'.join(diagram_text_lines(block)))
                else:
                    paragraph.add_run().add_picture(picture, width=Inches(5.7))
            doc.add_paragraph(block['applicability'], style='Body')
            reference=doc.add_paragraph('方法参考：',style='Table Text')
            if asset['source'].startswith(('https://','http://')):
                from docx.oxml import OxmlElement
                link=OxmlElement('w:hyperlink')
                link.set(qn('r:id'),reference.part.relate_to(asset['source'],RT.HYPERLINK,is_external=True))
                run=OxmlElement('w:r');props=OxmlElement('w:rPr')
                color=OxmlElement('w:color');color.set(qn('w:val'),'0563C1');props.append(color)
                underline=OxmlElement('w:u');underline.set(qn('w:val'),'single');props.append(underline)
                run.append(props);text=OxmlElement('w:t');text.text=asset['source_title'];run.append(text)
                link.append(run);reference._p.append(link)
            else:
                reference.add_run(asset['source_title']+'；'+asset['source'])
            _append_citation_marks(doc.paragraphs[-1], cite_ids, citation_meta)
        elif btype in ("image", "figure"):
            caption = str(block.get("caption") or "").strip()
            text = "图片待插入" + (f"：{caption}" if caption else "")
            doc.add_paragraph(text, style="Figure Caption")
        # 其他未知块类型：不编造内容，跳过


_CJK_RE = re.compile(r"[一-鿿]")


def _lot_label(lot: Lot | None) -> str:
    """D44/A5：封面的标段名。

    源数据里的标段名可能是英文占位（如 “Lot A river survey”），不适合出现在中文
    技术标封面上。有中文名/中文编码就用；取不到中文时给中性中文占位，不臆造名称。
    """
    if lot is None:
        return "（未指定标段）"
    for candidate in (getattr(lot, "name", ""), getattr(lot, "code", "")):
        text = str(candidate or "").strip()
        if text and _CJK_RE.search(text):
            return text
    return "本项目标段（原资料标段名称为非中文占位，待按招标文件补正）"


def _render_cover(doc: Document, project: Project, lot: Lot | None, now: datetime) -> None:
    doc.add_paragraph("POC 技术标样稿", style="Cover Title")
    doc.add_paragraph("（非正式投标文件 / 审阅草稿）", style="Cover Subtitle")
    doc.add_paragraph(f"项目名称：{project.name}", style="Cover Meta")
    doc.add_paragraph(f"标段：{_lot_label(lot)}", style="Cover Meta")
    doc.add_paragraph("投标单位：（未填写）", style="Cover Meta")
    doc.add_paragraph(f"日期：{now.year}年{now.month}月{now.day}日", style="Cover Meta")
    doc.add_paragraph(DISCLAIMER, style="Notice")
    doc.add_page_break()


def _enable_field_update_on_open(doc: Document) -> None:
    """D44/A4 补：设置 updateFields，让 Word 打开时刷新目录域（视觉项 3-10）。

    此设置只是请求客户端刷新，不证明客户端已经更新。导出还写入真实章节
    导航缓存，使未刷新域的阅读器也有可用目录；页码由分页引擎更新。
    """
    settings_el = doc.settings.element
    if settings_el.find(qn("w:updateFields")) is not None:
        return
    node = OxmlElement("w:updateFields")
    node.set(qn("w:val"), "true")
    settings_el.append(node)


def _render_toc(doc: Document) -> None:
    doc.add_paragraph("目录", style="TOC Title")
    paragraph = doc.add_paragraph(style="Body")
    paragraph.paragraph_format.first_line_indent = Pt(0)
    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
    add_field(paragraph, 'TOC \\o "1-3" \\h \\z \\u', "")
    doc.add_page_break()


def _render_chapter(
    doc: Document,
    chapter: Chapter,
    number: str,
    revision: ChapterRevision | None,
    mode: str,
    citation_meta: dict[str, dict],
) -> None:
    level = max(1, min(3, int(chapter.level or 1)))
    if level == 1:
        title = f"第{number}章 {chapter.title}"
    else:
        title = f"{number} {chapter.title}"
    heading = doc.add_paragraph(title, style=f"Heading {level}")
    if level == 1:
        # D44/A1 续：一级章一律另起页（视觉项 3-7）。与 _add_section_title 同一
        # 手法：用段前分页而不是在章前插一个只含分页符的空段落，避免整页空白。
        heading.paragraph_format.page_break_before = True

    blocks, claims, questions = _content(revision)
    if not _has_body(revision):
        _add_plain(doc, "本章待编写")
        return

    _render_blocks(doc, blocks, claims, citation_meta)

    issues = (
        issue_state.normalize_issues(revision.issues or []) if revision is not None else []
    )
    # R4：不再按 code 整体隐藏 PROFESSIONAL_REVIEW。隐藏的只是面向模型的修复指令
    # 长文本（_issue_visible_text），业务问题条目、所在块与当前状态仍必须可见，
    # 渲染过滤不得减少真实未解决问题数量。
    appendix_issues = list(issues)
    if mode == MODE_REVIEW_DRAFT and (questions or appendix_issues):
        heading = doc.add_paragraph("本章待确认事项", style="Heading 2")
        # 小节标题不得单独留在页脚（下面没有任何条目）。
        heading.paragraph_format.keep_with_next = True
        # D44/A2：去重 + 分层 + 按块号排序 + 中文化内部代码，见 _render_pending_items。
        _render_pending_items(doc, questions, appendix_issues)


def _render_coverage(
    doc: Document,
    project: Project,
    ordered: list[tuple[Chapter, str]],
    revisions: dict[UUID, ChapterRevision],
    coverage: dict,
    citation_count: int,
    word_count: int,
    subsection_total: int = 0,
) -> None:
    _add_section_title(doc, "本次覆盖范围说明")
    doc.add_paragraph(
        "本文件是 POC 审阅草稿（review_draft），不是正式投标文件，不得直接用于投标。",
        style="Notice",
    )
    doc.add_paragraph("", style="Body")

    total = len(ordered)
    generated = [
        (ch, num)
        for ch, num in ordered
        if _has_body(revisions.get(ch.id))
    ]
    missing = [
        (ch, num)
        for ch, num in ordered
        if not _has_body(revisions.get(ch.id))
    ]

    structure_note = (
        f"，另有 {subsection_total} 个二级小节（标题已包含在一级章节正文内，不单独成节）。"
        if subsection_total
        else "。"
    )
    _add_plain(doc, f"一、目录结构：共 {total} 个一级章节" + structure_note, indent=False)
    for ch, num in ordered:
        _add_plain(doc, f"    {num}. {ch.title}", indent=False)
    _add_plain(doc, "", indent=False)
    _add_plain(doc, f"二、已生成正文：{len(generated)} 个一级章节。", indent=False)
    for ch, num in generated:
        _add_plain(doc, f"    {num}. {ch.title}", indent=False)
    if not generated:
        _add_plain(doc, "    （无）", indent=False)
    _add_plain(doc, "", indent=False)
    _add_plain(
        doc,
        f"三、未生成正文：{len(missing)} 个一级章节（对应章节正文处标注“待编写”）。",
        indent=False,
    )
    for ch, num in missing:
        _add_plain(doc, f"    {num}. {ch.title}", indent=False)
    if not missing:
        _add_plain(doc, "    （无）", indent=False)
    _add_plain(doc, "", indent=False)

    # 招标文件结构覆盖：评标办法 2.2.4(2) 评分项 + 投标文件格式章节（按 compute_coverage 实际值）
    structure = coverage.get("tender_structure") or {}
    scoring_total = int(structure.get("scoring_total") or 0)
    scoring_covered = int(structure.get("scoring_covered") or 0)
    format_total = int(structure.get("format_total") or 0)
    format_covered = int(structure.get("format_covered") or 0)
    contents_total = int(structure.get("contents_total") or 0)
    contents_covered = int(structure.get("contents_covered") or 0)
    if scoring_total or format_total or contents_total:
        parts = []
        if scoring_total:
            parts.append(f"评标办法 {scoring_total} 个评分项，已覆盖 {scoring_covered}")
        else:
            parts.append("评标办法评分项：结构未识别，覆盖率不可用")
        if format_total:
            parts.append(f"投标文件格式 {format_total} 项，已覆盖 {format_covered}")
        else:
            parts.append("投标文件格式：结构未识别，覆盖率不可用")
        if contents_total:
            parts.append(f"方案内容清单 {contents_total} 项，已覆盖 {contents_covered}")
        _add_plain(doc, "四、招标文件结构覆盖：" + "；".join(parts) + "。", indent=False)
        for item in structure.get("scoring_uncovered") or []:
            title = str(item.get("title") or "").strip()
            page = str(item.get("source_page_label") or "").strip()
            suffix = f"（来源 {page}）" if page else ""
            _add_plain(doc, f"    - 未覆盖评分项：{title}{suffix}", indent=False)
        for item in structure.get("format_uncovered") or []:
            title = str(item.get("title") or "").strip()
            page = str(item.get("source_page_label") or "").strip()
            suffix = f"（来源 {page}）" if page else ""
            _add_plain(doc, f"    - 未覆盖格式项：{title}{suffix}", indent=False)
    else:
        _add_plain(
            doc,
            "四、招标文件结构覆盖：未识别到评标办法评分项/投标文件格式结构，"
            "当前目录按模型规划或历史结构生成。",
            indent=False,
        )
    _add_plain(doc, "", indent=False)

    technical_total = int(coverage.get("technical_total") or 0)
    covered = int(coverage.get("covered") or 0)
    if technical_total:
        _add_plain(
            doc,
            f"五、技术标评分项覆盖：{covered}/{technical_total} 条"
            f"（未覆盖 {len(coverage.get('uncovered') or [])} 条）。",
            indent=False,
        )
    else:
        _add_plain(
            doc,
            "五、技术标评分项覆盖：结构未识别或未抽取到技术标评分项，覆盖率不可用；"
            "不得按“0/0”理解为全部通过。",
            indent=False,
        )
    for item in coverage.get("uncovered") or []:
        quote = str(item.get("quote") or "").strip()
        quote = quote[:120] + ("…" if len(quote) > 120 else "")
        _add_plain(doc, f"    - 未覆盖：{quote}", indent=False)
    _add_plain(doc, "", indent=False)
    _add_plain(
        doc,
        "六、非技术标评分项（不由本技术标章节响应）："
        f"商务/资信 {int(coverage.get('commercial_count') or 0)} 条、"
        f"报价 {int(coverage.get('price_count') or 0)} 条、"
        f"评标规则 {int(coverage.get('rules_count') or 0)} 条。",
        indent=False,
    )
    _add_plain(
        doc,
        "    商务/资信由商务分册响应；报价由报价文件响应；评标规则按评标办法执行。",
        indent=False,
    )
    _add_plain(doc, "", indent=False)
    _add_plain(
        doc,
        f"七、审查线索：引用来源 {citation_count} 条（见附录）；正文约 {word_count} 字。",
        indent=False,
    )
    _add_plain(doc, "", indent=False)
    _add_plain(doc, f"导出项目：{project.name}", indent=False)
    _add_plain(doc, "模板：院技术标模板（POC 版式，仅提炼样式）", indent=False)
    _add_plain(doc, "声明：本文件为 POC 审阅草稿，非正式投标文件。", indent=False)


_VIRTUAL_PAGE_RE = re.compile(r"^虚拟页\s*(\d+)$")
_AFTER_PAGE_RE = re.compile(r"^(?:tbl|tab|table)\s*([0-9]+)\s*/\s*p\s*([0-9]+)\s*后$", re.IGNORECASE)
_PAGE_ONLY_RE = re.compile(r"^第?\s*([0-9]+)\s*页?$")


def _page_location(source: dict | None) -> str:
    """D44/A5：引用定位语统一成中文句式。

    源数据里的 printed_page 有机器串（“tbl0005/p2690后”“虚拟页13”），直接套
    “第 {page} 页”会得到“第 tb10005/p2690后 页”；此处按形态展开成人话。
    """
    title = str((source or {}).get("document_title") or "（未命名资料）")
    if not source:
        return f"《{title}》页码未标注"
    raw = str(source.get("printed_page") or source.get("page_no") or "").strip()
    if not raw:
        return f"《{title}》页码未标注"
    match = _VIRTUAL_PAGE_RE.match(raw)
    if match:
        return f"《{title}》第 {match.group(1)} 页（虚拟页码，非原文件页码）"
    match = _AFTER_PAGE_RE.match(raw)
    if match:
        return f"《{title}》表格 {match.group(1)}（原文段落 {match.group(2)} 之后，非页码）"
    match = _PAGE_ONLY_RE.match(raw)
    if match:
        return f"《{title}》第 {match.group(1)} 页"
    return f"《{title}》第 {raw} 页"


def _render_appendix(
    doc: Document,
    source_order: list[str],
    citation_meta: dict[str, dict],
    source_index: dict[str, dict],
) -> None:
    _add_section_title(doc, "附录：引用来源（审阅草稿）")
    if not source_order:
        _add_plain(doc, "本次导出未包含引用来源。")
        return
    _add_plain(
        doc,
        "以下编号与正文 [n] 角标对应；页码为招标文件原始页码（有印刷页码时优先显示印刷页码）。"
        "按“原文摘录（可回查页码）”与“作者概括（指出来源页）”分组展示。",
        indent=False,
    )
    groups = (
        ("verbatim", "一、原文摘录（逐字，可回查页码）"),
        ("paraphrase", "二、作者概括（非逐字原文，已指出来源页）"),
    )
    for quote_type, heading in groups:
        # D44/A3：同一来源可能对应多条不同引文；旧实现逐条打印，导致同一 [n] 号
        # 下出现多条不同引文（D43 的 [14] 重号）。改为“一源一号”分组：编号只在首行
        # 出现一次，其余同源引文以“同源另段引文”续列，保证编号唯一且能与正文角标对应。
        rows = []
        for sid in source_order:
            info = citation_meta.get(sid, {})
            candidates = info.get("items") or [
                {"quote": info.get("quote") or "", "quote_type": info.get("quote_type", "verbatim")}
            ]
            quotes: list[str] = []
            matched = False
            for item in candidates:
                if str(item.get("quote_type") or "verbatim") != quote_type:
                    continue
                matched = True
                quote = str(item.get("quote") or "").strip()
                if len(quote) > 1000:
                    quote = quote[:1000] + "…"
                if quote and quote not in quotes:
                    quotes.append(quote)
            if matched:
                rows.append((sid, info, quotes))
        if not rows:
            continue
        _add_plain(doc, heading, indent=False)
        for sid, info, quotes in rows:
            source = source_index.get(sid)
            number = info.get("number", "")
            location = _page_location(source) if source else f"（来源块缺失，ID：{sid}）"
            if not quotes:
                _add_plain(doc, f"[{number}] {location}", indent=False)
                continue
            for index, quote in enumerate(quotes):
                lead = f"[{number}] {location}" if index == 0 else f"[{number}] 同源另段引文"
                if quote_type == "verbatim":
                    text = f"{lead}：“{quote}”"
                else:
                    text = f"{lead}：作者概括——{quote}"
                _add_plain(doc, text, indent=False)
        _add_plain(doc, "", indent=False)


_WEB_NAV_PATTERNS = (
    re.compile(r"字体\s*[:：]\s*【[^】]*】(?:\s*【[^】]*】)*"),
    re.compile(r"\[?\s*打印本页\s*\]?"),
    re.compile(r"\[?\s*关闭窗口\s*\]?"),
    re.compile(r"\[?\s*返回顶部\s*\]?"),
    re.compile(r"\[?\s*分享到\s*\]?"),
    re.compile(r"(?:上一篇|下一篇)\s*[:：]?\s*$"),
    re.compile(r"责任编辑\s*[:：]\s*\S*"),
    re.compile(r"信息来源\s*[:：]\s*\S*"),
    re.compile(r"浏览次数\s*[:：]?\s*[0-9]*"),
    re.compile(r"当前位置\s*[:：]\s*\S*"),
    re.compile(r"首页\s*[>›»]\s*\S*"),
)
# 网页正文常被一起抓进来的导航/版权尾串（整行命中即丢弃，不做子串替换以免误删正文）。
_WEB_NAV_LINE_RES = (
    re.compile(r"^(?:字体|打印|关闭|收藏|分享|上一篇|下一篇|责任编辑|信息来源|浏览次数|当前位置)"),
    re.compile(r"^(?:版权所有|主办单位|网站标识码|ICP备|京ICP|沪ICP|粤ICP|川ICP)"),
    re.compile(r"^[>\s›»/|·]+$"),
)


def _strip_web_boilerplate(text: str) -> str:
    """D44/A4：剥离网页导航文字（“字体：【大 中 小】打印本页”一类），规则通用。"""
    value = str(text or "")
    if not value:
        return ""
    value = value.replace("　", " ").replace("\xa0", " ")
    lines = []
    for line in re.split(r"[\r\n]+", value):
        stripped = line.strip()
        if not stripped:
            continue
        # 先按通用样式剥掉导航片段（“字体：【大 中 小】打印本页”常与正文同一行），
        # 只剩纯导航/版权信息时才丢弃整行，避免把同行正文一起删掉。
        for pattern in _WEB_NAV_PATTERNS:
            stripped = pattern.sub("", stripped)
        stripped = re.sub(r"\s{2,}", " ", stripped).strip(" ：:·|")
        if not stripped:
            continue
        if len(stripped) <= 20 and any(
            pattern.search(stripped) for pattern in _WEB_NAV_LINE_RES
        ):
            continue
        lines.append(stripped)
    return " ".join(lines)


def _render_public_sources_appendix(
    doc: Document,
    ordered: list[tuple[Chapter, str]],
    revisions: dict[UUID, ChapterRevision],
) -> None:
    """D19：公开资料来源附录（仅工程概况型章节且本次确有取证时输出）。

    口径：公开资料一律候选（candidate），未人工核对；只用于区域背景。
    """
    entries: list[tuple[str, dict]] = []
    for chapter, _ in ordered:
        revision = revisions.get(chapter.id)
        if revision is None:
            continue
        content = revision.content_json or {}
        for item in content.get("public_sources") or []:
            if isinstance(item, dict) and item.get("id"):
                entries.append((chapter.title, item))
    if not entries:
        return
    _add_section_title(doc, "附录：公开资料来源（区域背景取证，候选未确认）")
    _add_plain(
        doc,
        "以下来源由只读检索工具取得，状态均为候选（candidate），尚未人工核对原页面；"
        "仅用于工程概况区域背景（位置境域/地形地貌/气候/水文/资源/社会经济），"
        "不得替代招标文件对工程规模、工期、金额等合同事实的规定。引用前请人工打开原 URL 核对。",
        indent=False,
    )
    for index, (chapter_title, item) in enumerate(entries, start=1):
        status = str(item.get("status") or "candidate")
        status_label = {"candidate": "候选（未确认）", "confirmed": "已人工确认", "rejected": "已驳回"}.get(
            status, status
        )
        cited = "正文已引用" if item.get("cited") else "正文未引用"
        org = str(item.get("org") or "（未标注机构）")
        year = str(item.get("stat_year") or "（未标注统计年份）")
        _add_plain(
            doc,
            f"[公开{index}] {org}《{item.get('title') or '（未命名）'}》"
            f"（{chapter_title}）：统计年份 {year}；状态 {status_label}；{cited}",
            indent=False,
        )
        _add_plain(doc, f"URL：{item.get('url') or ''}", indent=False)
        fetched = str(item.get("fetched_at") or "")[:19].replace("T", " ")
        if fetched:
            _add_plain(doc, f"获取时间：{fetched}", indent=False)
        excerpt = _strip_web_boilerplate(str(item.get("excerpt") or ""))
        if excerpt:
            _add_plain(doc, f"摘录：{excerpt[:300]}", indent=False)
        _add_plain(doc, "", indent=False)


def _word_count(blocks: list[dict]) -> int:
    return cg._word_count(blocks)


def _safe_filename(project_name: str, mode: str, now: datetime) -> str:
    label = MODE_LABEL.get(mode, mode)
    raw = f"{project_name}-技术标-{label}-{now:%Y%m%d-%H%M%S}.docx"
    raw = _FILENAME_BAD.sub("_", raw).strip() or f"技术标-{label}.docx"
    if len(raw) > 180:
        stem, dot, ext = raw.rpartition(".")
        raw = stem[:170] + dot + ext
    return raw


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def create_export(
    db,
    user: User,
    project: Project,
    mode: str,
    *,
    expected_snapshot: dict | None = None,
    revision_selection: dict[UUID, UUID] | None = None,
) -> dict:
    if mode not in SUPPORTED_MODES:
        raise err("EXPORT_MODE_INVALID", "导出模式只能是 review_draft 或 reviewed_sample", 422)
    if mode == MODE_REVIEWED_SAMPLE:
        raise err(
            "EXPORT_MODE_UNSUPPORTED",
            "POC 未实现 reviewed_sample（已审样稿）：需要全部包含章节审批有效，审批流下一轮实现",
            422,
        )

    # D12：正文以一级章节为单位渲染；二级小节的标题由一级章节正文 blocks 提供。
    all_chapters = cg.active_chapters(db, project.id)
    ordered = ordered_chapters(db, project.id, level1_only=True, chapters=all_chapters)
    if not ordered:
        raise err("NO_OUTLINE", "项目还没有技术标目录，请先在 P04 生成目录", 409)

    chapter_ids = [ch.id for ch, _ in ordered]
    revisions = select_export_revisions(db, chapter_ids, project.tenant_id, revision_selection)
    # D17：导出快照绑定“同一 revision 集 + 同一问题单”；不一致直接 422，防旧问题单混入
    snapshot = issue_state.revision_snapshot(list(revisions.values()))
    matched, reason = issue_state.snapshot_matches(expected_snapshot, snapshot)
    if not matched:
        raise err(
            "EXPORT_SNAPSHOT_MISMATCH",
            f"导出快照不一致：{reason}；请刷新后重新导出，禁止混用旧问题单/旧引用。",
            422,
            {"current_snapshot": snapshot, "expected_snapshot": expected_snapshot},
        )
    # 覆盖率按全部 active 章节计算（二级小节中也承载格式项/要求映射），但正文不渲染二级
    coverage = outline_plan.compute_coverage(db, project.id, all_chapters)
    subsection_total = len([ch for ch in all_chapters if ch.parent_id is not None])
    source_order, citation_meta = collect_citations(ordered, revisions)
    source_index = _source_index(db, project.id, source_order)
    lot = (
        db.query(Lot)
        .filter(Lot.project_id == project.id, Lot.tenant_id == project.tenant_id)
        .order_by(Lot.created_at)
        .first()
    )

    now_local = datetime.now()
    export_id = uuid4()

    doc = Document(str(ensure_template()))
    _clear_body(doc)
    _render_cover(doc, project, lot, now_local)
    _render_toc(doc)

    for chapter, number in ordered:
        _render_chapter(
            doc,
            chapter,
            number,
            revisions.get(chapter.id),
            mode,
            citation_meta,
        )

    all_blocks: list[dict] = []
    for chapter, _ in ordered:
        blocks, _, _ = _content(revisions.get(chapter.id))
        all_blocks.extend(blocks)
    word_count = _word_count(all_blocks)

    _render_coverage(
        doc,
        project,
        ordered,
        revisions,
        coverage,
        len(source_order),
        word_count,
        subsection_total,
    )
    _render_appendix(doc, source_order, citation_meta, source_index)
    _render_public_sources_appendix(doc, ordered, revisions)
    from app.services.docx_toc import populate
    toc_manifest = populate(doc)

    props = doc.core_properties
    props.title = f"{project.name} 技术标 POC 审阅草稿"
    props.subject = "POC 审阅草稿（非正式投标文件）"
    props.author = "技术标 POC"
    props.comments = DISCLAIMER
    props.identifier = str(export_id)
    props.created = now_local

    project_dir = export_root() / str(project.id)
    project_dir.mkdir(parents=True, exist_ok=True)
    file_path = project_dir / f"{export_id}.docx"
    _enable_field_update_on_open(doc)
    doc.save(str(file_path))

    data = file_path.read_bytes()
    sha256 = hashlib.sha256(data).hexdigest()
    file_name = _safe_filename(project.name, mode, now_local)

    generated = [
        {
            "id": str(ch.id),
            "title": ch.title,
            "revision": revisions[ch.id].revision,
            "revision_id": str(revisions[ch.id].id),
        }
        for ch, _ in ordered
        if _has_body(revisions.get(ch.id))
    ]
    missing = [
        {"id": str(ch.id), "title": ch.title}
        for ch, _ in ordered
        if not _has_body(revisions.get(ch.id))
    ]
    structure = coverage.get("tender_structure") or {}
    manifest = {
        "mode": mode,
        "mode_label": MODE_LABEL.get(mode, mode),
        "non_official": True,
        "disclaimer": DISCLAIMER,
        "render_mode": "level1",
        "toc": toc_manifest,
        "template": "院技术标模板.docx",
        # chapter_total / generated / missing 均按“渲染的一级章节”统计；
        # active_chapter_total + subsection_total 用于说明完整目录（含二级小节）。
        "chapter_total": len(ordered),
        "active_chapter_total": len(all_chapters),
        "subsection_total": subsection_total,
        "generated_count": len(generated),
        "missing_count": len(missing),
        "generated_chapters": generated,
        "revision_selection_mode": "explicit_overrides" if revision_selection else "latest",
        "revision_selection": {
            str(cid): str(rid) for cid, rid in (revision_selection or {}).items()
        },
        "missing_chapters": missing,
        "technical_total": int(coverage.get("technical_total") or 0),
        "technical_covered": int(coverage.get("covered") or 0),
        "technical_uncovered": len(coverage.get("uncovered") or []),
        "structure_scoring_total": int(structure.get("scoring_total") or 0),
        "structure_scoring_covered": int(structure.get("scoring_covered") or 0),
        "structure_format_total": int(structure.get("format_total") or 0),
        "structure_format_covered": int(structure.get("format_covered") or 0),
        "structure_contents_total": int(structure.get("contents_total") or 0),
        "structure_contents_covered": int(structure.get("contents_covered") or 0),
        "commercial_count": int(coverage.get("commercial_count") or 0),
        "price_count": int(coverage.get("price_count") or 0),
        "rules_count": int(coverage.get("rules_count") or 0),
        "citation_count": len(source_order),
        "word_count": word_count,
        "generated_at": now_local.isoformat(timespec="seconds"),
        "snapshot": snapshot,
    }

    job = ExportJob(
        id=export_id,
        tenant_id=user.tenant_id,
        project_id=project.id,
        mode=mode,
        status="succeeded",
        file_name=file_name,
        file_path=str(file_path),
        sha256=sha256,
        size_bytes=len(data),
        coverage_manifest=manifest,
        snapshot=snapshot,
        created_by=user.id,
    )
    db.add(job)
    audit.record(
        db,
        user,
        "project.export",
        "project",
        project.id,
        {
            "export_id": str(export_id),
            "mode": mode,
            "file_name": file_name,
            "sha256": sha256,
            "size_bytes": len(data),
            "render_mode": "level1",
            "chapter_total": len(ordered),
            "active_chapter_total": len(all_chapters),
            "subsection_total": subsection_total,
            "generated_count": len(generated),
            "missing_count": len(missing),
            "citation_count": len(source_order),
            "technical_total": manifest["technical_total"],
            "technical_covered": manifest["technical_covered"],
            "non_official": True,
            "revision_selection": manifest["revision_selection"],
        },
    )
    db.commit()
    db.refresh(job)
    return serialize_export(job)


def serialize_export(job: ExportJob) -> dict:
    return {
        "id": str(job.id),
        "project_id": str(job.project_id),
        "mode": job.mode,
        "mode_label": MODE_LABEL.get(job.mode, job.mode),
        "status": job.status,
        "file_name": job.file_name,
        "size_bytes": job.size_bytes,
        "sha256": job.sha256,
        "download_url": f"/api/v1/exports/{job.id}/download",
        "coverage_manifest": job.coverage_manifest or {},
        "snapshot": job.snapshot or {},
        "created_at": job.created_at.isoformat() if job.created_at else None,
    }


def list_exports(db, project_id: UUID) -> list[dict]:
    rows = (
        db.query(ExportJob)
        .filter(ExportJob.project_id == project_id)
        .order_by(ExportJob.created_at.desc())
        .all()
    )
    return [serialize_export(row) for row in rows]


def get_export_or_404(db, export_id: UUID) -> ExportJob:
    job = db.query(ExportJob).filter(ExportJob.id == export_id).first()
    if job is None:
        raise err("NOT_FOUND", "导出记录不存在", 404)
    return job

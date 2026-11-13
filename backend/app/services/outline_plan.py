"""P04 真实技术标目录规划（D9）。

与 D8 固定 3 章不同：本模块按“评分项 + 强制目录要求 + 标准章节库”规划 8~15 个
一级章节（可含二级），服务端校验章节数 6~20、要求白名单、一级标题唯一，并输出
评分项覆盖矩阵（未覆盖项必须返回，不能静默忽略）。

重新生成目录时不物理删除旧章节：旧草稿章节置 archived=True、order_no 移出正常区间，
其正文版本（ChapterRevision）原样保留；已确认目录返回 409 OUTLINE_CONFIRMED。
"""
from __future__ import annotations

import difflib
import json
import re
from uuid import UUID

from sqlalchemy.orm import Session

from app.errors import err
from app.llm import LLMError
from app.models import (
    Chapter,
    ChapterPlanHistory,
    ChapterRevision,
    Document,
    DocumentVersion,
    Project,
    RequirementRevision,
    SourceBlock,
    User,
)
from app.services import audit
from app.services import chapter_generation as cg
from app.services import scoring_classify
from app.services import tender_structure
from app.services import document_policy
from app.services import skills as skill_service
from app.services import proposal_requirements
from app.services.sections import load_block_sections

PROMPT_VERSION = "d9-v1"
MIN_CHAPTERS = 6
MAX_CHAPTERS = 20
TARGET_LEVEL1_MIN = 8
TARGET_LEVEL1_MAX = 15
DEMO_CHAPTERS = 3

_DIRECTORY_KEYWORDS = (
    "目录",
    "章节",
    "装订",
    "编排",
    "顺序",
    "格式",
    "封面",
    "评分索引",
    "投标文件格式",
)

# A2 标准章节库（水利勘察设计服务类技术标）；applies_to="*" 表示通用
STANDARD_CHAPTER_LIBRARY = [
    {
        "key": "understanding",
        "title": "项目理解与建设条件",
        "objective": "说明项目背景、建设范围、自然与建设条件，以及投标人对任务的理解。",
        "applies_to": ["*"],
    },
    {
        "key": "survey",
        "title": "勘察工作方案（测量/地质勘察/试验）",
        "objective": "说明测量、地质勘察、试验检测的工作内容、方法、设备与工作量。",
        "applies_to": ["*"],
    },
    {
        "key": "hydrology",
        "title": "水文与专业分析",
        "objective": "说明水文计算、专业分析依据与方法，给出关键分析结论。",
        "applies_to": ["*"],
    },
    {
        "key": "technical_route",
        "title": "设计技术路线与方案比选",
        "objective": "说明总体设计思路、技术路线、方案比选过程与推荐方案。",
        "applies_to": ["*"],
    },
    {
        "key": "difficulties",
        "title": "工程重点难点及对策",
        "objective": "识别本工程重点难点，逐项给出可落地的技术与管理对策。",
        "applies_to": ["*"],
    },
    {
        "key": "design_river",
        "title": "河道治理专业设计方案",
        "objective": "河道治理工程的总体布置、断面、护岸、疏浚与建筑物设计。",
        "applies_to": ["river"],
    },
    {
        "key": "design_reservoir",
        "title": "水库除险加固专业设计方案",
        "objective": "大坝、溢洪道、放水设施等除险加固设计。",
        "applies_to": ["reservoir"],
    },
    {
        "key": "design_irrigation",
        "title": "灌区改造专业设计方案",
        "objective": "渠系、渠系建筑物、量水与灌区信息化改造设计。",
        "applies_to": ["irrigation"],
    },
    {
        "key": "design_water_supply",
        "title": "供水工程专业设计方案",
        "objective": "取水、输水、净水与配水工程设计。",
        "applies_to": ["water_supply"],
    },
    {
        "key": "quality",
        "title": "质量保证体系与成果审查",
        "objective": "质量目标、三校两审、成果审查与质量责任落实。",
        "applies_to": ["*"],
    },
    {
        "key": "schedule",
        "title": "进度计划与人员组织",
        "objective": "进度安排、关键节点、人员配置与组织保障。",
        "applies_to": ["*"],
    },
    {
        "key": "followup",
        "title": "后续服务与配合承诺",
        "objective": "施工配合、设计变更、验收与后续技术服务承诺。",
        "applies_to": ["*"],
    },
    {
        "key": "delivery",
        "title": "成果交付与档案管理",
        "objective": "成果清单、交付标准、份数与档案管理。",
        "applies_to": ["*"],
    },
    {
        "key": "safety",
        "title": "安全、环保与水保措施",
        "objective": "勘察设计过程的安全、环保与水土保持措施（评分项涉及时选用）。",
        "applies_to": ["*"],
    },
    {
        "key": "cost",
        "title": "投资估算与经济评价",
        "objective": "投资估算编制依据、成果与经济评价（评分项涉及时选用）。",
        "applies_to": ["*"],
    },
]


# ---------------------------------------------------------------------------
# D11：招标结构优先的目录规划
# ---------------------------------------------------------------------------

D11_PROMPT_VERSION = "d11-v1"
LEVEL1_TARGET_LENGTH = 3200
LEVEL2_TARGET_LENGTH = 800
MAX_SUBSECTIONS_PER_CHAPTER = 8
MAX_REQUIREMENTS_PER_CHAPTER = 20
MAX_REQUIREMENTS_PER_CHILD = 5

# 历史方案结构参考（仅结构，不复制内容）。
# 来源：docs/data/中标项目参考/2025.11.13 A1 凯运+威远县越溪河防洪治理工程勘察设计/
#   七、勘察设计方案（5点）.docx
HISTORICAL_STRUCTURE_SOURCE = (
    "docs/data/中标项目参考/2025.11.13 A1 凯运+威远县越溪河防洪治理工程勘察设计/"
    "七、勘察设计方案（5点）.docx"
)
HISTORICAL_STRUCTURE = {
    "org": [
        "组织机构设置（框图）",
        "岗位职责",
        "工作机制",
        "拟投入的勘察设计人员",
        "保密保障",
    ],
    "scheme": [
        "工程概况",
        "勘察设计范围与内容",
        "勘察设计依据与工作目标",
        "勘察设计说明和方案",
        "后续服务",
    ],
    "quality": [
        "质量保证体系",
        "质量目标",
        "质量控制措施",
        "勘察设计安全保证措施",
    ],
    "schedule": [
        "进度计划安排及编制原则",
        "进度保证措施",
    ],
    "difficulty": [
        "测绘工作重点、难点",
        "勘察工作重点、难点",
        "设计工作重点、难点",
    ],
}

# 评分描述 → 二级小节标题（“评审因素”列的子项，不是正文内容）
SCORING_SUBITEM_RULES = {
    "org": [
        ("组织机构", "组织机构设置"),
        ("岗位职责", "岗位职责"),
        ("工作机制", "工作机制"),
    ],
    "scheme": [
        ("内容完整", "勘察设计方案内容完整性"),
        ("方案科学", "勘察设计方案科学性与可操作性"),
        ("勘察设备", "勘察设备配置"),
    ],
    "quality": [
        ("质量保证体系", "质量保证体系"),
        ("质量控制措施", "质量控制措施"),
    ],
    "schedule": [
        ("进度合理", "进度计划安排的合理性"),
        ("保障措施", "进度保障措施"),
    ],
    "difficulty": [
        ("重点、难点分析", "重点、难点识别与分析"),
        ("相应对策", "重点、难点应对对策"),
    ],
}

GENERIC_SUBITEMS = {
    "org": ["项目组织机构", "岗位职责分工", "人员配置与保障"],
    "scheme": ["工程概况与建设条件", "勘察设计范围与内容", "技术路线与方案", "后续服务"],
    "quality": ["质量保证体系", "质量控制措施", "成果审查"],
    "schedule": ["进度计划", "进度保障措施"],
    "difficulty": ["重点难点识别", "应对措施"],
}

# 二级小节展示顺序（只影响目录顺序，不改变来源与优先级）
PREFERRED_CHILD_ORDER = {
    "org": [
        "组织机构设置（框图）",
        "岗位职责",
        "工作机制",
        "拟投入的勘察设计人员",
        "保密保证措施",
    ],
    "scheme": [
        "工程概况",
        "勘察设计范围与内容",
        "勘察设计依据与工作目标",
        "勘察设计说明和方案",
        "勘察设计方案内容完整性",
        "勘察设计方案科学性与可操作性",
        "勘察设备配置",
        "后续服务",
    ],
    "quality": [
        "质量保证体系",
        "质量目标",
        "质量控制措施",
        "勘察设计安全保证措施",
    ],
    "schedule": [
        "进度计划安排及编制原则",
        "进度计划安排的合理性",
    ],
    "difficulty": [
        "测绘工作重点、难点",
        "勘察工作重点、难点",
        "设计工作重点、难点",
        "重点、难点识别与分析",
        "重点、难点应对对策",
        "对本工程勘察设计的合理化建议",
    ],
}

# 评标办法评分项 key → 章节标题关键词（用于把结构标题映射到规则 key）
SECTION_KEY_BY_TITLE = (
    ("org", ("组织机构", "岗位职责")),
    ("scheme", ("勘察设计方案", "设计方案")),
    ("quality", ("质量保证",)),
    ("schedule", ("进度保证", "进度计划")),
    ("difficulty", ("重点", "难点")),
)

STRONG_KEYWORDS = {
    "org": {
        "组织机构": 6,
        "岗位职责": 6,
        "项目负责人": 4,
        "勘察设计人员": 5,
        "人员配置": 5,
        "人员配备": 5,
        "拟投入": 4,
        "工作机制": 5,
    },
    "scheme": {
        "勘察设计方案": 6,
        "勘察设计范围": 5,
        "勘察设计内容": 5,
        "勘察设计依据": 5,
        "工作目标": 4,
        "测绘": 4,
        "初步设计": 4,
        "后续服务": 5,
        "设备": 2,
        "成果": 2,
    },
    "quality": {
        "质量保证": 6,
        "质量目标": 5,
        "质量控制": 6,
        "校审": 5,
        "三校两审": 5,
        "成果审查": 5,
        "质量责任": 4,
        "保密": 4,
        "安全保证": 5,
        "安全生产": 5,
        "应急预案": 5,
    },
    "schedule": {
        "进度": 6,
        "工期": 5,
        "计划安排": 5,
        "关键节点": 4,
        "日历天": 3,
    },
    "difficulty": {
        "重点": 5,
        "难点": 5,
        "对策": 5,
        "风险": 3,
    },
}

_EXCLUDE_ORG = ("评标委员会", "委托代理人", "法定代表人", "分包人", "养老保险", "身份证")
_EXCLUDE_GENERIC = (
    "评标委员会",
    "投标人须知",
    "评标办法",
    "合同条款",
    "发包人代表",
    "投标有效期",
    "投标保证金",
    "签字",
    "盖章",
    "密封",
    "装订",
    "目录",
    "页码",
)


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _requirement_line(r: RequirementRevision, *, limit: int = 180) -> str:
    flags = []
    if r.mandatory:
        flags.append("强制")
    if r.is_disqualifying:
        flags.append("否决")
    if r.score:
        flags.append(f"分值{r.score}")
    quote = _normalize_ws(r.quote or "")[:limit]
    return f"- {r.id} | {r.category} | {'/'.join(flags) or '一般'} | {quote}"


def _standard_library_lines(engineering_type: str) -> list[str]:
    lines = []
    for item in STANDARD_CHAPTER_LIBRARY:
        applies = item["applies_to"]
        usable = "*" in applies or engineering_type in applies
        mark = "" if usable else "（本项目工程类型通常不选）"
        lines.append(
            f"- {item['key']} | {item['title']} | {item['objective']}{mark}"
        )
    return lines


def _is_directory_format(r: RequirementRevision) -> bool:
    text = r.quote or ""
    return any(word in text for word in _DIRECTORY_KEYWORDS)


def _group_scoring(scoring: list[RequirementRevision], block_section: dict) -> list[dict]:
    """按来源章节把评分项归组；无来源的进“未分节”。不丢任何评分项。"""
    groups: dict[str, dict] = {}
    for r in scoring:
        ref = None
        for sid in r.source_ids or []:
            ref = block_section.get(str(sid))
            if ref is not None:
                break
        if ref is None:
            key = "unmapped"
            label = "未分节（无来源页或识别不到章节）"
            order = (999999, 10**6)
        else:
            key = ref.key
            label = f"{ref.chapter} {ref.section_title}".strip()
            order = (ref.order, ref.first_page)
        group = groups.setdefault(
            key, {"key": key, "label": label, "order": order, "items": []}
        )
        group["items"].append(r)
    return sorted(groups.values(), key=lambda g: g["order"])


def _build_plan_prompt(
    project: Project,
    whitelist: list[RequirementRevision],
    scoring: list[RequirementRevision],
    format_reqs: list[RequirementRevision],
    block_section: dict,
    feedback: str = "",
    tender_format_sections: list[dict] | None = None,
) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）目录规划专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释文字。\n"
        "任务：依据“评分项清单、强制目录/格式要求、标准章节库”，规划技术标目录。\n"
        "硬约束：\n"
        f"1. 一级章节目标 8~15 个，全部 level=1；可增加少量 level=2 子章节；"
        f"输出章节总数必须在 {MIN_CHAPTERS}~{MAX_CHAPTERS} 之间，否则视为不合格。\n"
        "2. 一级章节标题不得重复；标题不带“第X章/1.1”等自动编号。\n"
        "3. requirement_revision_ids 只能从给定要求白名单中原样选择，禁止编造 ID。\n"
        "4. 每个评分项必须在 covers_scoring_ids 中出现至少一次；covers_scoring_ids 只能"
        "从评分项清单中选择，且这些 ID 必须同时写进本章 requirement_revision_ids。\n"
        "5. level=2 的章节必须填写 parent_key，值等于某个 level=1 章节的 key。\n"
        "6. 每章给出 objective（1-2 句）与 target_length（800-6000 的整数）。\n"
        "7. 输出 chapters 数组，按目录顺序排列；key 唯一，建议 c1、c2……。\n"
        '输出结构：{"chapters":[{"key":"c1","title":"...","objective":"...",'
        '"level":1,"parent_key":null,"target_length":2200,'
        '"requirement_revision_ids":["<uuid>","..."],"covers_scoring_ids":["<uuid>","..."]}]}'
    )
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        "",
        "【标准章节库（可选用、可调整标题，不必全选）】",
        *_standard_library_lines(project.engineering_type or ""),
        "",
        "【强制目录/格式要求（必须遵守）】",
    ]
    if format_reqs:
        lines.extend(_requirement_line(r, limit=220) for r in format_reqs)
    else:
        lines.append("- （未识别到明确的目录/格式硬性要求）")

    if tender_format_sections:
        lines.extend(["", "【招标文件“投标文件格式”提取到的强制章节（目录必须覆盖）】"])
        for section in tender_format_sections:
            lines.append(
                f"- 第{section.get('numeral')}项 {section.get('title')}"
                f"（来源页 {section.get('source_page_label') or section.get('source_page')}）"
            )

    lines.extend(["", f"【评分项清单（共 {len(scoring)} 条，必须全部被覆盖）】"])
    for group in _group_scoring(scoring, block_section):
        lines.append(f"◆ {group['label']}（{len(group['items'])} 条）")
        lines.extend(_requirement_line(r) for r in group["items"])
    if not scoring:
        lines.append("- （本项目没有评分项，按标准章节库与工程类型组织目录）")

    lines.extend(["", f"【其他要求（共 {len(whitelist) - len(scoring)} 条，可关联到章节）】"])
    others = [r for r in whitelist if r.category != "scoring"]
    for r in sorted(others, key=lambda x: (0 if cg._critical(x) else 1, x.category)):
        lines.append(_requirement_line(r))

    if feedback:
        lines.extend(
            [
                "",
                "【上一次输出不合格，必须修正】",
                feedback,
                "请重新输出完整的 JSON（不要只输出修改片段）。",
            ]
        )
    else:
        lines.extend(
            [
                "",
                "请规划一份可交付的技术标目录：覆盖全部评分项，章节数量符合要求。只输出 JSON。",
            ]
        )
    return system, "\n".join(lines)


def _plan_validator(data: dict) -> None:
    chapters = data.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("chapters 必须是非空数组")
    for idx, ch in enumerate(chapters):
        if not isinstance(ch, dict):
            raise ValueError(f"第 {idx + 1} 章不是对象")
        if not str(ch.get("title") or "").strip():
            raise ValueError(f"第 {idx + 1} 章缺少 title")


def _validate_plan(
    data: dict,
    by_id: dict[str, RequirementRevision],
    scoring_ids: set[str],
) -> tuple[list[dict], list[str], list[str]]:
    """返回 (规范化章节, warnings, errors)。errors 非空时要求模型重出。"""
    warnings: list[str] = []
    errors: list[str] = []
    raw_chapters = data.get("chapters") or []
    if not (MIN_CHAPTERS <= len(raw_chapters) <= MAX_CHAPTERS):
        errors.append(
            f"章节总数 {len(raw_chapters)} 不在 {MIN_CHAPTERS}~{MAX_CHAPTERS} 范围内"
        )

    normalized: list[dict] = []
    level1_titles: dict[str, int] = {}
    keys: set[str] = set()
    for idx, raw in enumerate(raw_chapters):
        if not isinstance(raw, dict):
            continue
        title = str(raw.get("title") or "").strip()[:200]
        if not title:
            continue
        try:
            level = int(raw.get("level") or 1)
        except (TypeError, ValueError):
            level = 1
        if level not in (1, 2):
            level = 1
        key = str(raw.get("key") or f"c{idx + 1}").strip()[:50] or f"c{idx + 1}"
        if key in keys:
            key = f"{key}_{idx + 1}"
        keys.add(key)
        if level == 1:
            if title in level1_titles:
                errors.append(f"一级章节标题重复：{title}")
            else:
                level1_titles[title] = idx

        raw_req_ids = raw.get("requirement_revision_ids") or []
        if isinstance(raw_req_ids, str):
            raw_req_ids = [raw_req_ids]
        if not isinstance(raw_req_ids, list):
            raw_req_ids = []
        raw_scoring_ids = raw.get("covers_scoring_ids") or []
        if isinstance(raw_scoring_ids, str):
            raw_scoring_ids = [raw_scoring_ids]
        if not isinstance(raw_scoring_ids, list):
            raw_scoring_ids = []

        valid_ids: list[str] = []
        invalid_ids: list[str] = []
        for value in list(raw_req_ids) + list(raw_scoring_ids):
            sid = str(value)
            if sid in by_id:
                if sid not in valid_ids:
                    valid_ids.append(sid)
            else:
                invalid_ids.append(sid)
        if invalid_ids:
            warnings.append(
                f"第 {idx + 1} 章模型返回 {len(invalid_ids)} 个不在白名单内的要求 ID，已剔除。"
            )
        bad_scoring = [
            str(x) for x in raw_scoring_ids if str(x) not in scoring_ids
        ]
        if bad_scoring:
            warnings.append(
                f"第 {idx + 1} 章 covers_scoring_ids 含 {len(bad_scoring)} 个非评分项 ID，已忽略。"
            )
        if not valid_ids and level == 1:
            warnings.append(f"第 {idx + 1} 章没有映射到有效要求。")

        try:
            target = int(raw.get("target_length") or 2200)
        except (TypeError, ValueError):
            target = 2200
        target = max(800, min(6000, target))

        normalized.append(
            {
                "key": key,
                "title": title,
                "objective": str(raw.get("objective") or "").strip()[:2000] or None,
                "level": level,
                "parent_key": str(raw.get("parent_key") or "").strip() or None,
                "target_length": target,
                "requirement_revision_ids": valid_ids,
            }
        )

    if not any(ch["level"] == 1 for ch in normalized):
        errors.append("没有任何 level=1 的一级章节")
    # 父章节必须是一级章节 key；找不到时按一级处理（不因此让整份目录失败）
    level1_keys = {ch["key"] for ch in normalized if ch["level"] == 1}
    for ch in normalized:
        if ch["level"] == 2 and ch["parent_key"] not in level1_keys:
            warnings.append(
                f"二级章节「{ch['title']}」的 parent_key 无法匹配一级章节，已按一级处理。"
            )
            ch["level"] = 1
            ch["parent_key"] = None
    return normalized, warnings, errors


# ---------------------------------------------------------------------------
# D11：招标结构 → 目录
# ---------------------------------------------------------------------------


def _section_key_for_title(title: str) -> str | None:
    semantic = proposal_requirements.role(title)
    if semantic:
        return {'overall': 'scheme', 'quality_safety': 'quality',
                'personnel': 'org'}.get(semantic, semantic)
    for key, keywords in SECTION_KEY_BY_TITLE:
        if any(keyword in (title or "") for keyword in keywords):
            return key
    return None


def _title_key(title: str) -> str:
    """用于判断二级小节是否重复：去空白/标点/常见修饰词。"""
    key = re.sub(r"[（）()、，,。；;：:\s]", "", title or "")
    for word in ("勘察设计", "框图", "措施", "保证", "保障", "工作"):
        key = key.replace(word, "")
    return key


def _titles_duplicate(left: str, right: str) -> bool:
    a, b = _title_key(left), _title_key(right)
    if not a or not b:
        return False
    return a == b or a in b or b in a


def _title_similarity(left: str, right: str) -> float:
    a, b = _title_key(left), _title_key(right)
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def _title_covered(title: str, candidates: list[str], *, threshold: float = 0.6) -> str | None:
    """标题是否已被某个候选覆盖（归一化包含 + 相似度 ≥ 0.6）。

    S2 的评分项“勘察设计组织机构设置及岗位职责”与内容清单第 4 项
    “勘察设计机构设置（框图）、岗位职责”不是字面相同，但语义上已被覆盖；
    用包含关系或 0.6 相似度判断，避免重复追加一级章节。
    """
    key = _title_key(title)
    if not key:
        return None
    for other in candidates:
        other_key = _title_key(other)
        if not other_key:
            continue
        if key in other_key or other_key in key:
            return other
        if difflib.SequenceMatcher(None, key, other_key).ratio() >= threshold:
            return other
    return None


# 不是技术标章节的格式条目，不单独建一级章节
_FORMAT_SKIP_TITLES = ("其他资料", "附件", "封面", "目录", "投标函", "资格审查资料")


def _is_format_container(title: str) -> bool:
    clean = re.sub(r'[（(][^）)]*[）)]', '', title).strip()
    return clean in ('项目服务方案', '技术响应文件', '技术标文件')


def _annotate_format_containers(chapters, formats):
    for item in formats:
        if not _is_format_container(item['title']):
            continue
        key = item.get('key') or f"format:{item.get('number')}"
        for chapter in chapters:
            if chapter['level'] == 1 and not document_policy.kind(chapter['title']) == 'form':
                keys = chapter['section_key'].split(',')
                if key not in keys:
                    chapter['section_key'] += ',' + key
                    chapter['source'] += f"；投标文件格式「{item['title']}」"
    for item in formats:
        if document_policy.kind(item['title']) != 'form':
            continue
        key = item.get('key') or f"format:{item.get('number')}"
        for chapter in chapters:
            if chapter['level'] == 1 and _title_key(chapter['title']) == _title_key(item['title']):
                if key not in chapter['section_key'].split(','):
                    chapter['section_key'] += ',' + key


def _format_title_covered(title, existing):
    if document_policy.kind(title) == 'form':
        return any(_title_key(title) == _title_key(other) for other in existing)
    return _title_covered(title, existing)

# 内容清单章节标题关键词 → 评分项规则 key（用于把未被选中的技术评分项补进最相关章节）
_CONTENT_RULE_KEYWORDS = {
    "org": ("机构", "职责", "人员", "岗位"),
    "scheme": ("工程概况", "范围", "内容", "依据", "目标", "说明", "方案"),
    "quality": ("质量", "安全"),
    "schedule": ("进度",),
    "difficulty": ("重点", "难点", "建议"),
}


def _dedupe_descriptors(items: list[dict]) -> list[dict]:
    out: list[dict] = []
    for item in items:
        if any(_titles_duplicate(item["title"], existing["title"]) for existing in out):
            continue
        out.append(item)
    return out


def _child_order(section_key: str, title: str) -> int:
    for index, preferred in enumerate(PREFERRED_CHILD_ORDER.get(section_key, [])):
        if _titles_duplicate(title, preferred):
            return index
    return 999


def _best_section_for_quote(quote: str, threshold: int) -> tuple[str | None, int]:
    scores = {
        key: sum(weight for word, weight in keywords.items() if word in quote)
        for key, keywords in STRONG_KEYWORDS.items()
    }
    best = max(scores, key=lambda key: scores[key])
    score = scores[best]
    return (best, score) if score >= threshold else (None, score)


def _assign_requirement_section(req: RequirementRevision) -> str | None:
    """把一条要求归到最相关的一级章节；拿不准时宁可丢弃，避免把合同程序条款塞进技术章节。"""
    quote = _normalize_ws(req.quote or "")
    category = req.category

    if category == "scoring":
        # 商务/资信、报价、评标规则类评分项由其他分册响应，不塞进技术章节
        if scoring_classify.classify_scoring(req) != scoring_classify.TECHNICAL:
            return None
        if any(word in quote for word in ("组织机构", "岗位职责", "工作机制")):
            return "org"
        if any(word in quote for word in ("质量保证", "质量控制")):
            return "quality"
        if any(word in quote for word in ("进度", "保障措施")):
            return "schedule"
        if any(word in quote for word in ("重点", "难点", "对策")):
            return "difficulty"
        return "scheme"

    if category == "personnel":
        if any(word in quote for word in _EXCLUDE_ORG):
            return None
        if any(
            word in quote
            for word in (
                "项目负责人",
                "勘察设计人员",
                "人员配置",
                "人员配备",
                "主要人员",
                "拟投入",
                "组织机构",
                "岗位职责",
            )
        ):
            return "org"
        return None

    if category == "schedule":
        return "schedule"
    if category == "deliverable":
        return "scheme"

    if category == "format":
        if "安全" in quote:
            return "quality"
        if "保密" in quote:
            return "org"
        if "质量" in quote:
            return "quality"
        if "进度" in quote:
            return "schedule"
        if "人员" in quote:
            return "org"
        if any(
            word in quote
            for word in (
                "勘察设计方案",
                "勘察设计范围",
                "勘察设计内容",
                "勘察设计依据",
                "后续服务",
                "勘察设备",
            )
        ):
            return "scheme"
        # 电子招投标、签字盖章、装订等格式程序要求不进入技术章节
        return None

    if category in ("eligibility", "rejection"):
        section, _ = _best_section_for_quote(quote, 6)
        return section

    if any(word in quote for word in _EXCLUDE_GENERIC):
        return None
    if len(quote) > 400:
        return None
    section, _ = _best_section_for_quote(quote, 4 if category == "service" else 5)
    return section


def _requirement_rank(req: RequirementRevision) -> tuple:
    critical = 0 if (req.is_disqualifying or req.mandatory) else 1
    has_source = 0 if req.source_ids else 1
    category_priority = {
        "scoring": 0,
        "personnel": 1,
        "schedule": 1,
        "deliverable": 2,
        "service": 2,
        "format": 3,
        "other": 4,
        "eligibility": 5,
        "rejection": 5,
    }.get(req.category, 4)
    return (critical, category_priority, has_source, str(req.created_at or ""))


def _select_requirements_for_section(
    section_key: str, whitelist: list[RequirementRevision]
) -> list[RequirementRevision]:
    selected = [r for r in whitelist if _assign_requirement_section(r) == section_key]
    scoring = [r for r in selected if r.category == "scoring"]
    others = [r for r in selected if r.category != "scoring"]
    scoring.sort(key=_requirement_rank)
    others.sort(key=_requirement_rank)
    # 评分描述优先保留，确保二级小节能从评分描述中提取；其余按关键性与来源补足
    return (scoring + others)[:MAX_REQUIREMENTS_PER_CHAPTER]


def _select_child_requirements(
    child_title: str, parent_requirements: list[RequirementRevision]
) -> list[str]:
    """给二级小节挑几条父章节要求，保证单独生成小节时也有白名单输入。"""
    child_keywords: tuple[str, ...]
    if any(word in child_title for word in ("人员", "职责", "机构", "岗位", "保密")):
        child_keywords = ("人员", "负责人", "岗位职责", "组织机构", "保密", "配置")
    elif any(word in child_title for word in ("质量", "安全", "审查", "校审")):
        child_keywords = ("质量", "安全", "审查", "校审", "验收")
    elif "进度" in child_title:
        child_keywords = ("进度", "工期", "计划", "节点")
    elif any(word in child_title for word in ("重点", "难点", "对策", "建议", "风险")):
        child_keywords = ("重点", "难点", "对策", "建议", "风险")
    else:
        child_keywords = ("勘察", "测绘", "设计", "方案", "范围", "内容", "依据", "服务", "成果")

    scored: list[tuple[int, RequirementRevision]] = []
    for req in parent_requirements:
        quote = _normalize_ws(req.quote or "")
        score = sum(1 for word in child_keywords if word in quote)
        if score:
            scored.append((score, req))
    scored.sort(key=lambda item: (-item[0], _requirement_rank(item[1])))
    ids = [str(req.id) for _, req in scored[:MAX_REQUIREMENTS_PER_CHILD]]
    if not ids:
        ids = [str(req.id) for req in parent_requirements[:MAX_REQUIREMENTS_PER_CHILD]]
    return ids


def _scoring_subitems(
    section_key: str, requirements: list[RequirementRevision]
) -> list[str]:
    titles: list[str] = []
    rules = SCORING_SUBITEM_RULES.get(section_key, [])
    for req in requirements:
        if req.category != "scoring":
            continue
        quote = _normalize_ws(req.quote or "")
        for pattern, title in rules:
            if pattern in quote and title not in titles:
                titles.append(title)
    return titles


def _format_actions(
    format_sections: list[dict],
) -> tuple[dict[str, list[dict]], dict[str, list[str]]]:
    """把投标文件格式第五～十项合并到一级章节/二级小节。

    返回 (按 section_key 分组的二级小节, 一级章节需要追加的来源标签)。
    """
    children: dict[str, list[dict]] = {}
    extras: dict[str, list[str]] = {}
    for section in format_sections:
        title = section["title"]
        if document_policy.kind(title) == 'form' or _is_format_container(title):
            continue  # legal/commercial forms must never become technical prose subchapters
        number = section["number"]
        numeral = section["numeral"]
        source = f"投标文件格式 第{numeral}项"
        if "人员" in title:
            children.setdefault("org", []).append(
                {
                    "title": "拟投入的勘察设计人员",
                    "source": source,
                    "section_key": f"format:{number}",
                }
            )
            extras.setdefault("org", []).append(source)
        elif "安全" in title:
            children.setdefault("quality", []).append(
                {
                    "title": "勘察设计安全保证措施",
                    "source": source,
                    "section_key": f"format:{number}",
                }
            )
            extras.setdefault("quality", []).append(source)
        elif "建议" in title:
            children.setdefault("difficulty", []).append(
                {
                    "title": "对本工程勘察设计的合理化建议",
                    "source": source,
                    "section_key": f"format:{number}",
                }
            )
            extras.setdefault("difficulty", []).append(source)
        elif "保密" in title or ("质量" in title and "进度" in title):
            extras.setdefault("quality", []).append(source)
            extras.setdefault("schedule", []).append(source)
            if "保密" in title:
                children.setdefault("org", []).append(
                    {
                        "title": "保密保证措施",
                        "source": source,
                        "section_key": f"format:{number}:confidential",
                    }
                )
        elif "重点" in title or "难点" in title:
            extras.setdefault("difficulty", []).append(source)
        elif "方案" in title:
            extras.setdefault("scheme", []).append(source)
        else:
            children.setdefault("scheme", []).append(
                {
                    "title": title,
                    "source": source,
                    "section_key": f"format:{number}",
                }
            )
    return children, extras


def _content_requirements(
    title: str, section_key: str, whitelist: list[RequirementRevision]
) -> list[str]:
    pool = _select_requirements_for_section(section_key, whitelist)
    ids = _select_child_requirements(title, pool)
    if ids:
        return ids
    return [str(r.id) for r in pool[:MAX_REQUIREMENTS_PER_CHILD]]


def _build_tender_outline(
    project: Project,
    whitelist: list[RequirementRevision],
    structure: dict,
    skill: dict | None = None,
) -> tuple[list[dict], list[str]]:
    """一级章节锚点 = 方案内容清单 ∪ 评标办法评分项 ∪ 投标文件格式章节。

    D15：有 `scheme_contents`（招标文件明确列出的方案编制内容清单）时，以清单为
    一级章节（字面原文标题、按枚举顺序），评分项/格式章节只有在未被清单覆盖时
    才追加。这正是 S2 用户实际方案的结构（10 项）；S1 没有清单时保持 D11 的
    “评分项 5 项 + 二级小节”行为。
    """
    scoring_sections = structure.get("scoring_sections") or []
    format_sections = structure.get("format_sections") or []
    scheme_contents = structure.get("scheme_contents") or []
    format_children, format_extras = _format_actions(format_sections)

    normalized: list[dict] = []
    warnings: list[str] = []

    if scheme_contents:
        content_titles: list[str] = []
        for index, item in enumerate(scheme_contents, start=1):
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            section_key = item.get("key") or f"content:{index}"
            rule_key = _section_key_for_title(title) or "scheme"
            requirements = _content_requirements(title, rule_key, whitelist)
            content_titles.append(title)
            normalized.append(
                {
                    "key": section_key,
                    "title": title,
                    "objective": (
                        f"按投标文件格式“勘察设计方案应包括的内容”第{index}项，"
                        f"完整响应「{title}」，说明具体内容、方法、责任与保障措施。"
                    )[:2000],
                    "level": 1,
                    "parent_key": None,
                    "target_length": LEVEL1_TARGET_LENGTH,
                    "requirement_revision_ids": requirements,
                    "source": f"投标文件格式 方案内容清单 第{index}项",
                    "section_key": section_key,
                }
            )

        # 技术标评分项必须至少被一个内容章节覆盖：按语义规则把漏掉的要求补到最相关章节
        content_chapters = [
            item for item in normalized if str(item["section_key"]).startswith("content:")
        ]
        for req in whitelist:
            if req.category != "scoring":
                continue
            if scoring_classify.classify_scoring(req) != scoring_classify.TECHNICAL:
                continue
            if any(
                str(req.id) in (chapter["requirement_revision_ids"] or [])
                for chapter in content_chapters
            ):
                continue
            rule_key = _assign_requirement_section(req) or "scheme"
            keywords = _CONTENT_RULE_KEYWORDS.get(rule_key, ())
            target = next(
                (
                    chapter
                    for chapter in content_chapters
                    if any(word in chapter["title"] for word in keywords)
                ),
                content_chapters[0] if content_chapters else None,
            )
            if target is not None and len(target["requirement_revision_ids"]) < MAX_REQUIREMENTS_PER_CHAPTER:
                target["requirement_revision_ids"].append(str(req.id))

        appended_scoring = 0
        for section in scoring_sections:
            title = str(section.get("title") or "").strip()
            if not title:
                continue
            if _title_covered(title, content_titles):
                continue
            rule_key = section.get("rule_key") or _section_key_for_title(title) or "scheme"
            requirements = _select_requirements_for_section(rule_key, whitelist)
            content_titles.append(title)
            appended_scoring += 1
            normalized.append(
                {
                    "key": section.get("key") or f"scoring:{section.get('order')}",
                    "title": title,
                    "objective": (
                        f"按评标办法 2.2.4(2) 第{section.get('order')}项要求，"
                        f"完整响应「{title}」。"
                    )[:2000],
                    "level": 1,
                    "parent_key": None,
                    "target_length": LEVEL1_TARGET_LENGTH,
                    "requirement_revision_ids": [str(r.id) for r in requirements],
                    "source": f"评标办法 2.2.4(2) 第{section.get('order')}项",
                    "section_key": section.get("key") or f"scoring:{section.get('order')}",
                }
            )

        appended_format = 0
        for section in format_sections:
            title = str(section.get("title") or "").strip()
            if not title or any(word in title for word in _FORMAT_SKIP_TITLES) or _is_format_container(title):
                continue
            if _format_title_covered(title, content_titles):
                continue
            rule_key = _section_key_for_title(title) or "scheme"
            requirements = _select_requirements_for_section(rule_key, whitelist)
            content_titles.append(title)
            appended_format += 1
            normalized.append(
                {
                    "key": section.get("key") or f"format:{section.get('number')}",
                    "title": title,
                    "objective": f"按投标文件格式要求，完整响应「{title}」。",
                    "level": 1,
                    "parent_key": None,
                    "target_length": LEVEL1_TARGET_LENGTH,
                    "requirement_revision_ids": [str(r.id) for r in requirements],
                    "source": f"投标文件格式 第{section.get('numeral')}项",
                    "section_key": section.get("key") or f"format:{section.get('number')}",
                }
            )

        warnings.append(
            f"目录按招标文件结构生成：投标文件格式“方案内容清单”{len(scheme_contents)} 项"
            f"作为 {len(normalized) - appended_scoring - appended_format} 个一级章节（原文顺序）；"
            f"评标办法评分项 {len(scoring_sections)} 个，其中 {appended_scoring} 个未被清单覆盖、"
            f"已追加为一级章节；投标文件格式章节 {len(format_sections)} 项，其中 "
            f"{appended_format} 项未被覆盖、已追加。"
        )
        if scoring_sections and len(scoring_sections) < 5:
            warnings.append(
                f"评分项只识别到 {len(scoring_sections)} 个（S1 标准为 5 个），请人工核对目录是否完整。"
            )
        _annotate_format_containers(normalized, format_sections)
        return document_policy.apply_to_outline(proposal_requirements.route_outline(normalized, whitelist, skill=skill)), warnings

    for section in scoring_sections:
        section_key = section.get("rule_key") or _section_key_for_title(section["title"])
        if section_key not in HISTORICAL_STRUCTURE:
            section_key = "scheme"
        parent_key = section["key"]
        parent_requirements = _select_requirements_for_section(section_key, whitelist)

        descriptors: list[dict] = []
        for title in _scoring_subitems(section_key, parent_requirements):
            descriptors.append(
                {
                    "title": title,
                    "source": f"评标办法 2.2.4(2) 第{section['order']}项·评分描述",
                    "section_key": None,
                    "priority": 1,
                }
            )
        for child in format_children.get(section_key, []):
            descriptors.append(
                {
                    "title": child["title"],
                    "source": child["source"],
                    "section_key": child["section_key"],
                    "priority": 2,
                }
            )
        for title in HISTORICAL_STRUCTURE.get(section_key, []):
            descriptors.append(
                {"title": title, "source": "参考历史方案结构", "section_key": None, "priority": 3}
            )
        # 同一标题按“评分描述 > 投标文件格式 > 历史方案”的优先级只保留一次
        descriptors.sort(key=lambda item: item["priority"])
        descriptors = _dedupe_descriptors(descriptors)
        descriptors.sort(
            key=lambda item: (_child_order(section_key, item["title"]), item["priority"])
        )
        if not descriptors:
            descriptors = [
                {
                    "title": title,
                    "source": "标准章节库",
                    "section_key": None,
                    "priority": 4,
                }
                for title in GENERIC_SUBITEMS.get(section_key, ["概述", "实施方案", "保障措施"])
            ]
        descriptors = descriptors[:MAX_SUBSECTIONS_PER_CHAPTER]
        if skill and skill['manifest'].get('require_chapter_guidance'):
            # The bound card/profile supplies this tender's second-level plan.
            # Do not force the old S1 generic scheme children under every score title.
            descriptors = []

        source_labels = [f"评标办法 2.2.4(2) 第{section['order']}项"]
        for label in format_extras.get(section_key, []):
            if label not in source_labels:
                source_labels.append(label)
        objective = (
            f"按评标办法 2.2.4(2) 第{section['order']}项要求，完整响应「{section['title']}」，"
            + (f"并覆盖：{'、'.join(item['title'] for item in descriptors)}。" if descriptors else "按本次评分细目及对应专业指引展开。")
        )
        normalized.append(
            {
                "key": parent_key,
                "title": section["title"],
                "objective": objective[:2000],
                "level": 1,
                "parent_key": None,
                "target_length": LEVEL1_TARGET_LENGTH,
                "requirement_revision_ids": [str(r.id) for r in parent_requirements],
                "source": "；".join(source_labels),
                "section_key": parent_key,
            }
        )

        for index, descriptor in enumerate(descriptors, start=1):
            normalized.append(
                {
                    "key": f"{parent_key}:sub:{index}",
                    "title": descriptor["title"],
                    "objective": f"说明「{descriptor['title']}」的具体内容、方法、责任与保障措施。",
                    "level": 2,
                    "parent_key": parent_key,
                    "target_length": LEVEL2_TARGET_LENGTH,
                    "requirement_revision_ids": _select_child_requirements(
                        descriptor["title"], parent_requirements
                    ),
                    "source": descriptor["source"],
                    "section_key": descriptor["section_key"]
                    or f"{parent_key}:sub:{index}",
                }
            )

    # 未被任何评分章节/二级小节覆盖的格式章节，追加为一级章节（锚点并集）
    existing_titles = [item["title"] for item in normalized if item["level"] == 1]
    appended_format = 0
    for section in format_sections:
        title = str(section.get("title") or "").strip()
        if not title or any(word in title for word in _FORMAT_SKIP_TITLES) or _is_format_container(title):
            continue
        if _format_title_covered(title, existing_titles):
            continue
        rule_key = _section_key_for_title(title) or "scheme"
        requirements = _select_requirements_for_section(rule_key, whitelist)
        existing_titles.append(title)
        appended_format += 1
        normalized.append(
            {
                "key": section.get("key") or f"format:{section.get('number')}",
                "title": title,
                "objective": f"按投标文件格式要求，完整响应「{title}」。",
                "level": 1,
                "parent_key": None,
                "target_length": LEVEL1_TARGET_LENGTH,
                "requirement_revision_ids": [str(r.id) for r in requirements],
                "source": f"投标文件格式 第{section.get('numeral')}项",
                "section_key": section.get("key") or f"format:{section.get('number')}",
            }
        )

    if not normalized:
        return [], ["没有可用的评分项结构，未生成目录。"]

    level1_count = sum(1 for item in normalized if item["level"] == 1)
    level2_count = len(normalized) - level1_count
    warnings.append(
        f"目录按招标文件结构生成：评标办法 2.2.4(2) {len(scoring_sections)} 个评分项作为 "
        f"{level1_count} 个一级章节（原文顺序），投标文件格式 {len(format_sections)} 项已合并为 "
        f"{level2_count} 个二级小节/来源标签"
        + (f"，另有 {appended_format} 项未被覆盖、已追加为一级章节" if appended_format else "")
        + "；二级结构参考历史方案结构（仅结构，不复制内容）。"
    )
    if len(scoring_sections) < 5:
        warnings.append(
            f"评分项只识别到 {len(scoring_sections)} 个（S1 标准为 5 个），请人工核对目录是否完整。"
        )
    _annotate_format_containers(normalized, format_sections)
    return document_policy.apply_to_outline(proposal_requirements.route_outline(normalized, whitelist, skill=skill)), warnings


def structure_is_incomplete(structure: dict) -> bool:
    """招标文件存在，但规则+LLM 都只拿到零散结构时视为“提取不完整”。"""
    if structure.get("document") is None:
        return False
    scoring = structure.get("scoring_sections") or []
    contents = structure.get("scheme_contents") or []
    formats = structure.get("format_sections") or []
    return len(scoring) < 2 and not contents and len(formats) < 2


def _build_adjust_prompt(
    project: Project, anchors: list[dict], instruction: str
) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）目录规划专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要解释文字。\n"
        "任务：按用户修改意见调整技术标一级章节的取舍、命名与顺序。\n"
        "硬约束：\n"
        "1. 只能使用给定锚点，不得新增招标文件没有的章节；\n"
        "2. anchor_keys 只能从给定锚点 key 中原样选择，可把多个锚点合并成一个章节；\n"
        "3. 每个锚点至少使用一次，不得遗漏；\n"
        "4. 一级章节数量 1~20，按目录顺序输出；\n"
        "5. title 不带“第X章/1.1”等自动编号。\n"
        '输出结构：{"chapters":[{"title":"...","anchor_keys":["content:1","content:2"]}]}'
    )
    lines = [
        f"项目名称：{project.name}",
        "",
        "【已提取的章节锚点（不得新增）】",
    ]
    for anchor in anchors:
        lines.append(
            f"- {anchor['key']} | {anchor['title']} | {anchor.get('source') or ''}"
        )
    lines.extend(
        [
            "",
            "【用户修改意见（必须遵守）】",
            instruction.strip(),
            "",
            "请输出调整后的完整一级章节 JSON。只输出 JSON。",
        ]
    )
    return system, "\n".join(lines)


def _adjust_validator(data: dict) -> None:
    chapters = data.get("chapters")
    if not isinstance(chapters, list) or not chapters:
        raise ValueError("chapters 必须是非空数组")
    for idx, chapter in enumerate(chapters):
        if not isinstance(chapter, dict):
            raise ValueError(f"第 {idx + 1} 章不是对象")
        if not str(chapter.get("title") or "").strip():
            raise ValueError(f"第 {idx + 1} 章缺少 title")
        keys = chapter.get("anchor_keys")
        if not isinstance(keys, list) or not keys:
            raise ValueError(f"第 {idx + 1} 章缺少 anchor_keys")


def apply_outline_instruction(
    project: Project,
    normalized: list[dict],
    instruction: str,
    usage_total: dict,
) -> tuple[list[dict], list[str]]:
    """结构优先模式下按用户意见调整一级章节；失败时返回原目录（不阻断）。"""
    warnings: list[str] = []
    anchors = [item for item in normalized if item["level"] == 1]
    if not instruction.strip():
        return normalized, warnings
    if any(item["level"] > 1 for item in normalized):
        warnings.append(
            "按意见调整仅支持纯一级章节目录；当前目录含二级小节，已保留原目录结构。"
        )
        return normalized, warnings

    by_key = {anchor["key"]: anchor for anchor in anchors}
    system, prompt = _build_adjust_prompt(project, anchors, instruction)
    client = cg.quality_client(cg.AnthropicCompatClient)
    try:
        data, usage = cg._call_json(
            client, system, prompt, _adjust_validator, purpose="outline-adjust"
        )
    except LLMError as exc:
        warnings.append(f"按意见调整目录失败（{exc.code}），已保留按招标文件原文生成的目录。")
        return normalized, warnings
    _merge_usage(usage_total, usage)

    adjusted: list[dict] = []
    used: set[str] = set()
    for index, chapter in enumerate(data.get("chapters") or [], start=1):
        keys = [
            str(key)
            for key in (chapter.get("anchor_keys") or [])
            if str(key) in by_key and str(key) not in used
        ]
        if not keys:
            continue
        used.update(keys)
        base = by_key[keys[0]]
        requirement_ids: list[str] = []
        sources: list[str] = []
        for key in keys:
            anchor = by_key[key]
            for rid in anchor.get("requirement_revision_ids") or []:
                if rid not in requirement_ids:
                    requirement_ids.append(rid)
            source = anchor.get("source")
            if source and source not in sources:
                sources.append(source)
        title = str(chapter.get("title") or base["title"]).strip()[:200] or base["title"]
        adjusted.append(
            {
                "key": f"adj:{index}",
                "title": title,
                "objective": (
                    f"按用户修改意见调整：{'、'.join(by_key[key]['title'] for key in keys)}。"
                )[:2000],
                "level": 1,
                "parent_key": None,
                "target_length": LEVEL1_TARGET_LENGTH,
                "requirement_revision_ids": requirement_ids,
                "source": "；".join(sources + ["按用户意见调整"]),
                "section_key": ",".join(keys)[:80],
            }
        )

    missing = [anchor for anchor in anchors if anchor["key"] not in used]
    if missing:
        adjusted.extend(missing)
        warnings.append(
            f"按意见调整时模型漏掉了 {len(missing)} 个锚点，已按原文补回。"
        )
    if len(adjusted) > MAX_CHAPTERS:
        warnings.append(
            f"按意见调整后一级章节 {len(adjusted)} 个，已截断到 {MAX_CHAPTERS} 个；"
            "请人工核对是否遗漏锚点。"
        )
        adjusted = adjusted[:MAX_CHAPTERS]
    if not adjusted:
        warnings.append("按意见调整未产出有效章节，已保留按招标文件原文生成的目录。")
        return normalized, warnings
    return adjusted, warnings


def _archive_existing_chapters(
    db: Session, project_id: UUID, *, mark_recheck: bool = True
) -> tuple[int, int]:
    """旧目录不删除：归档 + order_no 移到负区间，正文版本保留。

    D15：整目录重新生成后，旧章节的正文不再对应新目录，统一标记
    `needs_recheck=True`（“目录已变更，需复核”），正文本身不删不改。
    """
    existing = cg.active_chapters(db, project_id)
    for idx, ch in enumerate(existing):
        ch.archived = True
        ch.order_no = -(100000 + idx)
    marked = 0
    if mark_recheck and existing:
        chapter_ids = [ch.id for ch in existing]
        revisions = (
            db.query(ChapterRevision)
            .filter(ChapterRevision.chapter_id.in_(chapter_ids))
            .all()
        )
        for revision in revisions:
            if not revision.needs_recheck:
                revision.needs_recheck = True
                marked += 1
    db.flush()
    return len(existing), marked


def preflight_skill_bindings(chapters: list[dict], skill: dict) -> list[dict]:
    """Reject unsupported planned chapters before archiving the user's current outline."""
    unresolved = []
    for item in chapters:
        if item.get('level', 1) != 1:
            continue  # subordinate outline headings are generated within their bound parent
        if document_policy.kind(item['title'], item.get('section_key')) == 'form':
            continue
        guidance = skill_service.select_chapter_guidance(item['title'], skill=skill, section_key=item.get('section_key'))
        if guidance is None:
            if skill['manifest'].get('require_chapter_guidance'):
                unresolved.append({'title': item['title'], 'section_key': item.get('section_key')})
            continue
        recommended = guidance.get('recommended_length')
        if recommended is not None and item.get('target_length') in (None, 3200):
            item['target_length'] = recommended
    return unresolved


def _create_chapters(
    db: Session,
    user: User,
    project: Project,
    normalized: list[dict],
    warnings: list[str],
) -> list[Chapter]:
    by_key: dict[str, Chapter] = {}
    created: list[Chapter] = []
    # 先建一级，再建二级
    for ch in [c for c in normalized if c["level"] == 1]:
        chapter = Chapter(
            tenant_id=user.tenant_id,
            project_id=project.id,
            parent_id=None,
            title=ch["title"],
            level=1,
            order_no=len(created) + 1,
            objective=ch["objective"],
            requirement_revision_ids=ch["requirement_revision_ids"],
            owner_id=user.id,
            target_length=ch["target_length"],
            status="draft",
            archived=False,
            source=ch.get("source"),
            section_key=ch.get("section_key"),
            created_by=user.id,
        )
        db.add(chapter)
        db.flush()
        by_key[ch["key"]] = chapter
        created.append(chapter)

    child_counts: dict[UUID, int] = {}
    for ch in [c for c in normalized if c["level"] == 2]:
        parent = by_key.get(ch["parent_key"] or "")
        if parent is None:
            warnings.append(f"二级章节「{ch['title']}」找不到父章节，已跳过。")
            continue
        order_no = child_counts.get(parent.id, 0) + 1
        child_counts[parent.id] = order_no
        chapter = Chapter(
            tenant_id=user.tenant_id,
            project_id=project.id,
            parent_id=parent.id,
            title=ch["title"],
            level=2,
            order_no=order_no,
            objective=ch["objective"],
            requirement_revision_ids=ch["requirement_revision_ids"],
            owner_id=user.id,
            target_length=ch["target_length"],
            status="draft",
            archived=False,
            source=ch.get("source"),
            section_key=ch.get("section_key"),
            created_by=user.id,
        )
        db.add(chapter)
        db.flush()
        created.append(chapter)
    return created


# ---------------------------------------------------------------------------
# 覆盖矩阵
# ---------------------------------------------------------------------------


def _coverage_item(r: RequirementRevision, pages: dict[str, int], classification: str | None = None) -> dict:
    item = {
        "requirement_revision_id": str(r.id),
        "quote": r.quote,
        "score": r.score,
        "category": r.category,
        "source_pages": sorted({pages[s] for s in (r.source_ids or []) if s in pages}),
    }
    if classification:
        item["classification"] = classification
    return item


def compute_coverage(
    db: Session,
    project_id: UUID,
    chapters: list[Chapter] | None = None,
    *,
    structure: dict | None = None,
) -> dict:
    """评分项分类覆盖矩阵 + 招标结构覆盖率。

    只有 technical（技术标）评分项计入“需技术章节覆盖”；commercial（商务/资信）、
    price（报价）、rules（评标规则）分别计数并返回条目摘要，由其他分册/评标规则响应。
    D11 另按“评标办法 5 个评分项 → 一级章节”和“投标文件格式 6 项 → 章节/小节”
    计算结构覆盖率，原字段保持兼容。
    """
    if chapters is None:
        chapters = cg.active_chapters(db, project_id)
    if structure is None:
        structure = tender_structure.extract_tender_structure(db, project_id)
    current = cg.current_requirements(db, project_id)
    scoring = [r for r in current if r.category == "scoring"]
    covered_ids: set[str] = set()
    for ch in chapters:
        covered_ids.update(str(x) for x in (ch.requirement_revision_ids or []))

    classified: dict[str, list[RequirementRevision]] = {
        scoring_classify.TECHNICAL: [],
        scoring_classify.COMMERCIAL: [],
        scoring_classify.PRICE: [],
        scoring_classify.RULES: [],
    }
    for r in scoring:
        classified[scoring_classify.classify_scoring(r)].append(r)

    technical = classified[scoring_classify.TECHNICAL]
    technical_covered = [r for r in technical if str(r.id) in covered_ids]
    technical_uncovered = [r for r in technical if str(r.id) not in covered_ids]

    pages: dict[str, int] = {}
    all_items = [r for group in classified.values() for r in group]
    source_ids = []
    for r in all_items:
        source_ids.extend(str(x) for x in (r.source_ids or []))
    if source_ids:
        uuids = [UUID(s) for s in set(source_ids) if cg._is_uuid(s)]
        if uuids:
            rows = (
                db.query(SourceBlock)
                .join(DocumentVersion, DocumentVersion.id == SourceBlock.document_version_id)
                .join(Document, Document.id == DocumentVersion.document_id)
                .filter(
                    SourceBlock.id.in_(uuids),
                    Document.project_id == project_id,
                )
                .all()
            )
            pages = {str(b.id): b.page_no for b in rows}

    technical_uncovered_items = [
        _coverage_item(r, pages, scoring_classify.TECHNICAL)
        for r in technical_uncovered
    ]
    commercial_items = [
        _coverage_item(r, pages, scoring_classify.COMMERCIAL)
        for r in classified[scoring_classify.COMMERCIAL]
    ]
    price_items = [
        _coverage_item(r, pages, scoring_classify.PRICE)
        for r in classified[scoring_classify.PRICE]
    ]
    rules_items = [
        _coverage_item(r, pages, scoring_classify.RULES)
        for r in classified[scoring_classify.RULES]
    ]

    # ---- D11/D15：招标结构覆盖率（评分项/内容清单 → 一级章节；格式项 → 章节/小节） ----
    level1 = [ch for ch in chapters if ch.level == 1 and not ch.archived]
    level1_by_key: dict[str, Chapter] = {}
    for chapter in level1:
        for key in (chapter.section_key or "").split(","):
            key = key.strip()
            if key:
                level1_by_key.setdefault(key, chapter)
    level1_by_title = {_normalize_ws(ch.title): ch for ch in level1}
    level1_titles = [ch.title for ch in level1]
    all_active = [ch for ch in chapters if not ch.archived]
    all_by_title = {_normalize_ws(ch.title): ch for ch in all_active}
    all_titles = [ch.title for ch in all_active]

    def _covered_in(title: str, by_title: dict, titles: list, pool: list) -> Chapter | None:
        chapter = by_title.get(_normalize_ws(title))
        if chapter is not None:
            return chapter
        matched = _title_covered(title, titles)
        if matched is None:
            return None
        chapter = by_title.get(_normalize_ws(matched))
        if chapter is not None:
            return chapter
        return next((ch for ch in pool if ch.title == matched), None)

    def _covered_by_title(title: str) -> Chapter | None:
        """评分项只映射一级章节（技术标一级响应）。"""
        return _covered_in(title, level1_by_title, level1_titles, level1)

    def _covered_by_any_title(title: str) -> Chapter | None:
        """内容清单/格式章节可以由一级或二级章节响应。"""
        return _covered_in(title, all_by_title, all_titles, all_active)

    scoring_section_items = []
    scoring_section_covered = 0
    for section in structure.get("scoring_sections") or []:
        chapter = level1_by_key.get(section.get("key"))
        if chapter is None:
            chapter = _covered_by_title(section.get("title") or "")
        covered = chapter is not None
        if covered:
            scoring_section_covered += 1
        scoring_section_items.append(
            {
                "key": section.get("key"),
                "order": section.get("order"),
                "title": section.get("title"),
                "source_page": section.get("source_page"),
                "source_page_label": section.get("source_page_label"),
                "chapter_id": str(chapter.id) if chapter else None,
                "chapter_title": chapter.title if chapter else None,
                "covered": covered,
            }
        )

    def _format_chapter(section: dict) -> Chapter | None:
        number = section.get("number")
        label = f"投标文件格式 第{section.get('numeral')}项"
        for chapter in chapters:
            if chapter.archived:
                continue
            for key in (chapter.section_key or "").split(","):
                key = key.strip()
                if key == f"format:{number}" or key.startswith(f"format:{number}:"):
                    return chapter
            if label and label in (chapter.source or ""):
                return chapter
        return _covered_by_any_title(section.get("title") or "")

    format_section_items = []
    format_section_covered = 0
    for section in structure.get("format_sections") or []:
        chapter = _format_chapter(section)
        covered = chapter is not None
        if covered:
            format_section_covered += 1
        format_section_items.append(
            {
                "key": section.get("key"),
                "number": section.get("number"),
                "title": section.get("title"),
                "source_page": section.get("source_page"),
                "source_page_label": section.get("source_page_label"),
                "chapter_id": str(chapter.id) if chapter else None,
                "chapter_title": chapter.title if chapter else None,
                "covered": covered,
            }
        )

    # D15：方案内容清单覆盖率（content:N → 一级章节）
    contents_items = []
    contents_covered = 0
    for section in structure.get("scheme_contents") or []:
        chapter = level1_by_key.get(section.get("key"))
        if chapter is None:
            chapter = _covered_by_any_title(section.get("title") or "")
        covered = chapter is not None
        if covered:
            contents_covered += 1
        contents_items.append(
            {
                "key": section.get("key"),
                "order": section.get("order"),
                "title": section.get("title"),
                "source_page": section.get("source_page"),
                "source_page_label": section.get("source_page_label"),
                "chapter_id": str(chapter.id) if chapter else None,
                "chapter_title": chapter.title if chapter else None,
                "covered": covered,
            }
        )

    outline_source = (
        "tender_structure"
        if any(
            key.strip().startswith(("scoring:", "content:", "format:"))
            for ch in level1
            for key in (ch.section_key or "").split(",")
        )
        else "model"
    )
    structure_coverage = {
        "outline_source": outline_source,
        "document": structure.get("document"),
        "extraction_method": structure.get("extraction_method", "rules"),
        # D17：0 项时覆盖率不可用，禁止把 0/0 当作“全部通过”
        "structure_recognized": bool(
            scoring_section_items or format_section_items or contents_items
        ),
        "scoring_available": bool(scoring_section_items),
        "format_available": bool(format_section_items),
        "contents_available": bool(contents_items),
        "scoring_total": len(scoring_section_items),
        "scoring_covered": scoring_section_covered,
        "scoring_uncovered": [item for item in scoring_section_items if not item["covered"]],
        "scoring_sections": scoring_section_items,
        "contents_total": len(contents_items),
        "contents_covered": contents_covered,
        "contents_uncovered": [item for item in contents_items if not item["covered"]],
        "scheme_contents": contents_items,
        "format_total": len(format_section_items),
        "format_covered": format_section_covered,
        "format_uncovered": [item for item in format_section_items if not item["covered"]],
        "format_sections": format_section_items,
    }
    return {
        # 技术标：只有这些需要技术章节覆盖
        "technical_total": len(technical),
        "technical_available": bool(technical),
        "technical_coverage_note": (
            "" if technical else "结构未识别或未抽取到技术标评分项，覆盖率不可用（不是 0/0 通过）"
        ),
        "covered": len(technical_covered),
        "technical_covered": len(technical_covered),
        "uncovered": technical_uncovered_items,
        "technical_uncovered": technical_uncovered_items,
        "covered_ids": [str(r.id) for r in technical_covered],
        # 非技术标评分项：分别计数 + 条目摘要，不要求技术章节覆盖
        "commercial_count": len(commercial_items),
        "price_count": len(price_items),
        "rules_count": len(rules_items),
        "commercial": commercial_items,
        "price": price_items,
        "rules": rules_items,
        "commercial_items": commercial_items,
        "price_items": price_items,
        "rules_items": rules_items,
        # 兼容旧调用：scoring_total = 全部评分项数；covered = 技术标已覆盖数
        "scoring_total": len(scoring),
        # D11：招标结构覆盖率（评标办法评分项 + 投标文件格式）
        "tender_structure": structure_coverage,
        "outline_source": outline_source,
    }


# ---------------------------------------------------------------------------
# 生成入口
# ---------------------------------------------------------------------------


def _select_whitelist(
    db: Session, project_id: UUID
) -> tuple[list[RequirementRevision], list[str]]:
    all_reqs = cg.current_requirements(db, project_id)
    confirmed = [r for r in all_reqs if r.status == "confirmed"]
    warnings: list[str] = []
    if len(confirmed) >= 10:
        whitelist = confirmed
        if len(all_reqs) > len(confirmed):
            warnings.append(
                f"本次只使用 {len(confirmed)} 条已确认要求生成目录；另有 "
                f"{len(all_reqs) - len(confirmed)} 条未确认要求未参与映射。"
            )
    else:
        whitelist = all_reqs
        candidates = [r for r in whitelist if r.status == "candidate"]
        if candidates:
            warnings.append(
                f"含未确认要求 {len(candidates)} 条，仅供 POC 草稿；确认后可重新生成。"
            )
    return whitelist, warnings


def _merge_usage(total: dict, usage: dict) -> None:
    total["model"] = usage.get("model") or total.get("model") or ""
    total["input_tokens"] += int(usage.get("input_tokens") or 0)
    total["output_tokens"] += int(usage.get("output_tokens") or 0)
    total["retries"] += int(usage.get("retries") or 0)


def _demo_prompt(
    project: Project, requirements: list[RequirementRevision]
) -> tuple[str, str]:
    system = (
        "你是水利水电工程投标技术文件（技术标）编写专家。只输出一个合法 JSON 对象，"
        "不要 Markdown 代码块，不要任何解释。\n"
        "任务：把招标要求组织成 3 个代表章节（快速演示模式）。\n"
        "硬约束：\n"
        "1. requirement_revision_ids 只能从给定要求列表中选择，禁止编造 ID；\n"
        "2. 每章至少关联 1 条要求，优先覆盖否决项、评分项与强制性资格条件；\n"
        "3. title 不带“第X章”等自动编号，简洁明确；\n"
        "4. objective 用 1-2 句说明本章要回答什么；target_length 为 1200-3000 的整数；\n"
        "5. 必须正好 3 章，order_no 依次为 1/2/3，level 固定为 1。\n"
        '输出结构：{"chapters":[{"title":"...","objective":"...","level":1,'
        '"order_no":1,"target_length":1800,"requirement_revision_ids":["<uuid>", "..."]}]}'
    )
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        "",
        f"可选择的招标要求（共 {len(requirements)} 条，ID 必须原样使用）：",
    ]
    ordered = sorted(requirements, key=lambda r: (0 if cg._critical(r) else 1, r.category))
    lines.extend(cg._requirement_line(r) for r in ordered)
    lines.extend(
        [
            "",
            "请生成 3 个代表章节：项目理解与技术路线、重点难点及对策、质量/进度与成果交付。"
            "标题可以微调，但必须正好 3 章。只输出 JSON。",
        ]
    )
    return system, "\n".join(lines)


def _demo_validator(data: dict) -> None:
    chapters = data.get("chapters")
    if not isinstance(chapters, list) or len(chapters) != DEMO_CHAPTERS:
        raise ValueError(f"chapters 必须正好 {DEMO_CHAPTERS} 章")
    for idx, ch in enumerate(chapters):
        if not isinstance(ch, dict):
            raise ValueError(f"第 {idx + 1} 章不是对象")
        if not str(ch.get("title") or "").strip():
            raise ValueError(f"第 {idx + 1} 章缺少 title")
        ids = ch.get("requirement_revision_ids")
        if not isinstance(ids, list) or not ids:
            raise ValueError(f"第 {idx + 1} 章缺少 requirement_revision_ids")


def _normalize_demo(data: dict, by_id: dict[str, RequirementRevision], warnings: list[str]) -> list[dict]:
    out: list[dict] = []
    for idx, raw in enumerate(data.get("chapters") or []):
        raw_ids = raw.get("requirement_revision_ids") or []
        if isinstance(raw_ids, str):
            raw_ids = [raw_ids]
        valid_ids = []
        invalid_ids = []
        for value in raw_ids if isinstance(raw_ids, list) else []:
            sid = str(value)
            if sid in by_id:
                if sid not in valid_ids:
                    valid_ids.append(sid)
            else:
                invalid_ids.append(sid)
        if invalid_ids:
            warnings.append(
                f"第 {idx + 1} 章模型返回 {len(invalid_ids)} 个不在本次白名单内的要求 ID，已剔除。"
            )
        if not valid_ids:
            warnings.append(f"第 {idx + 1} 章没有映射到有效要求，生成正文时将回退使用项目要求。")
        try:
            target = int(raw.get("target_length") or 1800)
        except (TypeError, ValueError):
            target = 1800
        out.append(
            {
                "key": f"c{idx + 1}",
                "title": str(raw.get("title") or "").strip()[:200],
                "objective": str(raw.get("objective") or "").strip()[:2000] or None,
                "level": 1,
                "parent_key": None,
                "target_length": max(800, min(6000, target)),
                "requirement_revision_ids": valid_ids,
            }
        )
    return out


def unconfirm_outline(db: Session, user: User, project: Project) -> dict:
    """解除整份目录确认（仅 owner 由路由校验）。

    只把 confirmed 章节改回 draft；不删章节、不改正文、不归档。用于
    “目录已确认但需要按意见重新生成”的场景。
    """
    chapters = cg.active_chapters(db, project.id)
    if not chapters:
        raise err("NO_OUTLINE", "目录还不存在，无需解除确认", 409)
    changed: list[Chapter] = []
    for chapter in chapters:
        if chapter.status == "confirmed":
            chapter.status = "draft"
            changed.append(chapter)
    audit.record(
        db,
        user,
        "outline.unconfirm",
        "project",
        project.id,
        {
            "chapter_ids": [str(ch.id) for ch in changed],
            "unconfirmed": len(changed),
        },
    )
    db.commit()
    for chapter in chapters:
        db.refresh(chapter)
    return {
        "chapters": [cg.serialize_chapter(db, ch) for ch in chapters],
        "unconfirmed": len(changed),
    }


def generate_outline(
    db: Session,
    user: User,
    project: Project,
    *,
    demo: bool = False,
    instruction: str | None = None,
    action: str = "outline.generate",
) -> dict:
    instruction = (instruction or "").strip()
    existing = cg.active_chapters(db, project.id)
    if any(ch.status != "draft" for ch in existing):
        raise err(
            "OUTLINE_CONFIRMED",
            "目录已确认，不能重新生成；请先在 P04 解除目录确认（outline:unconfirm）后再试",
            409,
            {"suggestion": "调用 POST /projects/{id}/outline:unconfirm 解除确认，或新建项目版本。"},
        )

    whitelist, warnings = _select_whitelist(db, project.id)
    if not whitelist:
        raise err("NO_REQUIREMENTS", "项目还没有可用的招标要求，请先在 P03 抽取/确认要求", 422)
    skill, skill_error = skill_service.try_load_skill(engineering_type=project.engineering_type)
    if skill_error:
        raise err('SKILL_UNAVAILABLE', '专业包不可用，未替换原目录；请修复后重试。', 422)
    by_id = {str(r.id): r for r in whitelist}

    usage_total = {"model": "", "input_tokens": 0, "output_tokens": 0, "retries": 0}
    structure: dict | None = None
    mode = "standard"
    if demo:
        mode = "demo"
        system, prompt = _demo_prompt(project, whitelist)
        client = cg.quality_client(cg.AnthropicCompatClient)
        data, usage = cg._call_json(
            client, system, prompt, _demo_validator, purpose="outline-demo"
        )
        _merge_usage(usage_total, usage)
        normalized = _normalize_demo(data, by_id, warnings)
    else:
        structure = tender_structure.extract_tender_structure(db, project.id)
        if structure_is_incomplete(structure):
            scoring = structure.get("scoring_sections") or []
            formats = structure.get("format_sections") or []
            raise err(
                "STRUCTURE_INCOMPLETE",
                "招标文件结构提取不完整，已禁止生成劣化目录（例如只拿 1 个评分项生成单章目录）",
                422,
                {
                    "scoring_count": len(scoring),
                    "contents_count": 0,
                    "format_count": len(formats),
                    "scoring_titles": [item.get("title") for item in scoring],
                    "format_titles": [item.get("title") for item in formats],
                    "suggestion": (
                        "请先在 P02 检查招标文件是否有文字层/OCR，确认“评标办法评分项”"
                        "与“投标文件格式 方案内容清单”两处原文可读后重试；"
                        "或在 P04 手工新增章节。"
                    ),
                },
            )
        if structure.get("scoring_sections") or structure.get("scheme_contents"):
            mode = "tender_structure"
            normalized, structure_warnings = _build_tender_outline(
                project, whitelist, structure, skill=skill
            )
            warnings.extend(w for w in structure_warnings if w not in warnings)
            warnings.extend(w for w in structure.get("warnings", []) if w not in warnings)
            if instruction:
                normalized, adjust_warnings = apply_outline_instruction(
                    project, normalized, instruction, usage_total
                )
                warnings.extend(w for w in adjust_warnings if w not in warnings)
        else:
            mode = "model"
            warnings.extend(w for w in structure.get("warnings", []) if w not in warnings)
            scoring = [r for r in whitelist if r.category == "scoring"]
            scoring_ids = {str(r.id) for r in scoring}
            format_reqs = [
                r for r in whitelist if r.category == "format" and _is_directory_format(r)
            ]
            block_section, _ = load_block_sections(db, project.id)
            system, base_prompt = _build_plan_prompt(
                project,
                whitelist,
                scoring,
                format_reqs,
                block_section,
                tender_format_sections=structure.get("format_sections") or [],
            )
            if instruction:
                base_prompt += (
                    "\n\n【用户修改意见（必须遵守）】\n"
                    + instruction
                    + "\n请在满足上述硬约束的前提下，按修改意见调整章节取舍、命名与顺序。"
                )
            prompt = base_prompt
            client = cg.quality_client(cg.AnthropicCompatClient)
            errors: list[str] = []
            for attempt in range(3):
                data, usage = cg._call_json(
                    client, system, prompt, _plan_validator, purpose="outline-plan"
                )
                _merge_usage(usage_total, usage)
                normalized, extra_warnings, errors = _validate_plan(data, by_id, scoring_ids)
                warnings.extend(w for w in extra_warnings if w not in warnings)
                if not errors:
                    break
                if attempt < 2:
                    prompt = base_prompt + "\n\n【上一次输出不合格，必须修正】\n" + "\n".join(
                        f"- {e}" for e in errors
                    )
            if errors:
                raise LLMError(
                    "LLM_OUTPUT_INVALID",
                    "目录规划连续 3 次不合格：" + "；".join(errors[:5]),
                )

    # 模型调用期间目录可能已被人工确认：返回前重新检查
    existing = cg.active_chapters(db, project.id)
    if any(ch.status != "draft" for ch in existing):
        raise err(
            "OUTLINE_CONFIRMED",
            "目录在生成期间已被确认，本次生成结果未保存；请刷新后查看当前目录",
            409,
        )

    normalized = document_policy.apply_to_outline(normalized)
    current_skill, skill_error = skill_service.try_load_skill(engineering_type=project.engineering_type)
    if skill_error:
        raise err('SKILL_UNAVAILABLE', '专业包不可用，未替换原目录；请修复后重试。', 422)
    if current_skill['content_hash'] != skill['content_hash']:
        raise err('SKILL_CHANGED_DURING_PLANNING', '生成目录期间专业包已变更，未替换原目录；请重试。', 409)
    unsupported = preflight_skill_bindings(normalized, skill)
    if unsupported:
        raise err('OUTLINE_GUIDANCE_UNRESOLVED',
                  '新目录包含尚未绑定专业指引的章节，未替换原目录；请先核对目录依据与专业包。',
                  422, {'chapters': unsupported})
    archived, revisions_marked = _archive_existing_chapters(db, project.id)
    created = _create_chapters(db, user, project, normalized, warnings)
    if not created:
        db.rollback()
        raise LLMError("LLM_OUTPUT_INVALID", "模型没有产出任何有效章节，请重试")

    coverage = compute_coverage(db, project.id, created, structure=structure)
    if coverage["uncovered"]:
        warnings.append(
            f"有 {len(coverage['uncovered'])} 条技术标评分项未被任何章节覆盖，"
            "请查看覆盖矩阵并手工补章或调整关联要求。"
        )
    if coverage["commercial_count"] or coverage["price_count"] or coverage["rules_count"]:
        warnings.append(
            f"另有商务/资信 {coverage['commercial_count']} 条、报价 {coverage['price_count']} 条、"
            f"评标规则 {coverage['rules_count']} 条评分项不由技术标章节响应，已从技术覆盖中剔除。"
        )
    tender_cov = coverage.get("tender_structure") or {}
    if tender_cov.get("scoring_total") and tender_cov.get("scoring_uncovered"):
        warnings.append(
            f"有 {len(tender_cov['scoring_uncovered'])} 个评标办法评分项没有对应一级章节，"
            "请核对招标结构提取结果。"
        )
    if tender_cov.get("format_total") and tender_cov.get("format_uncovered"):
        warnings.append(
            f"有 {len(tender_cov['format_uncovered'])} 个投标文件格式章节没有对应章节/小节，"
            "请人工补充。"
        )
    audit.record(
        db,
        user,
        action,
        "project",
        project.id,
        {
            # 兼容 D9 审计口径：模型规划仍记 standard；D11 结构优先记 tender_structure
            "mode": "standard" if mode == "model" else mode,
            "chapter_count": len(created),
            "level1_count": sum(1 for ch in created if ch.level == 1),
            "archived_previous": archived,
            "revisions_marked_recheck": revisions_marked,
            "instruction": instruction[:500] or None,
            "instruction_provided": bool(instruction),
            "extraction_method": (structure or {}).get("extraction_method"),
            "requirement_pool": len(whitelist),
            "scoring_total": coverage["scoring_total"],
            "scoring_covered": coverage["covered"],
            "scoring_uncovered": len(coverage["uncovered"]),
            "technical_total": coverage["technical_total"],
            "technical_covered": coverage["covered"],
            "technical_uncovered": len(coverage["uncovered"]),
            "commercial_count": coverage["commercial_count"],
            "price_count": coverage["price_count"],
            "rules_count": coverage["rules_count"],
            "structure_scoring_total": tender_cov.get("scoring_total", 0),
            "structure_format_total": tender_cov.get("format_total", 0),
            "structure_contents_total": tender_cov.get("contents_total", 0),
            "structure_document_id": ((structure or {}).get("document") or {}).get("id"),
            "chapter_ids": [str(ch.id) for ch in created],
            "model": usage_total["model"],
            "input_tokens": usage_total["input_tokens"],
            "output_tokens": usage_total["output_tokens"],
        },
    )
    db.commit()
    for ch in created:
        db.refresh(ch)

    return {
        "chapters": [cg.serialize_chapter(db, ch) for ch in created],
        "coverage": coverage,
        "warnings": warnings,
        "usage": usage_total,
        "mode": mode,
        "instruction": instruction or None,
        "archived_previous": archived,
        "revisions_marked_recheck": revisions_marked,
        "structure": {
            "document": (structure or {}).get("document"),
            "scoring_sections": (structure or {}).get("scoring_sections", []),
            "format_sections": (structure or {}).get("format_sections", []),
            "scheme_contents": (structure or {}).get("scheme_contents", []),
            "extraction_method": (structure or {}).get("extraction_method", "rules"),
            "reference": HISTORICAL_STRUCTURE_SOURCE if mode == "tender_structure" else None,
        },
    }


# ---------------------------------------------------------------------------
# 手工新增 / 删除
# ---------------------------------------------------------------------------


def create_chapter_manual(db: Session, user: User, project: Project, body) -> Chapter:
    title = str(body.title or "").strip()
    if not title:
        raise err("TITLE_REQUIRED", "章节标题不能为空", 422)
    parent = None
    level = 1
    if getattr(body, "parent_id", None):
        parent = (
            db.query(Chapter)
            .filter(
                Chapter.id == body.parent_id,
                Chapter.project_id == project.id,
                Chapter.archived.is_(False),
            )
            .first()
        )
        if parent is None:
            raise err("PARENT_NOT_FOUND", "父章节不存在或已归档", 422)
        if parent.level >= 2:
            raise err("PARENT_LEVEL_INVALID", "POC 最多支持两级目录", 422)
        level = 2

    requirement_ids = _validate_requirement_ids(
        db, project.id, getattr(body, "requirement_revision_ids", None) or []
    )
    target = getattr(body, "target_length", None)
    if target is not None:
        target = int(target)
        if target < 200 or target > 20000:
            raise err("TARGET_LENGTH_INVALID", "目标字数必须在 200-20000 之间", 422)

    siblings = cg.active_siblings(db, project.id, parent.id if parent else None)
    position = len(siblings) + 1
    if getattr(body, "order_no", None) is not None:
        position = max(1, min(int(body.order_no), len(siblings) + 1))

    chapter = Chapter(
        tenant_id=user.tenant_id,
        project_id=project.id,
        parent_id=parent.id if parent else None,
        title=title[:200],
        level=level,
        order_no=position,
        objective=(str(body.objective).strip()[:2000] or None)
        if getattr(body, "objective", None)
        else None,
        requirement_revision_ids=requirement_ids,
        owner_id=user.id,
        target_length=target,
        status="draft",
        archived=False,
        created_by=user.id,
    )
    # 先临时给同父章节一个不冲突的序号，再统一重排
    siblings.insert(position - 1, chapter)
    for idx, ch in enumerate(siblings):
        ch.order_no = -(idx + 1)
    db.add(chapter)
    db.flush()
    for idx, ch in enumerate(siblings):
        ch.order_no = idx + 1
    db.flush()
    audit.record(
        db,
        user,
        "chapter.create",
        "chapter",
        chapter.id,
        {
            "title": chapter.title,
            "level": chapter.level,
            "parent_id": str(chapter.parent_id) if chapter.parent_id else None,
            "order_no": chapter.order_no,
            "requirement_count": len(requirement_ids),
        },
    )
    db.commit()
    db.refresh(chapter)
    return chapter


def _validate_requirement_ids(db: Session, project_id: UUID, values: list) -> list[str]:
    wanted = [str(x) for x in values]
    rows = (
        db.query(RequirementRevision)
        .filter(
            RequirementRevision.project_id == project_id,
            RequirementRevision.status.in_(("candidate", "confirmed")),
        )
        .all()
    )
    allowed = {str(r.id) for r in rows}
    bad = [x for x in wanted if x not in allowed]
    if bad:
        raise err(
            "REQUIREMENT_NOT_IN_PROJECT",
            "关联要求必须属于同一项目且为现行候选/已确认条目",
            422,
            {"invalid_ids": bad},
        )
    return list(dict.fromkeys(wanted))


def delete_chapter(db: Session, user: User, chapter: Chapter) -> dict:
    if chapter.archived:
        raise err("CHAPTER_ARCHIVED", "该章节属于已归档的旧目录，不能删除", 409)
    if chapter.status != "draft":
        raise err("CHAPTER_NOT_DRAFT", "只能删除草稿章节；已确认章节请先解除确认", 409)
    children = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == chapter.project_id,
            Chapter.parent_id == chapter.id,
            Chapter.archived.is_(False),
        )
        .all()
    )
    targets = [chapter, *children]
    target_ids = [ch.id for ch in targets]
    revision_count = (
        db.query(cg.ChapterRevision)
        .filter(cg.ChapterRevision.chapter_id.in_(target_ids))
        .count()
    )
    if revision_count:
        raise err(
            "CHAPTER_HAS_REVISIONS",
            "章节已有正文版本，不能删除；请先删除版本或保留归档",
            409,
            {"revision_count": revision_count},
        )
    history_count = (
        db.query(ChapterPlanHistory)
        .filter(ChapterPlanHistory.chapter_id.in_(target_ids))
        .count()
    )
    if history_count:
        raise err(
            "CHAPTER_HAS_HISTORY",
            "章节已有目录修订历史（按意见重做记录），不能删除；请保留章节或归档",
            409,
            {"history_count": history_count},
        )
    parent_id = chapter.parent_id
    db.query(Chapter).filter(Chapter.id.in_(target_ids)).delete(synchronize_session=False)
    db.flush()
    siblings = cg.active_siblings(db, chapter.project_id, parent_id)
    cg.resequence_siblings(db, siblings)
    audit.record(
        db,
        user,
        "chapter.delete",
        "chapter",
        chapter.id,
        {
            "title": chapter.title,
            "level": chapter.level,
            "parent_id": str(parent_id) if parent_id else None,
            "deleted_children": len(children),
            "deleted": len(target_ids),
        },
    )
    db.commit()
    return {
        "deleted": True,
        "chapter_id": str(chapter.id),
        "deleted_children": len(children),
    }


def serialize_plan_history(history) -> dict:
    return {
        "id": str(history.id),
        "chapter_id": str(history.chapter_id),
        "old_values": history.old_values or {},
        "new_values": history.new_values or {},
        "instruction": history.instruction,
        "actor_id": str(history.actor_id),
        "created_at": history.created_at.isoformat() if history.created_at else None,
    }

"""D16：子大纲先行（生成正文前的本章二级标题骨架）。

混合策略：规则骨架优先，LLM 只做“补要点/补少量小节”的轻量增强：
- 规则来源：skill chapters/*.md 的“推荐二级结构” + 本章标题的多主题拆分 + 蓝图 key_points；
- 硬约束：3~7 个二级标题；不得与本项目其他一级章节标题同名；
- 多主题章节必须为每个主题保留至少一个包含主题词的小节（生成后仍由 topic_coverage 复核）。

子大纲只作为提示词骨架写入 ChapterRevision.sub_outline，不新建 Chapter 记录；
“按意见重做本章目录（replan）”仍走原有逻辑，两者互不覆盖。
"""
from __future__ import annotations

import json
import logging
import re
from uuid import UUID

from sqlalchemy.orm import Session

from app.config import settings
from app.llm import AnthropicCompatClient, LLMError, quality_client
from app.models import Chapter, Project
from app.services import blueprint as blueprint_service
from app.services import skills as skill_service
from app.services import topic_coverage

logger = logging.getLogger(__name__)

SUB_OUTLINE_MAX_TOKENS = 4096
MIN_SECTIONS = 3
MAX_SECTIONS = 7
_NUMBERED_RE = re.compile(r"^\s*\d+[.、)）]\s*(.+?)\s*$")
_HEADING_RE = re.compile(r"^#{1,6}\s+")
_FORBIDDEN_SUFFIX = "工作"


def _normalize_title(text: str) -> str:
    return re.sub(r"\s+", "", str(text or ""))


def _parse_recommended_structure(content: str) -> list[str]:
    """解析 skill 章节文件中“推荐二级结构”下的编号列表。"""
    lines = str(content or "").splitlines()
    started = False
    collected: list[str] = []
    for raw in lines:
        line = raw.strip()
        if not started:
            if line.startswith("##") and "推荐二级结构" in line:
                started = True
            continue
        if not line:
            if collected:
                break
            continue
        if line.startswith("#"):
            break
        match = _NUMBERED_RE.match(line)
        if match:
            title = re.sub(r"[。；;]+$", "", match.group(1)).strip()
            if title:
                collected.append(title)
            continue
        if collected:
            break
    return collected


def _guidance_sections(skill: dict | None, chapter: Chapter) -> list[str]:
    if skill is None:
        return []
    guidance = skill_service.select_chapter_guidance(
        chapter.title, skill=skill, section_key=chapter.section_key
    )
    if guidance is None:
        return []
    return _parse_recommended_structure(guidance.get("content") or "")


def _shared_suffix(title: str) -> str:
    """“质量、进度、保密等保证措施” → 返回“保证措施”，用于给主题小节补全称呼。"""
    value = str(title or "")
    if "等" not in value:
        return ""
    tail = value.split("等", 1)[1].strip(" 。；;、，,")
    return tail if 2 <= len(tail) <= 8 else ""


def _decorate_topic(topic: str, title: str) -> str:
    suffix = _shared_suffix(title)
    if suffix and not topic.endswith(suffix):
        return f"{topic}{suffix}"
    return topic


def _topic_sections(title: str) -> list[str]:
    topics = topic_coverage.expand_topics(title)
    if len(topics) < 2:
        return []
    return [_decorate_topic(topic, title) for topic in topics]


def _other_root_titles(db: Session, project_id: UUID, chapter_id: UUID) -> list[str]:
    rows = (
        db.query(Chapter)
        .filter(
            Chapter.project_id == project_id,
            Chapter.parent_id.is_(None),
            Chapter.level == 1,
            Chapter.archived.is_(False),
            Chapter.id != chapter_id,
        )
        .all()
    )
    return [row.title for row in rows]


def _avoid_forbidden(titles: list[str], forbidden: set[str]) -> list[str]:
    cleaned: list[str] = []
    for title in titles:
        value = title.strip()
        guard = 0
        while _normalize_title(value) in forbidden and guard < 3:
            value = f"{value}{_FORBIDDEN_SUFFIX}"
            guard += 1
        if value and _normalize_title(value) not in {_normalize_title(x) for x in cleaned}:
            cleaned.append(value)
    return cleaned


def _default_sections(chapter_title: str, key_points: list[str]) -> list[str]:
    topics = _topic_sections(chapter_title)
    if topics:
        return topics
    # 从蓝图要点中截取较短的名词短语作标题；过长则不采用
    candidates: list[str] = []
    for point in key_points:
        text = re.sub(r"^[\d.、)）\s]+", "", str(point or "")).strip()
        if 2 <= len(text) <= 24:
            candidates.append(text)
        if len(candidates) >= 4:
            break
    base = candidates or ["工作理解与响应思路", "工作方法与技术路线", "组织保障与成果交付"]
    return base


def _section_point(title: str, chapter: Chapter) -> str:
    """按小节标题给出可写实的方法提示（通用关键词，不绑定项目）。"""
    chapter_title = str(getattr(chapter, 'title', '') or '')
    if '安全保证措施' in chapter_title:
        return f'围绕{title}说明实际作业风险、预防与监护措施、停作撤离和恢复核验、责任岗位及记录；设计成果安全、外业安全和现场技术服务分别落实，不写成工程方案比选或实名人员简历。'
    if any(word in chapter_title for word in ('机构设置', '组织机构', '岗位职责')):
        if any(word in title for word in ('机构', '岗位关系')):
            return '说明项目负责人、设计与勘察负责人及各专业/技术人员的上级关系，输出岗位、上级岗位、职责表供绘图；表内父节点逐字匹配独立行。职能分类不当作汇报层级，不重列实名资格表。'
        if '职责' in title:
            return '按本项目有依据的岗位逐一写技术任务、提资对象与成果责任，不漏已有独立专业；职责与组织关系表一致，编制与独立校审分开，不写成工程方案比选或实名人员简历。'
        if '人员' in title:
            return '说明已有岗位在各阶段的协同、兼任职能与替补交接；依据岗位清单覆盖专业，不重复实名资格表，不把历史输入写成当前到位证明。'
        if any(word in title for word in ('输入', '成果', '校审', '纠正', '策划', '协同')):
            return f'围绕{title}写实际责任岗位、触发时点、执行检查、专业交接与记录成果；职责型章节不展开堤型比选或重复质量措施全文，不编造公司已有部门。'
    if any(word in title for word in ("人员", "资格", "岗位")):
        return "依据已采用的完整人员清单写姓名、岗位、专业、资格与分工，逐人保留来源字段；分层人数相加须与总人数一致，不重复计人，不改写为工程方案比选。"
    if "测绘" in title or "测量" in title:
        return "说明控制测量与地形测量采用的坐标/高程系统、测图比例尺与精度要求、成果形式及复核方式。"
    if "勘察" in title and "设计" not in title:
        return "说明地质测绘、勘探（钻探/物探/原位测试）、试验检测的手段选择、布置原则与成果要求；不编造孔数、孔深。"
    if "设计" in title:
        return "说明设计输入、总体布置与方案比选（含典型断面、结构型式、施工条件比较）及推荐理由。"
    if "设备" in title:
        return "说明拟投入的测绘、勘察、试验设备类型与配置原则，不编造具体型号和数量。"
    return f"说明{title}的工作内容、依据、方法、资源保障与成果，避免只写口号。"


def _assemble(
    chapter: Chapter,
    guidance_titles: list[str],
    key_points: list[str],
    forbidden: set[str],
) -> list[dict]:
    topic_titles = _topic_sections(chapter.title)
    titles: list[str] = []
    seen: set[str] = set()

    def add(value: str) -> None:
        title = str(value or "").strip()
        key = _normalize_title(title)
        if not title or key in seen:
            return
        seen.add(key)
        titles.append(title)

    # 专业包骨架优先；多主题只补“骨架里没有覆盖”的主题小节，避免重复与超限
    for title in guidance_titles:
        add(title)
    for title in topic_titles:
        if not any(topic_coverage.topic_covered(title, [current]) for current in titles):
            add(title)
    # 只有专业包/主题都没给出骨架时才用通用兜底
    if not titles:
        for title in _default_sections(chapter.title, key_points):
            add(title)

    titles = _avoid_forbidden(titles, forbidden)
    if len(titles) > MAX_SECTIONS:
        topics = topic_coverage.expand_topics(chapter.title) if len(topic_coverage.expand_topics(chapter.title)) >= 2 else []
        mandatory = [
            title
            for title in titles
            if any(topic_coverage.topic_covered(topic, [title]) for topic in topics)
        ]
        keep = titles[:MAX_SECTIONS]
        # 按原顺序截断，但用主题小节替换末尾的非主题小节，保证多主题不漏
        for required in mandatory:
            if required in keep:
                continue
            for index in range(len(keep) - 1, -1, -1):
                if keep[index] not in mandatory:
                    keep[index] = required
                    break
        titles = keep
    return [{"title": title, "point": _section_point(title, chapter)} for title in titles]


# ---------------------------------------------------------------------------
# 可选 LLM 增强
# ---------------------------------------------------------------------------


def _llm_prompt(
    project: Project,
    chapter: Chapter,
    key_points: list[str],
    rule_sections: list[dict],
    topics: list[str],
    forbidden: list[str],
    *, refine_only: bool = False,
) -> tuple[str, str]:
    system = (
        "你是水利水电工程技术标的总编。只输出一个合法 JSON 对象，不要 Markdown 代码块，不要解释。\n"
        "任务：为即将生成的一级章节设计二级小节骨架（3~7 个）。\n"
        "硬约束：\n"
        "1. 小节标题必须具体、可写，禁止照抄全局一级目录；不得与本项目其他一级章节同名；\n"
        "2. 本章标题含多个并列主题时，每个主题至少一个小节，且小节标题包含主题词；\n"
        "3. 每节给一句写作要点（写什么、用什么方法/依据、交付什么），不得编造项目数值；\n"
        '输出结构：{"sections":[{"title":"...","point":"..."}]}'
    )
    lines = [
        f"项目名称：{project.name}",
        f"工程类型：{project.engineering_type}；服务阶段：{project.service_stage}",
        f"本章标题：{chapter.title}",
        f"本章目标：{chapter.objective or '（未填写）'}",
    ]
    if topics and len(topics) >= 2:
        lines.append(f"本章并列主题（每个主题至少一个小节）：{'、'.join(topics)}")
    if key_points:
        lines.append("蓝图给出的本章写作要点：")
        lines.extend(f"- {point}" for point in key_points[:8])
    if rule_sections:
        lines.append("专业包推荐骨架（可沿用/改写，不要照抄其他一级章节标题）：")
        lines.extend(f"- {item['title']}" for item in rule_sections)
    if forbidden:
        lines.append(f"禁止使用（其他一级章节标题）：{'、'.join(forbidden[:30])}")
    lines.append("请输出 3~7 个二级小节。只输出 JSON。")
    if refine_only:
        lines.append("专业包骨架已经核对完整；只按给定标题逐项补充写作要点，不新增、改名或用近义标题重复追加小节。")
    return system, "\n".join(lines)


def _extract_json(text: str) -> dict:
    value = str(text or "").strip()
    if value.startswith("```"):
        value = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", value)
        value = re.sub(r"\s*```$", "", value)
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("找不到 JSON 对象")
    data = json.loads(value[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象")
    return data


def _merge_llm(
    raw: list,
    rule_sections: list[dict],
    forbidden: set[str],
    *, allow_extra: bool = True,
) -> tuple[list[dict], list[str]]:
    warnings: list[str] = []
    points_by_title = {
        _normalize_title(item["title"]): str(item.get("point") or "").strip()
        for item in rule_sections
    }
    merged = [dict(item) for item in rule_sections]
    existing = {_normalize_title(item["title"]) for item in merged}
    for item in raw:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        point = str(item.get("point") or "").strip()
        if not title:
            continue
        key = _normalize_title(title)
        if key in forbidden:
            warnings.append(f"LLM 子大纲小节“{title}”与其他一级章节同名，已忽略。")
            continue
        if key in existing:
            if point:
                for section in merged:
                    if _normalize_title(section["title"]) == key:
                        section["point"] = point
            continue
        if not allow_extra:
            warnings.append(f"专业包要求只细化既有骨架，已忽略新增小节“{title}”。")
            continue
        if len(merged) >= MAX_SECTIONS:
            continue
        existing.add(key)
        merged.append({"title": title, "point": point or _section_point(title, None)})
    if len(merged) < MIN_SECTIONS:
        warnings.append("LLM 子大纲小节不足，已用规则骨架补足。")
    if len(merged) > MAX_SECTIONS:
        merged = merged[:MAX_SECTIONS]
    return merged, warnings


def build_sub_outline(
    db: Session,
    project: Project,
    chapter: Chapter,
    *,
    blueprint_json: dict | None = None,
    skill: dict | None = None,
    use_llm: bool | None = None,
) -> dict:
    """构建本章子大纲（不落库，由调用方写入 revision.sub_outline）。"""
    if use_llm is None:
        use_llm = bool(settings.sub_outline_llm)
    warnings: list[str] = []
    forbidden_titles = _other_root_titles(db, project.id, chapter.id)
    forbidden = {_normalize_title(title) for title in forbidden_titles}

    entry = blueprint_service.blueprint_chapter_entry(blueprint_json, chapter)
    key_points = [str(point) for point in ((entry or {}).get("key_points") or []) if str(point).strip()]
    guidance_titles = _guidance_sections(skill, chapter)
    guidance = skill_service.select_chapter_guidance(chapter.title, skill=skill, section_key=chapter.section_key) if skill else None
    refine_only = bool(guidance and guidance.get("outline_policy") == "refine_only")
    rule_sections = _assemble(chapter, guidance_titles, key_points, forbidden)
    topics = topic_coverage.expand_topics(chapter.title)
    source = "skill" if guidance_titles else ("blueprint" if key_points else "rules")
    if len(topics) >= 2:
        source += "+topics"

    sections = rule_sections
    usage = {"model": "", "input_tokens": 0, "output_tokens": 0}
    if use_llm:
        try:
            system, prompt = _llm_prompt(
                project, chapter, key_points, rule_sections, topics, forbidden_titles, refine_only=refine_only
            )
            client = quality_client(AnthropicCompatClient)
            result = client.chat(system, [{"role": "user", "content": prompt}], max_tokens=SUB_OUTLINE_MAX_TOKENS, thinking=False)
            usage = {
                "model": result.model,
                "requested_model": client.model,
                "input_tokens": int(result.input_tokens or 0),
                "output_tokens": int(result.output_tokens or 0),
            }
            data = _extract_json(result.text)
            raw = data.get("sections")
            if not isinstance(raw, list) or not raw:
                raise ValueError("sections 必须是非空数组")
            sections, merge_warnings = _merge_llm(raw, rule_sections, forbidden, allow_extra=not refine_only)
            warnings.extend(merge_warnings)
            source += "+llm"
        except (LLMError, ValueError, json.JSONDecodeError) as exc:
            warnings.append(f"子大纲 LLM 增强失败（{type(exc).__name__}），已使用规则骨架：{str(exc)[:120]}")

    # 最终兜底：3~7 个、去重、避开其他一级章节标题
    titles = _avoid_forbidden([item["title"] for item in sections], forbidden)
    if len(titles) < MIN_SECTIONS:
        extra = _default_sections(chapter.title, key_points)
        titles = _avoid_forbidden(titles + extra, forbidden)
    while len(titles) < MIN_SECTIONS:
        titles.append(f"工作措施与保障{len(titles) + 1}")
    titles = titles[:MAX_SECTIONS]
    # 最终保证：多主题章节的每个主题在子大纲里都有落点（LLM 新增小节可能挤掉）
    if len(topics) >= 2:
        for topic in topics:
            if any(topic_coverage.topic_covered(topic, [title]) for title in titles):
                continue
            name = _decorate_topic(topic, chapter.title)
            if len(titles) < MAX_SECTIONS:
                titles.append(name)
                continue
            mandatory = [
                title
                for title in titles
                if any(topic_coverage.topic_covered(item, [title]) for item in topics)
            ]
            for index in range(len(titles) - 1, -1, -1):
                if titles[index] not in mandatory:
                    titles[index] = name
                    break
    final_sections = []
    for title in titles:
        existing = next(
            (item for item in sections if _normalize_title(item["title"]) == _normalize_title(title)),
            None,
        )
        final_sections.append(
            {
                "title": title,
                "point": (existing or {}).get("point") or _section_point(title, chapter),
            }
        )
    return {
        "sections": final_sections,
        "source": source,
        "topics": topics,
        "warnings": warnings,
        "forbidden_titles": forbidden_titles,
        "usage": usage,
    }


def plan_prompt_section(sub_outline: dict | None) -> str | None:
    """把子大纲转成提示词段落。"""
    if not sub_outline or not sub_outline.get("sections"):
        return None
    lines = ["【本章子大纲（必须按顺序写入正文，每个标题对应一个 heading level=2）】"]
    for index, section in enumerate(sub_outline["sections"], start=1):
        point = str(section.get("point") or "").strip()
        lines.append(f"{index}. {section.get('title')}" + (f"——{point}" if point else ""))
    lines.append(
        "以上子大纲是本章骨架：不得照抄全局一级章节标题，不得遗漏任何子大纲小节；"
        "每个小节至少 3 段实质内容。"
    )
    return "\n".join(lines)

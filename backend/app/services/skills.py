"""D14：专业能力包（skill）加载、章节匹配、提示词拼装与确定性审查。

设计约束：
- skill 是“文件 + 数据库版本记录”的组合；文件是生效内容，SkillVersion 只记录版本/哈希/启停；
- 加载失败必须显式报错，由调用方决定 fallback（章节生成不得因 skill 缺失整体失败）；
- 只读取 backend/skills 下的文件，不访问网络，不执行第三方代码；
- 术语、规则与提示词全部来自本项目 skills 目录，不在代码里硬编码章节正文。
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path
from uuid import UUID

import yaml
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import SkillVersion, User

SKILLS_DIR = Path(__file__).resolve().parents[2] / "skills"
DEFAULT_SKILL_NAME = "water_design_v1"
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
IGNORE_NAMES = {"versions", "__pycache__", ".pytest_cache"}


class SkillError(Exception):
    """skill 目录缺失、manifest 非法或文件不完整。"""

    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


# ---------------------------------------------------------------------------
# 读取与校验
# ---------------------------------------------------------------------------


def _skill_dir(name: str, root: Path | None = None) -> Path:
    return Path(root or SKILLS_DIR) / name


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SkillError("SKILL_FILE_MISSING", f"专业包文件不可读：{path.name}（{exc}）") from exc


def _read_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(_read_text(path))
    except yaml.YAMLError as exc:
        raise SkillError("SKILL_YAML_INVALID", f"专业包 YAML 解析失败：{path.name}") from exc
    if not isinstance(data, dict):
        raise SkillError("SKILL_YAML_INVALID", f"专业包 YAML 顶层必须是对象：{path.name}")
    return data


def _load_rules(path: Path) -> list[dict]:
    if not path.exists():
        return []
    data = _read_yaml(path)
    rules = data.get("rules") or []
    if not isinstance(rules, list):
        raise SkillError("SKILL_RULES_INVALID", f"规则文件 rules 必须是数组：{path.name}")
    return [item for item in rules if isinstance(item, dict) and item.get("code")]


def parse_version(value: str) -> tuple[int, int, int]:
    match = SEMVER_RE.match(str(value or "").strip())
    if not match:
        raise SkillError("SKILL_VERSION_INVALID", f"专业包版本必须形如 1.0.0：{value!r}")
    return tuple(int(x) for x in match.groups())  # type: ignore[return-value]


def bump_patch(version: str) -> str:
    major, minor, patch = parse_version(version)
    return f"{major}.{minor}.{patch + 1}"


def load_skill(name: str = DEFAULT_SKILL_NAME, *, root: Path | None = None, archived_version: str | None = None) -> dict:
    """读取 manifest 与全部章节/规则文件，校验版本与文件完整性。"""
    skill_dir = _skill_dir(name, root)
    if archived_version is not None:
        parse_version(archived_version)
        skill_dir = skill_dir / 'versions' / archived_version
    manifest_path = skill_dir / "manifest.yaml"
    if not manifest_path.exists():
        raise SkillError("SKILL_NOT_FOUND", f"专业包不存在：{name}")
    manifest = _read_yaml(manifest_path)
    if str(manifest.get("name") or "") != name:
        raise SkillError("SKILL_NAME_MISMATCH", "manifest.name 与请求的专业包名不一致")
    version = str(manifest.get("version") or "")
    parse_version(version)
    if archived_version is not None and version != archived_version:
        raise SkillError('SKILL_VERSION_MISMATCH', '归档专业包版本与目录不一致')
    if not str(manifest.get("scope") or "").strip():
        raise SkillError("SKILL_MANIFEST_INVALID", "manifest 缺少 scope")
    if not str(manifest.get("status") or "").strip():
        raise SkillError("SKILL_MANIFEST_INVALID", "manifest 缺少 status")

    system_path = skill_dir / "system.md"
    system = _read_text(system_path)

    chapters_raw = manifest.get("chapters") or []
    if not isinstance(chapters_raw, list) or not chapters_raw:
        raise SkillError("SKILL_MANIFEST_INVALID", "manifest 缺少 chapters")
    chapters: dict[str, dict] = {}
    chapter_list: list[dict] = []
    for item in chapters_raw:
        if not isinstance(item, dict) or not item.get("key") or not item.get("file"):
            raise SkillError("SKILL_MANIFEST_INVALID", "chapters 条目必须包含 key/file")
        key = str(item["key"])
        rel = str(item["file"])
        content = _read_text(skill_dir / rel)
        outline_policy = str(item.get("outline_policy") or "expand")
        if outline_policy not in {"expand", "refine_only"}:
            raise SkillError("SKILL_MANIFEST_INVALID", f"非法 outline_policy：{outline_policy}")
        recommended_length = item.get('recommended_length')
        if recommended_length is not None and (type(recommended_length) is not int or not 800 <= recommended_length <= 10000):
            raise SkillError('SKILL_MANIFEST_INVALID', 'recommended_length须为800至10000的整数')
        exact_titles = item.get("exact_titles") or []
        if not isinstance(exact_titles, list) or any(not isinstance(t, str) or not t.strip() for t in exact_titles):
            raise SkillError("SKILL_MANIFEST_INVALID", "exact_titles须为非空标题字符串数组")
        entry = {
            "exact_titles": [t.strip() for t in exact_titles],
            "key": key,
            "title": str(item.get("title") or key),
            "file": rel,
            "keywords": [str(x) for x in (item.get("keywords") or []) if str(x)],
            "content": content,
            "outline_policy": outline_policy,
            "method_topics": item.get('method_topics') or [],
            "section_profile_file": item.get('section_profile_file'),
            "recommended_length": recommended_length,
        }
        if key in chapters:
            raise SkillError("SKILL_MANIFEST_INVALID", f"chapters key 重复：{key}")
        chapters[key] = entry
        chapter_list.append(entry)

    method_topics = {}
    if any(entry['method_topics'] for entry in chapter_list):
        method_topics = _read_yaml(skill_dir / 'river_methods.yaml')
        for entry in chapter_list:
            topics = entry['method_topics']
            if not isinstance(topics, list) or any(not isinstance(t, str) or t not in method_topics for t in topics):
                raise SkillError('SKILL_MANIFEST_INVALID', 'method_topics必须引用专业包内已有的方法卡')

    rules_cfg = manifest.get("rules") or {}
    rules = _load_rules(skill_dir / str(rules_cfg.get("file") or "rules/review_rules.yaml"))
    learned_path = skill_dir / str(rules_cfg.get("learned_file") or "rules/learned_rules.yaml")
    learned_rules = _load_rules(learned_path)
    rules_all = rules + learned_rules

    terminology_rel = str(manifest.get("terminology_file") or "terminology.md")
    sources_rel = str(manifest.get("sources_file") or "sources.md")
    terminology = _read_text(skill_dir / terminology_rel)
    sources = _read_text(skill_dir / sources_rel)

    learned_prompt_path = skill_dir / "learned" / "prompt_notes.md"
    learned_terminology_path = skill_dir / "learned" / "terminology_notes.md"
    learned_prompt = (
        learned_prompt_path.read_text(encoding="utf-8") if learned_prompt_path.exists() else ""
    )
    learned_terminology = (
        learned_terminology_path.read_text(encoding="utf-8")
        if learned_terminology_path.exists()
        else ""
    )
    brief_rel = manifest.get('generation_brief_file')
    if brief_rel is not None and not isinstance(brief_rel, str):
        raise SkillError('SKILL_MANIFEST_INVALID', 'generation_brief_file必须是文件路径')
    generation_brief = _read_text(skill_dir / brief_rel) if brief_rel else ''
    review_phrases = manifest.get('generation_review_phrases') or []
    if (not isinstance(review_phrases, list) or len(review_phrases) > 32
            or any(not isinstance(p, str) or not p.strip() or len(p) > 128 for p in review_phrases)):
        raise SkillError('SKILL_MANIFEST_INVALID', 'generation_review_phrases必须是最多32项的非空短语数组')
    if review_phrases and not generation_brief:
        raise SkillError('SKILL_MANIFEST_INVALID', '生成复核必须同时提供前置成稿要求')
    evidence_review = manifest.get('generation_evidence_review', False)
    if type(evidence_review) is not bool or (evidence_review and not generation_brief):
        raise SkillError('SKILL_MANIFEST_INVALID', '证据复核须为布尔值并同时提供前置成稿要求')
    brief_chapters = manifest.get('generation_brief_chapters')
    if brief_chapters is not None and (
        not isinstance(brief_chapters, list) or not brief_chapters or not generation_brief
        or any(not isinstance(key, str) or key not in chapters for key in brief_chapters)
        or len(set(brief_chapters)) != len(brief_chapters)
    ):
        raise SkillError('SKILL_MANIFEST_INVALID', '成稿要求适用章节须为已定义章节键的非空唯一列表')

    quality_file = manifest.get('quality_review_file')
    quality_review = _read_text(skill_dir / quality_file) if quality_file else ''
    quality_chapters = manifest.get('quality_review_chapters') or []
    if not isinstance(quality_chapters, list) or any(key not in chapters for key in quality_chapters):
        raise SkillError('SKILL_MANIFEST_INVALID', '专业成稿审读须指定有效章节键')
    if quality_chapters and not quality_review:
        raise SkillError('SKILL_MANIFEST_INVALID', '专业成稿审读缺少审读标准文件')
    if type(manifest.get('require_chapter_guidance', False)) is not bool:
        raise SkillError('SKILL_MANIFEST_INVALID', 'require_chapter_guidance须为布尔值')
    engineering_types = manifest.get('engineering_types')
    if engineering_types is not None and (not isinstance(engineering_types, list) or not engineering_types
            or any(not isinstance(t, str) or not t.strip() for t in engineering_types)):
        raise SkillError('SKILL_MANIFEST_INVALID', 'engineering_types须为非空工程类型数组')

    fallbacks = manifest.get('fallback_versions', {})
    if not isinstance(fallbacks, dict):
        raise SkillError('SKILL_MANIFEST_INVALID', 'fallback_versions须为工程类型到版本记录的映射')
    for kind, entry in fallbacks.items():
        if not isinstance(kind, str) or not kind or not isinstance(entry, dict):
            raise SkillError('SKILL_MANIFEST_INVALID', '备用专业包配置不完整')
        parse_version(entry.get('version', ''))
        if not re.fullmatch(r'[0-9a-f]{64}', str(entry.get('content_hash', ''))):
            raise SkillError('SKILL_MANIFEST_INVALID', '备用专业包必须提供准确内容哈希')

    skill = {
        "name": name,
        "version": version,
        "status": str(manifest.get("status") or "draft"),
        "scope": str(manifest.get("scope") or ""),
        "manifest": manifest,
        "system": system,
        "chapters": chapters,
        "chapter_list": chapter_list,
        "rules": rules_all,
        "builtin_rule_count": len(rules),
        "learned_rule_count": len(learned_rules),
        "terminology": terminology,
        "sources": sources,
        "learned_prompt": learned_prompt,
        "learned_terminology": learned_terminology,
        "generation_brief": generation_brief,
        "generation_review_phrases": review_phrases,
        "generation_evidence_review": evidence_review,
        "generation_brief_chapters": brief_chapters,
        "quality_review": quality_review,
        "quality_review_chapters": quality_chapters,
        "method_topics": method_topics,
        "root": skill_dir,
        "content_hash": "",
        "files": {},
    }
    skill["files"] = file_index(skill)
    skill["content_hash"] = hash_file_index(skill["files"])
    return skill


def file_index(skill: dict) -> dict[str, str]:
    """当前生效文件的相对路径 → sha256（排除 versions/ 存档与缓存）。"""
    root: Path = skill["root"]
    index: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel_parts = path.relative_to(root).parts
        if any(part in IGNORE_NAMES for part in rel_parts):
            continue
        index["/".join(rel_parts)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return index


def hash_file_index(index: dict[str, str]) -> str:
    payload = "\n".join(f"{name}:{digest}" for name, digest in sorted(index.items()))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def try_load_skill(
    name: str = DEFAULT_SKILL_NAME, *, root: Path | None = None, engineering_type: str | None = None
) -> tuple[dict | None, str | None]:
    try:
        skill = load_skill(name, root=root)
        supported = skill['manifest'].get('engineering_types')
        fallback = skill['manifest'].get('fallback_versions', {}).get(engineering_type)
        if root is None and engineering_type and supported and engineering_type not in supported and fallback:
            previous = load_skill(name, archived_version=fallback['version'])
            if previous['content_hash'] != fallback['content_hash']:
                raise SkillError('SKILL_FALLBACK_HASH_MISMATCH', '备用专业包内容与已声明哈希不一致')
            previous['fallback_from'] = {'version': skill['version'], 'content_hash': skill['content_hash'],
                                         'engineering_type': engineering_type}
            return previous, None
        return skill, None
    except SkillError as exc:
        return None, f"专业包 {name} 不可用（{exc.code}），已停止使用该专业包。"


# ---------------------------------------------------------------------------
# 章节匹配与提示词
# ---------------------------------------------------------------------------


def select_chapter_guidance(
    chapter_title: str, *, skill: dict | None = None, section_key: str | None = None
) -> dict | None:
    """Resolve package-declared title semantics; section_key is provenance, never intent."""
    skill = skill or load_skill()
    chapters = skill["chapters"]

    # A scoring/content/format number changes between tenders and carries no intent.
    title = str(chapter_title or "").strip()
    matches = [entry for entry in chapters.values() if title in entry.get("exact_titles", [])]
    if len(matches) > 1:
        raise SkillError("SKILL_MANIFEST_INVALID", "章节exact_titles绑定冲突")
    if matches:
        return matches[0]

    canonical = [entry for entry in chapters.values() if title == entry['title'].strip()]
    if len(canonical) == 1:
        return canonical[0]

    title = str(chapter_title or "")
    # A service chapter can mention design personnel without asking for the named
    # input roster. Resolve this compound
    # intent before additive keyword scores reward repeated personnel words.
    if "followup" in chapters and re.search(r"后续.*服务|服务.*后续", title):
        return chapters["followup"]
    best_key: str | None = None
    best_score = 0
    for key, entry in chapters.items():
        score = 0
        for word in entry.get("keywords") or []:
            if word and word in title:
                # 越长越具体，权重更高；单字关键词不计
                score += min(len(word), 6)
        if score > best_score:
            best_key, best_score = key, score
    if best_key is None or best_score < 4:
        return None
    return chapters[best_key]


def _rules_summary(rules: list[dict], limit: int = 12) -> str:
    lines = []
    for rule in rules[:limit]:
        title = str(rule.get("title") or rule.get("code"))
        lines.append(f"- {rule.get('code')}：{title}")
    if len(rules) > limit:
        lines.append(f"- ……另有 {len(rules) - limit} 条，详见 rules/review_rules.yaml")
    return "\n".join(lines)


def generation_for_chapter(skill: dict, chapter_title: str, *, section_key: str | None = None) -> dict:
    """Keep task-specific writing/review instructions out of unrelated chapters."""
    scope = skill.get('generation_brief_chapters')
    if scope is None:
        return skill
    guidance = select_chapter_guidance(chapter_title, skill=skill, section_key=section_key)
    if guidance and guidance['key'] in scope:
        return skill
    return {**skill, 'generation_brief': '', 'generation_review_phrases': [],
            'generation_evidence_review': False, 'quality_review': ''}


def build_prompt_fragment(
    skill: dict, chapter_title: str, *, section_key: str | None = None
) -> str:
    """返回注入章节生成 system prompt 的专业包片段（总规则 + 章节指引 + 审查规则摘要）。"""
    skill = generation_for_chapter(skill, chapter_title, section_key=section_key)
    guidance = select_chapter_guidance(chapter_title, skill=skill, section_key=section_key)
    parts = [
        f"【专业能力包 {skill['name']} v{skill['version']}（{skill['status']}）】",
        skill["system"].strip(),
    ]
    if guidance:
        parts.extend(
            [
                "",
                f"【本章专业指引：{guidance['title']}（{guidance['key']}）】",
                guidance["content"].strip(),
            ]
        )
        for topic in guidance.get('method_topics', []):
            parts.extend(['', f'【本章适用的专业方法卡：{topic}】',
                          '下列为方法选择和论证依据；依据本合同任务和资料条件选用，目录仍服从当前评分细目。',
                          str(skill['method_topics'][topic])])
    if skill.get("learned_prompt"):
        parts.extend(["", "【院内已审批的补充写作要求】", skill["learned_prompt"].strip()])
    if skill.get("learned_terminology"):
        parts.extend(["", "【院内已审批的术语补充】", skill["learned_terminology"].strip()])
    rules = skill.get("rules") or []
    if rules:
        parts.extend(["", "【确定性审查规则摘要（生成时会自动检查）】", _rules_summary(rules)])
    if skill.get('generation_brief'):
        parts.extend(['', '【成稿要求】', skill['generation_brief'].strip()])
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# 确定性审查（只提示，不改写正文）
# ---------------------------------------------------------------------------


def _block_text(block: dict) -> str:
    btype = block.get("type")
    if btype in ("heading", "paragraph"):
        return str(block.get("text") or "")
    if btype == "list":
        return "\n".join(str(x) for x in (block.get("items") or []))
    if btype == "table":
        parts = [str(block.get("caption") or "")]
        parts.extend(str(x) for x in (block.get("headers") or []))
        for row in block.get("rows") or []:
            parts.extend(str(x) for x in (row or []))
        return "\n".join(parts)
    return ""


def _has_refs(block_id: str, claims: list[dict]) -> bool:
    return any(
        str(c.get("block_id")) == str(block_id)
        and (c.get("source_ids") or c.get("fact_refs"))
        for c in claims
    )


def review_generated_content(
    skill: dict, blocks: list[dict], claims: list[dict]
) -> list[dict]:
    """执行 review_rules.yaml 中的确定性规则，返回 issue 列表（不修改正文）。"""
    issues: list[dict] = []
    text_by_block = {
        str(b.get("id")): _block_text(b)
        for b in blocks
        if isinstance(b, dict) and b.get("type") != "heading"
    }
    whole_text = "\n".join(text_by_block.values())

    for rule in skill.get("rules") or []:
        rtype = str(rule.get("type") or "")
        code = str(rule.get("code") or "SKILL_RULE")
        severity = str(rule.get("severity") or "minor")
        message = str(rule.get("message") or rule.get("title") or code)

        if rtype == "numeric_term_without_evidence":
            terms = [str(x) for x in (rule.get("terms") or []) if str(x)]
            for block_id, text in text_by_block.items():
                original = next((b for b in blocks if b.get('id') == block_id), {})
                if original.get('type') == 'table':
                    columns = [i for i, h in enumerate(original.get('headers') or [])
                               if not re.fullmatch(r'序号|编号|项次|No\.?|起始日|结束日', str(h).strip(), re.I)]
                    text = '\n'.join(str(row[i]) for row in original.get('rows') or [] for i in columns if i < len(row))
                if _has_refs(block_id, claims):
                    continue
                hits = [term for term in terms if term in text]
                from app.services.numeric_tokens import internal_label_number_spans
                label_spans = internal_label_number_spans(text)
                has_number = any(not any(start <= m.start() and m.end() <= end for start, end in label_spans)
                                 for m in re.finditer(r"[0-9]+", text))
                if hits and has_number:
                    issues.append(
                        {
                            "code": code,
                            "severity": severity,
                            "block_id": block_id,
                            "message": message.format(terms="、".join(hits)),
                            "detail": {"terms": hits, "rule_source": "skill"},
                        }
                    )
        elif rtype == "standard_ref_without_version":
            pattern = str(rule.get("pattern") or r"")
            separator = str(rule.get("version_separator") or "")
            if not pattern:
                continue
            refs = []
            for match in re.finditer(pattern, whole_text):
                tail = whole_text[match.end() : match.end() + 12]
                if separator and re.match(separator, tail):
                    continue
                refs.append(match.group(0))
            if refs:
                unique = sorted(set(refs))
                issues.append(
                    {
                        "code": code,
                        "severity": severity,
                        "message": message.format(refs="、".join(unique[:5])),
                        "detail": {"refs": unique, "rule_source": "skill"},
                    }
                )
        elif rtype == "condition_missing":
            triggers = [str(x) for x in (rule.get("trigger_terms") or []) if str(x)]
            conditions = [str(x) for x in (rule.get("condition_terms") or []) if str(x)]
            hits = [term for term in triggers if term in whole_text]
            if hits and not any(term in whole_text for term in conditions):
                issues.append(
                    {
                        "code": code,
                        "severity": severity,
                        "message": message,
                        "detail": {"trigger_terms": hits, "rule_source": "skill"},
                    }
                )
        elif rtype == "permanent_temporary_mixed":
            permanent = [str(x) for x in (rule.get("permanent_terms") or []) if str(x)]
            temporary = [str(x) for x in (rule.get("temporary_terms") or []) if str(x)]
            separators = [str(x) for x in (rule.get("separator_terms") or []) if str(x)]
            for block_id, text in text_by_block.items():
                p_hits = [x for x in permanent if x in text]
                t_hits = [x for x in temporary if x in text]
                if not p_hits or not t_hits:
                    continue
                if any(word in text for word in separators):
                    continue
                issues.append(
                    {
                        "code": code,
                        "severity": severity,
                        "block_id": block_id,
                        "message": message,
                        "detail": {
                            "permanent_terms": p_hits,
                            "temporary_terms": t_hits,
                            "rule_source": "skill",
                        },
                    }
                )
        elif rtype == "unit_mixed":
            for group in rule.get("unit_groups") or []:
                units = [str(x) for x in group if str(x)]
                pattern = r'\d+(?:\.\d+)?\s*(' + '|'.join(re.escape(u) for u in sorted(units, key=len, reverse=True)) + r')(?![A-Za-z³/])'
                for block_id, text in text_by_block.items():
                    if re.search(r'换算|折合|等于|=', text):
                        continue
                    metrics = {}
                    for match in re.finditer(pattern, text):
                        prefix = re.split(r'[。；，,;\n]', text[:match.start()])[-1]
                        if set(units) == {'m³/s', 'L/s'}:
                            metric = '流量'
                        else:
                            labels = re.findall(r'比降|坡降|坡度|增速|增长|降水|雨量|水位|高程|长度|高度|宽度|厚度|埋深|精度|误差', prefix)
                            metric = labels[-1] if labels else '未指明指标'
                            metric = {'坡降': '比降', '坡度': '比降', '增速': '增长', '雨量': '降水', '误差': '精度'}.get(metric, metric)
                        metrics.setdefault(metric, set()).add(match.group(1))
                    for metric, present in metrics.items():
                        if len(present) > 1:
                            issues.append({'code': code, 'severity': severity, 'block_id': block_id,
                                'message': f'{metric}的单位口径需核对：' + '、'.join(sorted(present)),
                                'detail': {'units': sorted(present), 'metric': metric, 'rule_source': 'skill'}})
    return issues


# ---------------------------------------------------------------------------
# 版本记录（数据库）与文件快照
# ---------------------------------------------------------------------------


def serialize_version(row: SkillVersion) -> dict:
    return {
        "id": str(row.id),
        "skill_name": row.skill_name,
        "version": row.version,
        "status": row.status,
        "content_hash": row.content_hash,
        "files": row.files_json or {},
        "change_summary": row.change_summary,
        "source_candidate_id": str(row.source_candidate_id) if row.source_candidate_id else None,
        "created_by": str(row.created_by) if row.created_by else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def active_version(name: str = DEFAULT_SKILL_NAME) -> str:
    """当前生效版本号（以 manifest 文件为准；缺失时抛 SkillError）。"""
    return load_skill(name)["version"]


def active_version_row(db: Session, name: str = DEFAULT_SKILL_NAME) -> SkillVersion | None:
    return (
        db.query(SkillVersion)
        .filter(SkillVersion.skill_name == name, SkillVersion.status == "active")
        .order_by(SkillVersion.created_at.desc())
        .first()
    )


def ensure_initial_version(
    db: Session, skill: dict, user: User | None = None
) -> SkillVersion:
    """确保数据库有与当前文件一致的 active 版本记录（可重复调用）。"""
    existing = active_version_row(db, skill["name"])
    if existing is not None and existing.version == skill["version"]:
        return existing
    if existing is not None:
        existing.status = "retired"
    row = SkillVersion(
        skill_name=skill["name"],
        version=skill["version"],
        status="active",
        content_hash=skill["content_hash"],
        files_json=skill["files"],
        change_summary="初始版本（随专业包文件内置）",
        created_by=user.id if user else None,
    )
    db.add(row)
    db.flush()
    return row


def versions_for(db: Session, name: str) -> list[SkillVersion]:
    return (
        db.query(SkillVersion)
        .filter(SkillVersion.skill_name == name)
        .order_by(SkillVersion.created_at.desc())
        .all()
    )


def snapshot_current(skill: dict, version: str | None = None) -> Path:
    """把当前生效文件复制到 versions/<version>/（不可变存档）。"""
    root: Path = skill["root"]
    target_version = version or skill["version"]
    target = root / "versions" / target_version
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)

    def _ignore(directory, names):
        return [name for name in names if name in IGNORE_NAMES]

    shutil.copytree(root, target, ignore=_ignore)
    return target


def _clear_learned_files(root: Path) -> None:
    for rel in ("rules/learned_rules.yaml",):
        path = root / rel
        if path.exists():
            path.unlink()
    learned_dir = root / "learned"
    if learned_dir.exists():
        shutil.rmtree(learned_dir)


def restore_snapshot(skill: dict, version: str) -> None:
    """把 versions/<version>/ 恢复为当前生效文件（回滚）。"""
    root: Path = skill["root"]
    source = root / "versions" / version
    if not source.exists():
        raise SkillError("SKILL_VERSION_NOT_FOUND", f"版本 {version} 的存档不存在")
    # Added cards/briefs belong to the version too. Merely copying an older
    # manifest leaves those files in the package hash and breaks exact rollback.
    snapshot_current(skill)
    source_files = {p.relative_to(source) for p in source.rglob('*') if p.is_file()
                    and not any(part in IGNORE_NAMES for part in p.relative_to(source).parts)}
    for path in root.rglob('*'):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if any(part in IGNORE_NAMES for part in rel.parts):
            continue
        if rel not in source_files:
            path.unlink()
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(source)
        if any(part in IGNORE_NAMES for part in rel.parts):
            continue
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def set_manifest_version(skill: dict, version: str) -> None:
    """只改 manifest 的 version/updated_at，尽量保留原有字段顺序与注释。"""
    from datetime import date

    manifest_path = skill["root"] / "manifest.yaml"
    text = manifest_path.read_text(encoding="utf-8")
    new_text, replaced = re.subn(
        r"(?m)^version:\s*\S+\s*$", f"version: {version}", text, count=1
    )
    if not replaced:
        data = _read_yaml(manifest_path)
        data["version"] = version
        data["updated_at"] = date.today().isoformat()
        new_text = yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100)
    else:
        today = date.today().isoformat()
        new_text, updated = re.subn(
            r"(?m)^updated_at:\s*\S+\s*$", f"updated_at: {today}", new_text, count=1
        )
        if not updated:
            new_text = new_text.rstrip() + f"\nupdated_at: {today}\n"
    manifest_path.write_text(new_text, encoding="utf-8")


def serialize_skill(skill: dict, db: Session | None = None) -> dict:
    payload = {
        "name": skill["name"],
        "version": skill["version"],
        "status": skill["status"],
        "scope": skill["scope"],
        "created_at": skill["manifest"].get("created_at"),
        "updated_at": skill["manifest"].get("updated_at"),
        "description": skill["manifest"].get("description"),
        "chapters": [
            {"key": c["key"], "title": c["title"], "file": c["file"]}
            for c in skill["chapter_list"]
        ],
        "chapter_count": len(skill["chapter_list"]),
        "rule_count": len(skill["rules"]),
        "builtin_rule_count": skill["builtin_rule_count"],
        "learned_rule_count": skill["learned_rule_count"],
        "has_learned_prompt": bool(skill["learned_prompt"]),
        "has_learned_terminology": bool(skill["learned_terminology"]),
        "sources": skill["manifest"].get("sources") or [],
        "content_hash": skill["content_hash"],
    }
    if db is not None:
        row = active_version_row(db, skill["name"])
        payload["active_version"] = row.version if row else skill["version"]
    return payload


def skill_count_hint(db: Session, name: str = DEFAULT_SKILL_NAME) -> int:
    """供详情页显示候选/版本数量（避免前端多次请求）。"""
    from app.models import SkillCandidate

    return (
        db.query(func.count(SkillCandidate.id))
        .filter(SkillCandidate.skill_name == name)
        .scalar()
        or 0
    )

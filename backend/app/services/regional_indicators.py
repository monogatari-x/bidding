"""D33/B1：生成前的区域背景指标选用卡（确定性、可追溯、不静默择一）。

背景：同一指标在不同材料中常出现多个值（旧年县域面积、新旧水能理论量、同年度不同
统计版本的粮食产量等）。事后人工换数不可持续，本模块在证据装配后、提示词构建前：

1. 用通用正则识别区域背景指标（县域面积、人口、GDP、财政、收入、粮食、水能、降水、
   气温），不包含任何项目特定数值；
2. 只在概况章的公开检索/授权参考资料上分组“同指标同单位同对象多值”；水能类指标
   额外识别就近对象名（河流等），不同对象不并组、不互相择值；
3. 按确定性规则选定：统计公报/政府工作报告优先，其次较新完整政府来源；同年同优先级
   冲突则“待定”；同一来源的多个不同值不按值排序硬选——各带不同年份则“按年度并存”，
   同年或未标年则“待定”，绝不静默择一；
4. 产出 prompt 段（供模型写作前使用）和 diagnostics JSON（完整决策记录）；
5. 生成后提供只检测不改写的 safety net（同指标同单位同对象多值且未按年度区分 → major issue；
   未标年的出现处只允许使用当前值，其余值每次出现都须标明年份）。

已批准的工程总分冲突走 chapter_generation 既有 adoption 路径，本模块不触碰。
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

PROMPT_TITLE = "【区域背景指标选用卡（生成前确定性选定，内部输入，不写入正文）】"
PATTERNS_VERSION = 2

_NUMBER = r"\d[\d,]*(?:\.\d+)?"

_UNIT_MAP: dict[str, dict[str, str]] = {
    "area": {
        "平方千米": "平方公里",
        "平方公里": "平方公里",
        "km²": "平方公里",
        "km2": "平方公里",
        "㎞²": "平方公里",
    },
    "population": {"万人": "万人", "人": "人"},
    "money": {"亿元": "亿元", "万元": "万元"},
    "yuan": {"元": "元"},
    "ton": {"万吨": "万吨", "吨": "吨"},
    "power": {"万千瓦": "万千瓦", "兆瓦": "兆瓦", "千瓦": "千瓦"},
    "mm": {"毫米": "毫米", "mm": "毫米"},
    "temp": {"℃": "℃", "摄氏度": "℃", "°C": "℃"},
}


def _unit_pattern(group: str) -> str:
    return "|".join(
        sorted((re.escape(key) for key in _UNIT_MAP[group]), key=len, reverse=True)
    )


_PATTERNS: list[dict] = [
    {
        "label": "县域面积",
        "group": "area",
        "names": ("幅员面积", "县域面积", "全县总面积", "土地总面积", "总面积", "面积"),
        "blocked": ("流域", "耕地", "林地", "草地", "水域", "用地", "占地", "治理",
                    "保护", "工程", "种植", "绿化", "建筑", "防洪", "设计", "施工",
                    "项目", "规划", "河道", "河段", "治理段"),
    },
    {
        # R2：户籍人口与常住人口是不同统计定义，不能并成“总人口”互相替代/互判冲突。
        "label": "户籍人口",
        "group": "population",
        "names": ("年末户籍人口", "全县户籍人口", "户籍总人口", "户籍人口"),
        "blocked": ("保护", "受益", "贫困", "脱贫", "农村", "城镇", "少数民族",
                    "劳动", "从业", "外出", "老龄", "搬迁", "安置"),
    },
    {
        "label": "常住人口",
        "group": "population",
        "names": ("年末常住人口", "全县常住人口", "常住总人口", "常住人口"),
        "blocked": ("保护", "受益", "贫困", "脱贫", "农村", "城镇", "少数民族",
                    "劳动", "从业", "外出", "老龄", "搬迁", "安置"),
    },
    {
        "label": "总人口",
        "group": "population",
        "names": ("年末总人口", "全县人口", "县域人口", "总人口"),
        # “户籍总人口/常住总人口”已归入各自定义组，不在此重复计为总人口。
        "blocked": ("保护", "受益", "贫困", "脱贫", "农村", "城镇", "少数民族",
                    "劳动", "从业", "外出", "老龄", "搬迁", "安置", "户籍", "常住"),
    },
    {
        "label": "地区生产总值",
        "group": "money",
        "names": ("地区生产总值", "国内生产总值", "生产总值", "GDP"),
        "blocked": (),
    },
    {
        # R2：一般公共预算收入与财政总收入/地方财政收入是不同统计口径，
        # 不能因名称相近并入同一组互相择值。
        "label": "一般公共预算收入",
        "group": "money",
        "names": ("地方一般公共预算收入", "一般公共预算收入"),
        "blocked": (),
    },
    {
        "label": "财政总收入",
        "group": "money",
        "names": ("财政总收入", "地方财政收入", "财政收入"),
        "blocked": (),
    },
    {
        "label": "城镇居民人均可支配收入",
        "group": "yuan",
        "names": ("城镇常住居民人均可支配收入", "城镇居民人均可支配收入",
                  "城镇居民人均收入", "城镇常住居民人均收入"),
        "blocked": (),
    },
    {
        "label": "农村居民人均可支配收入",
        "group": "yuan",
        "names": ("农村常住居民人均可支配收入", "农村居民人均可支配收入",
                  "农村居民人均收入", "农村常住居民人均收入"),
        "blocked": (),
    },
    {
        "label": "粮食产量",
        "group": "ton",
        "names": ("粮食总产量", "粮食产量"),
        "blocked": (),
        # D34/A3：统计公报常写“粮食及肉类总产量分别达到X、Y万吨”，
        # 指标名被并列主体隔开，基础模式匹配不到（rev33 的 14.17 因此漏卡）。
        # 这里按并列结构补一条通用模式：只取并列项中的第一项（粮食），不猜测后续值归属。
        "extra_templates": (
            r"(?P<name>粮食)(?:及|和|与)[^，。；;\n]{{0,10}}?(?:总产量|产量)(?:分别)?"
            r"(?:达到|为|是|约)?\s*(?P<num>{num})\s*(?P<unit>{unit})",
        ),
    },
    {
        "label": "水能理论蕴藏量",
        "group": "power",
        "names": ("水能资源理论蕴藏量", "水能理论蕴藏量", "水能蕴藏量", "理论蕴藏量",
                  "水电资源理论蕴藏量", "水电理论蕴藏量", "水力资源理论蕴藏量",
                  "水力理论蕴藏量"),
        "blocked": (),
        "context": ("水能", "水电", "水力"),
        "object_dimension": True,
    },
    {
        "label": "水能可开发量",
        "group": "power",
        "names": ("水能资源可开发量", "水能可开发量", "技术可开发量", "可开发量",
                  "水电可开发量", "水力可开发量"),
        "blocked": (),
        "context": ("水能", "水电", "水力"),
        "object_dimension": True,
        # R2：远近义句“可供开发水电资源约70万千瓦”不含“可开发量”字样，基础模式抽不到，
        # 导致同一县域水能的介绍性数值与精确统计值一侧漏卡、混值检不出来。
        # 这里按通用句式补模板，不绑定任何项目数值：可供/可开发 + 能源类型 + 资源/装机 +
        # 约/为/达 + 数值 + 功率单位。同一指标仍归入“水能可开发量”。
        "extra_templates": (
            r"(?:可供|可)开发(?:的)?(?:(?:水电|水能|水力)(?:资源)?|资源)"
            r"(?:装机容量|装机|容量|规模)?(?:约|为|达|达到|共有|有)?\s*"
            r"(?P<num>{num})\s*(?P<unit>{unit})",
        ),
    },
    {
        "label": "年降水量",
        "group": "mm",
        "names": ("多年平均降水量", "年平均降水量", "年降水量", "降水量"),
        "blocked": (),
    },
    {
        "label": "年平均气温",
        "group": "temp",
        "names": ("年平均气温", "年均气温", "平均气温"),
        "blocked": (),
    },
]

for _pattern in _PATTERNS:
    _names = "|".join(
        sorted((re.escape(name) for name in _pattern["names"]), key=len, reverse=True)
    )
    _unit = _unit_pattern(_pattern["group"])
    _pattern["regexes"] = [
        re.compile(
            rf"(?P<name>{_names})\s*(?:为|是|约|达|达到|共有|有)?\s*"
            rf"(?P<num>{_NUMBER})\s*(?P<unit>{_unit})",
            re.IGNORECASE,
        )
    ]
    # D39/P4：记录每条正则的写法来源，供跨口径并列检查区分“指标名写法”与
    # “可供开发…资源”介绍句式（后者不含“可开发量”字样）。
    _pattern["regex_variants"] = ["label"]
    for _template in _pattern.get("extra_templates", ()):
        _pattern["regexes"].append(
            re.compile(_template.format(num=_NUMBER, unit=_unit), re.IGNORECASE)
        )
        _pattern["regex_variants"].append("intro_phrase")

_YEAR_RE = re.compile(r"((?:19|20)\d{2})\s*年(?:\s*(?:末|底|初|全年|上半年))?")
_YEAR_SENTENCE_BOUNDARIES = "。！？\n"
_YEAR_CLAUSE_SEPARATORS = "，,；;：:"
# D39/P3：年份必须与数值同子句/紧密邻接且语义关联。紧邻子句只有在“整句就是时间状语”
# 或“资料年代说明句”（含资料/数据/统计/公报/年鉴/普查且不超过 24 字）时才把年份
# 归给后面的数值；跨句一律不取。数值后紧跟（可带括号）的年份才视为紧邻。
_YEAR_ADJUNCT_CLAUSE_RE = re.compile(
    r"\s*(?:至|截至|到|在)?\s*((?:19|20)\d{2})\s*年(?:\s*(?:末|底|初|以来|全年|上半年))?\s*"
)
_YEAR_DATA_ERA_KEYWORDS = ("资料", "数据", "统计", "公报", "年鉴", "普查")
_YEAR_TRAILING_RE = re.compile(
    r"^[\s）)】\]〕]*[（(【\[]?\s*((?:19|20)\d{2})\s*年"
)


def _same_sentence_tail(text: str, start: int, window: int) -> str:
    """返回 start 之前、同一句内的窗口文本（不跨 。！？ 与换行）。"""
    segment = text[max(0, start - window):start]
    boundary = max((segment.rfind(char) for char in _YEAR_SENTENCE_BOUNDARIES), default=-1)
    return segment[boundary + 1:]


def _nearby_year(text: str, start: int, end: int, fallback: str | None) -> str | None:
    """只把与数值同子句或紧邻时间状语/资料年代说明句的年份归给该数值。

    D39/P3：旧实现向前 60 字、向后 30 字直接搜年份，会跨句抓取邻近无关年份
    （如“可供开发水电资源约70万千瓦。……2016年列入国家重点生态功能区”被标成 2016）。
    找不到有语义关联的文本年份时用来源 stat_year；仍无则为 None（未标注），
    不得用发布日冒充统计期。
    """
    before = _same_sentence_tail(text, start, 60)
    clause_cut = max((before.rfind(char) for char in _YEAR_CLAUSE_SEPARATORS), default=-1)
    clause = before[clause_cut + 1:]
    matches = list(_YEAR_RE.finditer(clause))
    if matches:
        return matches[-1].group(1)
    if clause_cut >= 0:
        previous = before[:clause_cut]
        previous_cut = max(
            (previous.rfind(char) for char in _YEAR_CLAUSE_SEPARATORS), default=-1
        )
        previous_clause = previous[previous_cut + 1:]
        match = _YEAR_ADJUNCT_CLAUSE_RE.fullmatch(previous_clause)
        if match:
            return match.group(1)
        if (
            len(previous_clause.strip()) <= 24
            and any(word in previous_clause for word in _YEAR_DATA_ERA_KEYWORDS)
        ):
            years = list(_YEAR_RE.finditer(previous_clause))
            if len(years) == 1:
                return years[0].group(1)
    tail = text[end:end + 12]
    match = _YEAR_TRAILING_RE.match(tail)
    if match:
        return match.group(1)
    # Annual statistical paragraphs can introduce the year before a long policy sentence.
    # Unlike a nearby milestone or a trailing developed-capacity date, this is an explicit
    # paragraph-wide time frame followed by a full-year indicator. Do not cross newlines
    # or another year when applying it.
    paragraph=text[text.rfind('\n',0,start)+1:start]
    annual=re.match(r'^\s*((?:19|20)\d{2})年(?:以来|度)?[，,]',paragraph)
    if annual and '全年' in paragraph and set(_YEAR_RE.findall(paragraph))=={annual.group(1)}:
        return annual.group(1)
    return fallback


# D34/A1：对象维度。只对显式声明 object_dimension 的指标（水能类）提取就近对象名，
# 避免把普通县域指标误拆到某个河流名下。窗口内取最近一个以河/江/湖/流域/水系结尾的
# 中文专名；遇到“河流/河道”等普通词、或跨句则视为无对象。
_OBJECT_RE = re.compile(r"[一-鿿]{1,8}(?:流域|水系|河|江|湖)")
_OBJECT_STOP = frozenset(
    ("河流", "河道", "河段", "河水", "河口", "河床", "干流", "支流", "水系", "流域", "湖泊")
)
_OBJECT_WINDOW = 30
_SENTENCE_BOUNDARIES = "。；！？\n"
# 正则会把“其中普雄河”整体吃进来，去掉泛称前缀，只留专名。
_OBJECT_PREFIXES = ("其中", "境内", "全县", "县域", "该河", "本河", "此河", "上述")


def _clean_object_name(name: str) -> str:
    changed = True
    while changed:
        changed = False
        for prefix in _OBJECT_PREFIXES:
            if name.startswith(prefix) and len(name) > len(prefix) + 1:
                name = name[len(prefix):]
                changed = True
    return name


def _nearest_object(text: str, start: int) -> str | None:
    window = text[max(0, start - _OBJECT_WINDOW):start]
    boundary = max((window.rfind(char) for char in _SENTENCE_BOUNDARIES), default=-1)
    if boundary >= 0:
        window = window[boundary + 1:]
    for match in reversed(list(_OBJECT_RE.finditer(window))):
        name = _clean_object_name(match.group(0))
        if name in _OBJECT_STOP:
            continue
        # “主要河流”会被拆成“主要河”，其后紧跟“流”，不是专名。
        if window[match.end():match.end() + 1] == "流":
            continue
        return name
    return None


def _canonical_unit(group: str, raw: str) -> str:
    return _UNIT_MAP[group].get(raw.strip(), raw.strip())


def _value_key(value_text: str) -> str:
    cleaned = value_text.replace(",", "")
    try:
        return format(Decimal(cleaned).normalize(), "f")
    except InvalidOperation:
        return cleaned


def _source_priority(item: dict | None) -> int:
    if not item:
        return 1
    text = f"{item.get('title') or ''} {item.get('org') or ''} {item.get('url') or ''}"
    if "统计公报" in text or "国民经济和社会发展统计" in text or "政府工作报告" in text:
        return 3
    if "人民政府" in text or "统计局" in text or ".gov.cn" in text:
        return 2
    return 1


def _source_meta(blocks, doc_titles, public_sources, block_to_public):
    """块 -> (source_id, source_label, priority, stat_year)。只保留区域背景类文档。"""
    public_by_alias = {f"public:{item.get('id')}": item for item in (public_sources or [])}
    meta = {}
    for block in blocks:
        block_id = str(getattr(block, "id", "") or "")
        title = str(doc_titles.get(block_id, "") or "")
        if title.startswith("公开检索："):
            alias = block_to_public.get(block_id)
            item = public_by_alias.get(alias)
            if item:
                meta[block_id] = {
                    "source_id": alias or block_id,
                    "source_label": (item.get("org") or item.get("domain") or "") + "·" + (item.get("title") or ""),
                    "priority": _source_priority(item),
                    "stat_year": str(item.get("stat_year") or "") or None,
                }
            else:
                priority = (
                    3
                    if ("统计公报" in title or "政府工作报告" in title)
                    else (2 if ("人民政府" in title or "统计局" in title or ".gov.cn" in title) else 1)
                )
                meta[block_id] = {
                    "source_id": block_id,
                    "source_label": title,
                    "priority": priority,
                    "stat_year": None,
                }
        elif title.startswith("授权参考："):
            meta[block_id] = {
                "source_id": block_id,
                "source_label": title,
                "priority": 1,
                "stat_year": None,
            }
    return meta


def _extract(text: str, *, fallback_year: str | None = None):
    """按通用模式抽取指标候选；返回 [{label, unit, object, value_text, value_key, year, context}]。"""
    found = []
    for pattern in _PATTERNS:
        variants = pattern.get("regex_variants") or ["label"] * len(pattern["regexes"])
        for regex, variant in zip(pattern["regexes"], variants):
            for match in regex.finditer(text):
                prefix = text[max(0, match.start() - 12):match.start()]
                if any(word in prefix for word in pattern.get("blocked", ())):
                    continue
                if pattern.get("context"):
                    window = text[max(0, match.start() - 40):match.end() + 20]
                    if not any(word in window for word in pattern["context"]):
                        continue
                value_text = match.group("num")
                unit = _canonical_unit(pattern["group"], match.group("unit"))
                year = _nearby_year(text, match.start(), match.end(), fallback_year)
                context = re.sub(r"\s+", " ", text[max(0, match.start() - 40):match.end() + 40]).strip()
                found.append(
                    {
                        "label": pattern["label"],
                        "unit": unit,
                        "object": (
                            _nearest_object(text, match.start())
                            if pattern.get("object_dimension")
                            else None
                        ),
                        "value_text": value_text.replace(",", ""),
                        "value_key": _value_key(value_text),
                        "year": year,
                        "context": context,
                        "variant": variant,
                        "start": match.start(),
                        "end": match.end(),
                    }
                )
    return found


# R2：识别不完整诊断。句子命中区域指标关键词、但数值没有被任何指标模式捕获时，
# 只在 diagnostics 里登记，供内部判断“不是无冲突，而是没识别出来”；
# 不写入正文、不进入 prompt，也不改变指标卡选定结果。
_UNRECOGNIZED_KEYWORD_GROUPS: tuple[tuple[tuple[str, ...], frozenset[str]], ...] = (
    (("水电", "水能", "水力"), frozenset({"power"})),
    (("人口",), frozenset({"population"})),
    (("财政", "收入"), frozenset({"money", "yuan"})),
    (("粮食",), frozenset({"ton"})),
    (("面积",), frozenset({"area"})),
    (("降水", "降雨"), frozenset({"mm"})),
    (("气温",), frozenset({"temp"})),
)
_UNIT_GROUP_LOOKUP = {
    unit: group for group, units in _UNIT_MAP.items() for unit in units
}
_ALL_UNIT_PATTERN = "|".join(
    sorted((re.escape(unit) for unit in _UNIT_GROUP_LOOKUP), key=len, reverse=True)
)
_VALUE_TOKEN_RE = re.compile(rf"(?P<num>{_NUMBER})\s*(?P<unit>{_ALL_UNIT_PATTERN})")


def _unrecognized_candidates(text: str, extracted: list[dict]) -> list[dict]:
    """返回关键词句里未被指标模式捕获的数值（仅诊断用途）。"""
    recognized = {(item["value_key"], item["unit"]) for item in extracted}
    out: list[dict] = []
    seen: set[tuple[str, str, tuple[str, ...], str]] = set()
    for sentence in re.split(r"[。；！？\n]", text):
        if not sentence.strip():
            continue
        relevant: set[str] = set()
        keywords: list[str] = []
        for words, groups in _UNRECOGNIZED_KEYWORD_GROUPS:
            for word in words:
                if word in sentence:
                    keywords.append(word)
                    relevant |= groups
        if not relevant:
            continue
        for match in _VALUE_TOKEN_RE.finditer(sentence):
            raw_unit = match.group("unit")
            group = _UNIT_GROUP_LOOKUP[raw_unit]
            if group not in relevant:
                continue
            unit = _canonical_unit(group, raw_unit)
            value_text = match.group("num").replace(",", "")
            if (_value_key(value_text), unit) in recognized:
                continue
            key = (value_text, unit, tuple(sorted(set(keywords))), sentence.strip())
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "value": value_text,
                    "unit": unit,
                    "keywords": sorted(set(keywords)),
                    "context": re.sub(r"\s+", " ", sentence).strip()[:120],
                }
            )
    return out


def _candidate_sort_key(candidate: dict):
    return (
        int(candidate.get("priority") or 0),
        int(candidate.get("year") or 0),
        str(candidate.get("source_id") or ""),
        str(candidate.get("value_key") or ""),
    )


def _select_group(candidates: list[dict]) -> tuple[str, dict | None, str]:
    by_value: dict[str, list[dict]] = {}
    for candidate in candidates:
        by_value.setdefault(candidate["value_key"], []).append(candidate)
    if len(by_value) == 1:
        representative = max(next(iter(by_value.values())), key=_candidate_sort_key)
        return "selected", representative, "only_value"
    # D34/A2：同源多值不再按（优先级,年份,来源,值）排序硬选——那等于任意择一。
    # 同一来源记录多个不同值：各值带不同年份 → 按年度并存；同年或未标年 → 待定。
    if len({candidate["source_id"] for candidate in candidates}) == 1:
        years_by_value: dict[str, set[str]] = {}
        for value_key, group in by_value.items():
            years_by_value[value_key] = {
                str(candidate["year"]) for candidate in group if candidate.get("year")
            }
        distinct_years = {
            next(iter(years)) for years in years_by_value.values() if len(years) == 1
        }
        if (
            all(len(years) == 1 for years in years_by_value.values())
            and len(distinct_years) == len(by_value)
        ):
            return "by_year", None, "same_source_distinct_years"
        return "pending", None, "same_source_same_or_missing_year"
    representatives = [
        max(group, key=_candidate_sort_key) for group in by_value.values()
    ]
    representatives.sort(key=_candidate_sort_key, reverse=True)
    top, second = representatives[0], representatives[1]
    if top["priority"] == second["priority"] and (top.get("year") or None) == (second.get("year") or None):
        return "pending", None, "same_priority_same_year"
    reason = "statistical_report_preferred" if top["priority"] >= 3 else "newer_or_higher_priority_source"
    return "selected", top, reason


def _by_year_rows(candidates: list[dict]) -> list[dict]:
    """同一来源、各值带不同年份时的并列记录（按年份升序）。"""
    rows: dict[str, dict] = {}
    for candidate in candidates:
        rows.setdefault(
            candidate["value_key"],
            {
                "value": candidate["value_text"],
                "year": candidate.get("year"),
                "source_id": candidate["source_id"],
                "source_label": candidate["source_label"],
            },
        )
    return sorted(rows.values(), key=lambda row: str(row.get("year") or ""))


def _reconcile_resource_pairs(groups: list[dict]) -> None:
    """Do not independently select an impossible pair from different resource records."""
    theoretical = {g.get('object'): g for g in groups
                   if g['indicator']=='水能理论蕴藏量' and g['status']=='selected'}
    for developed in groups:
        if developed['indicator']!='水能可开发量' or developed['status']!='selected':continue
        theory=theoretical.get(developed.get('object'))
        if not theory:continue
        a,b=theory['selected'],developed['selected']
        total=_power_kw({'value_key':_value_key(a['value']),'unit':theory['unit']})
        usable=_power_kw({'value_key':_value_key(b['value']),'unit':developed['unit']})
        if total is None or usable is None or usable<=total:continue
        rank_a=(int(a.get('priority')or 0),int(a.get('year')or 0))
        rank_b=(int(b.get('priority')or 0),int(b.get('year')or 0))
        rejected=[theory] if rank_b>rank_a else [developed] if rank_a>rank_b else [theory,developed]
        for group in rejected:
            group['previous_selected']=group['selected']
            group['status']='pending';group['selected']=None
            group['reason']='incompatible_resource_pair'


def build_indicator_card(
    blocks,
    doc_titles: dict[str, str],
    public_sources: list[dict] | None,
    block_to_public: dict[str, str] | None,
) -> dict:
    """构建指标选用卡；返回 groups / prompt_section / diagnostics。"""
    meta = _source_meta(blocks, doc_titles, public_sources or [], block_to_public or {})
    candidates_by_group: dict[tuple[str, str, str | None], list[dict]] = {}
    extracted_by_block: dict[str, list[dict]] = {}
    block_texts: dict[str, str] = {}
    for block in blocks:
        block_id = str(getattr(block, "id", "") or "")
        info = meta.get(block_id)
        if not info:
            continue
        text = str(getattr(block, "text", "") or "")
        block_texts[block_id] = text
        items = _extract(text, fallback_year=info["stat_year"])
        extracted_by_block[block_id] = items
        seen = set()
        for item in items:
            key = (item["label"], item["unit"], item.get("object"))
            # R2：去重键必须带指标定义。不同定义（如一般公共预算收入与户籍人口）
            # 可能出现相同数值，不能因数值相同就把后一个定义整条丢掉。
            dedupe = (item["label"], item["value_key"], item.get("year"), item.get("object"))
            if dedupe in seen:
                continue
            seen.add(dedupe)
            candidate = {
                **item,
                "source_id": info["source_id"],
                "source_label": info["source_label"],
                "priority": info["priority"],
                "block_id": block_id,
            }
            candidates_by_group.setdefault(key, []).append(candidate)

    groups = []
    for (label, unit, object_name), candidates in sorted(
        candidates_by_group.items(), key=lambda pair: (pair[0][0], pair[0][1], pair[0][2] or "")
    ):
        status, selected, reason = _select_group(candidates)
        groups.append(
            {
                "indicator": label,
                "unit": unit,
                "object": object_name,
                "status": status,
                "reason": reason,
                "selected": (
                    {
                        "value": selected["value_text"],
                        "year": selected.get("year"),
                        "source_id": selected["source_id"],
                        "source_label": selected["source_label"],
                        "priority": selected["priority"],
                    }
                    if selected
                    else None
                ),
                "by_year": _by_year_rows(candidates) if status == "by_year" else None,
                "candidates": [
                    {
                        "value": candidate["value_text"],
                        "year": candidate.get("year"),
                        "object": candidate.get("object"),
                        "source_id": candidate["source_id"],
                        "source_label": candidate["source_label"],
                        "priority": candidate["priority"],
                        "block_id": candidate["block_id"],
                        "context": candidate["context"],
                    }
                    for candidate in candidates
                ],
            }
        )

    _reconcile_resource_pairs(groups)
    prompt_section = _prompt_section(groups) if groups else None
    unrecognized = [
        {"block_id": block_id, **item}
        for block_id, text in block_texts.items()
        for item in _unrecognized_candidates(text, extracted_by_block.get(block_id, []))
    ]
    return {
        "groups": groups,
        "prompt_section": prompt_section,
        "diagnostics": {
            "patterns_version": PATTERNS_VERSION,
            "groups": groups,
            # 只进诊断：识别不完整时不能把空结果当作“已核对无冲突”。
            "unrecognized_candidates": unrecognized,
        },
    }


def _short_source(group: dict) -> str:
    return f"来源 {group['source_id']}"


def _object_suffix(group: dict) -> str:
    return f"（对象：{group['object']}）" if group.get("object") else ""


def _prompt_section(groups: list[dict]) -> str:
    lines = [
        PROMPT_TITLE,
        "使用规则：同一指标只使用下列“选定”值与所列统计年度；旧值只有在本卡已注明可按原年使用时，"
        "才可在正文数值前直接标明原年，且不得与选定值并列比较。不得在正文叙述来源比较、取数过程、"
        "拒用理由或“内部取数”过程。统计年度未标注的指标，不臆造年份。"
        "同一指标名作用于不同对象（如不同河流）时，各对象的值分别使用，不得合并为县域总量。",
    ]
    for group in groups:
        label, unit = group["indicator"], group["unit"]
        subject = f"{label}{_object_suffix(group)}"
        if group["status"] == "selected":
            selected = group["selected"]
            line = (
                f"- {subject}：选定 {selected['value']} {unit}"
                f"（{_short_source(selected)}，统计年度 {selected['year'] or '未标注'}）"
            )
            rejected = []
            for candidate in group["candidates"]:
                if candidate["value"] == selected["value"]:
                    continue
                rejected.append(
                    f"{candidate['value']} {unit}（{_short_source(candidate)}，"
                    f"统计年度 {candidate['year'] or '未标注'}）"
                )
            # 去重（同一拒用值可能有多个来源）
            rejected = list(dict.fromkeys(rejected))
            if rejected:
                line += "；另登记不写入正文的取值：" + "；".join(rejected)
            lines.append(line)
        elif group["status"] == "by_year":
            rows = group.get("by_year") or _by_year_rows(group["candidates"])
            listed = "；".join(
                f"{row['year']}年 {row['value']} {unit}（{_short_source(row)}）"
                for row in rows
            )
            latest = next((row for row in reversed(rows) if row.get("year")), None)
            lines.append(
                f"- {subject}：按年度并存（同一来源记录多个年度值，均为有效记录）：{listed}。"
                + (
                    f"正文当前叙述使用最新年度（{latest['year']}年）值，可不标年；"
                    if latest
                    else "正文当前叙述使用最新值，可不标年；"
                )
                + "引用旧值必须在数值前直接标明原年；不得把旧值当作现时值，不得与最新值并列比较。"
            )
        else:
            options = list(
                dict.fromkeys(
                    f"{candidate['value']} {unit}（{_short_source(candidate)}，"
                    f"统计年度 {candidate['year'] or '未标注'}）"
                    for candidate in group["candidates"]
                )
            )
            reason_text = {
                "same_priority_same_year": "同年度同优先级来源冲突",
                "same_source_same_or_missing_year": "同一来源存在同年度或未标年度的多个不同值",
                "incompatible_resource_pair": "资源配对不一致；不得同时选用可开发量大于理论量的组合，省去未核定的可选指标，不补造年代或定义",
            }.get(group.get("reason") or "", "资料冲突")
            lines.append(
                f"- {subject}：待定（{reason_text}：{'；'.join(options)}）。"
                "正文不写该指标，或将该资料冲突列入 open_questions，不得自行择一。"
            )
    return "\n".join(lines)


def selected_value_map(groups: list[dict]) -> dict[tuple[str, str, str | None], str]:
    """(指标, 单位, 对象) -> 选定值；供事后检测区分“当前值 / 旧值”。"""
    out: dict[tuple[str, str, str | None], str] = {}
    for group in groups or []:
        selected = group.get("selected")
        if group.get("status") == "selected" and selected:
            out[(group["indicator"], group["unit"], group.get("object"))] = selected["value"]
    return out


def repair_directives(groups: list[dict]) -> list[dict]:
    """修复循环用的定向指令：只带指标/对象/选定值/年度并存量，不带内部决策过程。"""
    directives = []
    for group in groups or []:
        directives.append(
            {
                "indicator": group["indicator"],
                "unit": group["unit"],
                "object": group.get("object"),
                "status": group["status"],
                "reason": group.get("reason"),
                "selected": group.get("selected"),
                "by_year": group.get("by_year"),
                "candidates": [
                    {
                        "value": candidate["value"],
                        "year": candidate.get("year"),
                        "source_id": candidate["source_id"],
                    }
                    for candidate in group["candidates"]
                ],
            }
        )
    return directives



def detect_card_violations(blocks: list[dict], groups: list[dict]) -> list[dict]:
    """Check the selected ledger even when a wrong value occurs only once."""
    lookup={(g['indicator'],g['unit'],g.get('object')):g for g in groups or []}
    issues=[]
    for block in blocks:
        if not isinstance(block,dict) or block.get('type')=='heading':continue
        for item in _extract(block_text(block)):
            group=lookup.get((item['label'],item['unit'],item.get('object')))
            if not group:continue
            code=None;selected=group.get('selected')or {};year=item.get('year')
            value=item['value_key']
            matching=[c for c in group.get('candidates',[])if _value_key(c['value'])==value]
            if group['status']=='pending':
                code='REGIONAL_INDICATOR_PENDING_USED'
            elif group['status']=='selected' and value!=_value_key(selected['value']):
                # An explicitly dated, actually sourced historical value remains usable.
                historical=year and year!=selected.get('year') and any(c.get('year')==year for c in matching)
                if not historical:code='REGIONAL_INDICATOR_NOT_SELECTED'
            elif group['status']=='by_year':
                rows=group.get('by_year')or []
                latest=max(rows,key=lambda r:str(r.get('year')or ''))if rows else {}
                allowed=any(_value_key(r['value'])==value and r.get('year')==year for r in rows)if year else value==_value_key(latest.get('value',''))
                if not allowed:code='REGIONAL_INDICATOR_NOT_SELECTED'
            # No extracted year is incomplete evidence, not proof that the stated year is false.
            known_years={c['year'] for c in matching if c.get('year')}
            if not code and year and known_years and year not in known_years:
                code='REGIONAL_INDICATOR_YEAR_UNSUPPORTED'
            if code:
                issues.append({'code':code,'severity':'major','block_id':str(block.get('id')or ''),
                    'message':f"区域指标{item['label']}的数值或统计期未符合已核定选用卡；核对来源并修正关联，不自补年份或取数声明。",
                    'detail':{'indicator':item['label'],'unit':item['unit'],'object':item.get('object'),
                        'selected':selected or None,'status':group['status'],
                        'occurrences':[{'block_id':str(block.get('id')or ''),'value':item['value_text'],'year':year}]}})
    return issues


def block_text(block: dict) -> str:
    block_type = block.get("type")
    if block_type in ("heading", "paragraph"):
        return str(block.get("text") or "")
    if block_type == "list":
        return "\n".join(str(item) for item in (block.get("items") or []))
    if block_type == "table":
        parts = [str(block.get("caption") or "")]
        parts.extend(str(item) for item in (block.get("headers") or []))
        for row in block.get("rows") or []:
            parts.extend(str(cell) for cell in (row or []))
        return "\n".join(parts)
    if block_type in ("equation", "diagram"):
        parts = [str(block.get("caption") or ""), str(block.get("applicability") or "")]
        parts.extend(str(node.get("label") or "") for node in (block.get("nodes") or []))
        return "\n".join(parts)
    return ""


_POWER_THEORY_LABEL = "水能理论蕴藏量"
_POWER_DEVELOPED_LABEL = "水能可开发量"
_POWER_KW_FACTORS = {
    "千瓦": Decimal(1),
    "兆瓦": Decimal(1000),
    "万千瓦": Decimal(10000),
}


def _power_occurrence_rows(blocks: list[dict]) -> list[dict]:
    """抽取水能理论蕴藏量/可开发量出现处（含块号、位置与写法来源）。"""
    rows: list[dict] = []
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") == "heading":
            continue
        block_id = str(block.get("id") or "")
        text = block_text(block)
        for item in _extract(text):
            if item["label"] not in (_POWER_THEORY_LABEL, _POWER_DEVELOPED_LABEL):
                continue
            rows.append({**item, "block_id": block_id, "text": text})
    return rows


def _power_kw(item: dict) -> Decimal | None:
    factor = _POWER_KW_FACTORS.get(item.get("unit") or "")
    if factor is None:
        return None
    try:
        return Decimal(str(item.get("value_key") or "")) * factor
    except (InvalidOperation, ValueError):
        return None


def _same_sentence(text: str, first: dict, second: dict) -> bool:
    start = min(int(first.get("start") or 0), int(second.get("start") or 0))
    end = max(int(first.get("end") or 0), int(second.get("end") or 0))
    return not any(char in text[start:end] for char in _YEAR_SENTENCE_BOUNDARIES)


def _power_row(item: dict) -> dict:
    return {
        "value": item["value_text"],
        "unit": item["unit"],
        "year": item.get("year"),
        "object": item.get("object"),
        "block_id": item.get("block_id"),
        "variant": item.get("variant"),
    }


def detect_power_parity(blocks: list[dict]) -> list[dict]:
    """D39/P4：水能理论蕴藏量与可开发量的确定性配对检查（只检测不改写）。

    1. 同一对象（object=None 视为全县）同时出现两个指标，且可开发量大于理论蕴藏量
       → `POWER_PARITY_INCONSISTENT`（major）。物理上可开发量不应超过理论蕴藏量，
       命中即说明两个数值不是同一统计口径或引用有误。
    2. 同一段落内同时出现“理论蕴藏量”与“可供开发…资源”介绍句式，却既不同句、
       也未同时标注相同年份 → `POWER_CALIBER_MIXED`（major，提示人工核对口径）。
       边界取“从宽记提示”：只要无法证明是同句同年标注就提示；本轮不升 blocker，
       留给人工确认来源年代与指标定义。
    """
    rows = _power_occurrence_rows(blocks)
    if not rows:
        return []
    issues: list[dict] = []

    grouped: dict[str | None, dict[str, list[dict]]] = {}
    for item in rows:
        bucket = grouped.setdefault(item.get("object"), {"theory": [], "developed": []})
        key = "theory" if item["label"] == _POWER_THEORY_LABEL else "developed"
        bucket[key].append(item)
    for object_name, bucket in sorted(grouped.items(), key=lambda pair: str(pair[0] or "")):
        theory, developed = bucket["theory"], bucket["developed"]
        if not theory or not developed:
            continue
        contradictions = []
        for dev in developed:
            for theo in theory:
                dev_kw, theo_kw = _power_kw(dev), _power_kw(theo)
                if dev_kw is None or theo_kw is None:
                    continue
                if dev_kw > theo_kw:
                    contradictions.append((dev, theo))
        if not contradictions:
            continue
        subject = f"{object_name}（{object_name}）" if object_name else "全县"
        detail_rows = [_power_row(item) for pair in contradictions for item in pair]
        issues.append(
            {
                "code": "POWER_PARITY_INCONSISTENT",
                "severity": "major",
                "message": (
                    f"同一对象（{subject}）的可开发量大于理论蕴藏量（"
                    + "；".join(
                        f"可开发量 {dev['value_text']} {dev['unit']} > 理论蕴藏量 {theo['value_text']} {theo['unit']}"
                        for dev, theo in contradictions
                    )
                    + "），两者不是同一统计口径或引用有误；须人工核对来源后统一，不得直接并列。"
                ),
                "detail": {
                    "object": object_name,
                    "theoretical": [_power_row(item) for item in theory],
                    "developed": [_power_row(item) for item in developed],
                    "occurrences": detail_rows,
                },
            }
        )

    for block in blocks:
        if not isinstance(block, dict) or block.get("type") == "heading":
            continue
        block_id = str(block.get("id") or "")
        text = block_text(block)
        block_rows = [item for item in rows if item["block_id"] == block_id]
        theory = [item for item in block_rows if item["label"] == _POWER_THEORY_LABEL]
        intro = [
            item
            for item in block_rows
            if item["label"] == _POWER_DEVELOPED_LABEL and item.get("variant") == "intro_phrase"
        ]
        if not theory or not intro:
            continue
        unproven: list[tuple[dict, dict]] = []
        for theo in theory:
            for dev in intro:
                if theo.get('object')!=dev.get('object'):
                    continue
                same_sentence = _same_sentence(text, theo, dev)
                same_year = bool(theo.get("year")) and theo.get("year") == dev.get("year")
                if same_sentence and same_year:
                    continue
                unproven.append((theo, dev))
        if not unproven:
            continue
        issues.append(
            {
                "code": "POWER_CALIBER_MIXED",
                "severity": "major",
                "message": (
                    f"块 {block_id} 同段并列了“水能理论蕴藏量”与介绍性“可供开发…资源”数值，"
                    "但未同句、未标注相同统计年份；两者可能不是同一统计口径，须人工核对来源年代与指标定义，"
                    "不得直接比较或加总。"
                ),
                "detail": {
                    "block_id": block_id,
                    "occurrences": [
                        _power_row(item) for pair in unproven for item in pair
                    ],
                },
            }
        )
    return issues


def detect_inconsistent_values(blocks: list[dict], current_values: dict | None = None,
                               groups: list[dict] | None = None) -> list[dict]:
    """生成后 safety net：同指标同单位同对象出现多个值且未按年度区分 → major issue。

    只检测，不改写正文。豁免（D34/A4，对齐 Skill“旧值标明原年即可”）：
    - 每个标注了年份的年度内只有一个值；
    - 未标年的出现处只允许包含同一个值（即当前值）；其余值每次出现都必须带年份。
    `current_values` 由指标卡给出 {(指标, 单位, 对象): 选定值}，用于识别“未标年的当前值”；
    未提供时按“未标年处只有一个值”判断。
    """
    occurrences: dict[tuple[str, str, str | None], list[dict]] = {}
    for block in blocks:
        if not isinstance(block, dict) or block.get("type") == "heading":
            continue
        block_id = str(block.get("id") or "")
        for item in _extract(block_text(block)):
            occurrences.setdefault(
                (item["label"], item["unit"], item.get("object")), []
            ).append(
                {
                    "value": item["value_text"],
                    "year": item.get("year"),
                    "block_id": block_id,
                }
            )
    issues = []
    for (label, unit, object_name), items in occurrences.items():
        values = {item["value"] for item in items}
        if len(values) < 2:
            continue
        per_year: dict[str, set[str]] = {}
        for item in items:
            if item["year"]:
                per_year.setdefault(item["year"], set()).add(item["value"])
        unmarked = {item["value"] for item in items if not item["year"]}
        exempt = (
            all(len(group) == 1 for group in per_year.values())
            and len(unmarked) <= 1
        )
        if exempt and unmarked and current_values is not None:
            key = (label, unit, object_name)
            if key in current_values:
                if unmarked != {current_values[key]}:
                    exempt = False
            else:
                # R2：指标卡给出候选但未选定（同源同年/缺年份 → pending）时，
                # 未标年的值不能自动当作“当前值”获得豁免；否则“待定”会被
                # detect 的空结果误报成“已核对无冲突”。
                exempt = False
        if exempt:
            continue
        subject = label + (f"（{object_name}）" if object_name else "")
        issues.append(
            {
                "code": "REGIONAL_INDICATOR_INCONSISTENT",
                "severity": "major",
                "message": (
                    f"概况正文同一指标同单位出现多个数值（{subject}：" + "/".join(sorted(values))
                    + f" {unit}），且未按统计年度分别标明；须人工核对统一来源。"
                ),
                "detail": {
                    "indicator": label,
                    "unit": unit,
                    "object": object_name,
                    "values": sorted(values),
                    "occurrences": items,
                },
            }
        )
    # D39/P4：水能理论/可开发配对检查与既有区域指标混值检查同层返回。
    issues.extend(detect_power_parity(blocks))
    # D44/B3：同一对象同一指标的“万亩 vs 亩”等多精度/多形态写法统一提示（只提示不改值）。
    issues.extend(detect_precision_variants(blocks))
    # D44/B1：必要性节整段复述已选经济指标数值的值级检查（需指标卡 groups）。
    issues.extend(detect_necessity_restatement(blocks, groups))
    return issues


# ---------------------------------------------------------------------------
# D44/B3：同指标多精度/多形态统一提示
# ---------------------------------------------------------------------------

# 单位族：base 为基准单位，factor 为换算系数。只收录现有 _UNIT_MAP 覆盖不到的
# 面积/产量/电量类单位族（其余同单位多值已由 detect_inconsistent_values 负责），
# 避免同一问题被两处重复报出。
_PRECISION_UNITS: dict[str, tuple[str, Decimal]] = {
    "万亩": ("平方米", Decimal(20000000) / 3),
    "亩": ("平方米", Decimal(2000) / 3),
    "万公顷": ("平方米", Decimal(100000000)),
    "公顷": ("平方米", Decimal(10000)),
    "平方公里": ("平方米", Decimal(1000000)),
    "平方千米": ("平方米", Decimal(1000000)),
    "万平方米": ("平方米", Decimal(10000)),
    "平方米": ("平方米", Decimal(1)),
    "千瓦时": ("千瓦时", Decimal(1)),
    "万千瓦时": ("千瓦时", Decimal(10000)),
    "亿千瓦时": ("千瓦时", Decimal(100000000)),
}
_PRECISION_UNIT_RE = "|".join(sorted((re.escape(u) for u in _PRECISION_UNITS), key=len, reverse=True))
# 既有指标模式已覆盖的单位（同单位多值由 detect_inconsistent_values 报），
# 精度检查只补这些单位覆盖不到的写法，避免同一问题两处重复。
_COVERED_UNITS = frozenset(unit for mapping in _UNIT_MAP.values() for unit in mapping)
# 指标短语 +（可选）连接词 + 数值 + 单位；指标短语只取汉字，避免把年份并进来。
_PRECISION_RE = re.compile(
    rf"(?P<key>[一-鿿]{{2,12}}?)(?:为|是|约|达|达到|共|共有|有|超过|突破|合计|约合|近)?\s*"
    rf"(?P<num>{_NUMBER})\s*(?P<unit>{_PRECISION_UNIT_RE})"
)
# 去掉定语后剩下的“对象+指标”才参与同组比较（“全县苹果种植面积”→“苹果面积”）。
_PRECISION_MODIFIERS = (
    "全县范围", "全县", "全县境内", "境内", "县域", "该县", "本县", "全县区",
    "现有", "目前", "种植", "播种",
    "栽培", "养殖", "总", "共",
)
_PRECISION_METRIC_NORMALIZE = (
    ("种植面积", "面积"), ("播种面积", "面积"), ("栽培面积", "面积"),
    ("养殖面积", "面积"), ("总产量", "产量"), ("总面积", "面积"),
)


def _precision_key(phrase: str) -> str:
    key = str(phrase or "").removeprefix('年')
    for modifier in _PRECISION_MODIFIERS:
        key = key.replace(modifier, "")
    for source, target in _PRECISION_METRIC_NORMALIZE:
        key = key.replace(source, target)
    return key.strip() or str(phrase or "")


def _precision_rows(blocks: list[dict]) -> dict[tuple[str, str], list[dict]]:
    grouped: dict[tuple[str, str], list[dict]] = {}
    for block in blocks or []:
        if not isinstance(block, dict) or block.get("type") == "heading":
            continue
        block_id = str(block.get("id") or "")
        text = block_text(block)
        for match in _PRECISION_RE.finditer(text):
            unit = match.group("unit")
            base_unit, factor = _PRECISION_UNITS[unit]
            num_text = match.group("num")
            try:
                value = Decimal(num_text.replace(",", "")) * factor
            except InvalidOperation:
                continue
            decimals = len(num_text.split(".")[1]) if "." in num_text else 0
            place = factor / (Decimal(10) ** decimals)
            grouped.setdefault((_precision_key(match.group("key")), base_unit), []).append(
                {
                    "block_id": block_id,
                    "phrase": match.group("key"),
                    "value": value,
                    "num": num_text,
                    "unit": unit,
                    "base_unit": base_unit,
                    "half": place / 2,
                    "year": _nearby_year(text, match.start('num'), match.end(), None),
                    "context": re.sub(r"\s+", " ", text[max(0, match.start() - 20):match.end() + 20]).strip(),
                }
            )
    return grouped


def _precision_format(row: dict) -> str:
    return f"{row['num']}{row['unit']}"


def detect_precision_variants(blocks: list[dict]) -> list[dict]:
    """D44/B3：同一对象同一指标出现不同精度/形态（10万亩 vs 53000亩、6万亩 vs 6.08万亩）。

    只检测不改写。判定：
    - 换算到基准单位后数值不同，且差值超过最粗写法的半个末位 → major（数值不一致）；
    - 差值在舍入范围内（如 6万亩 与 6.08万亩）→ minor（写法/精度不统一，建议统一）；
    - 分别比较各已知年度；未标年值与已标年值不符仍须报审，不能假设它属于另一年；
    - 单位已在 `_UNIT_MAP` 覆盖（平方公里/万元/万吨…）时不重复报——同单位多值
      由 detect_inconsistent_values 负责，本函数只补它覆盖不到的单位族。
    """
    issues: list[dict] = []
    for (key, _dimension), all_rows in sorted(_precision_rows(blocks).items()):
        # Compare only within a known year; an undated conflicting value must
        # still be reviewed, rather than hiding it by inventing another year.
        years = sorted({r['year'] for r in all_rows if r['year']})
        partitions = [[r for r in all_rows if not r['year'] or r['year'] == year]
                      for year in years] if years else [all_rows]
        seen: set[tuple] = set()
        for rows in partitions:
            found = _compare_precision_rows(key, rows)
            for issue in found:
                signature = tuple((r['block_id'], r['value'], r['year'])
                                  for r in issue['detail']['occurrences'])
                if signature not in seen:
                    seen.add(signature)
                    issues.append(issue)
    return issues


def _compare_precision_rows(key: str, rows: list[dict]) -> list[dict]:
    issues: list[dict] = []
    # Keep a separate helper so comparisons never span statistical years.
    if rows:
        if len(rows) < 2 or not key:
            return []
        if all(row["unit"] in _COVERED_UNITS for row in rows):
            return []
        units = {row["unit"] for row in rows}
        values = {row["value"] for row in rows}
        if len(values) < 2:
            # 数值一致但写法不同（10000亩 vs 1万亩）→ 统一写法提示
            if len(units) > 1:
                issues.append(_precision_issue(key, rows, "minor",
                    f"同一对象同一指标的写法不统一（{'/'.join(sorted({_precision_format(r) for r in rows}))}），"
                    "换算后数值一致；建议全文统一单位与精度。"))
            return issues
        tolerance = max(row["half"] for row in rows)
        spread = max(values) - min(values)
        forms = "/".join(sorted({_precision_format(row) for row in rows}))
        if spread <= tolerance:
            issues.append(_precision_issue(key, rows, "minor",
                f"同一对象同一指标出现不同精度写法（{forms}），差值在舍入范围内；"
                "请统一到同一精度，避免读者误认为两个数。"))
        else:
            issues.append(_precision_issue(key, rows, "major",
                f"同一对象同一指标在不同位置数值不一致（{forms}）；"
                "须核对来源后统一数值与统计期，不得并列不同口径。"))
    return issues


def _precision_issue(key: str, rows: list[dict], severity: str, message: str) -> dict:
    return {
        "code": "REGIONAL_INDICATOR_PRECISION",
        "severity": severity,
        "block_id": rows[0]["block_id"],
        "message": f"{key}：{message}",
        "detail": {
            "indicator_key": key,
            "severity_reason": "数值不一致" if severity == "major" else "精度/写法不统一",
            "occurrences": [
                {
                    "block_id": row["block_id"],
                    "value": _precision_format(row),
                    "year": row["year"],
                    "context": row["context"],
                }
                for row in rows
            ],
        },
    }


# ---------------------------------------------------------------------------
# D44/B1：必要性节整段复述已选经济指标
# ---------------------------------------------------------------------------

# 经济类指标：出现这些词的指标视为“经济数据”，复述到必要性节属于跑题。
_ECONOMIC_LABEL_KEYWORDS = (
    "生产总值", "GDP", "财政", "收入", "产值", "粮食", "游客", "旅游",
    "工业", "农业", "社会消费品", "固定资产投资", "人均",
)
# 必要性节块号前缀（s4 段，块号约定“s<节号>b<块号>”，对应概况章“建设必要性”一节）。
_NECESSITY_BLOCK_PREFIX = "s4"
NECESSITY_RESTATE_THRESHOLD = 3


def _economic_group_map(groups: list[dict] | None) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for group in groups or []:
        label = str(group.get("indicator") or "")
        selected = group.get("selected") or {}
        if group.get("status") != "selected" or not selected:
            continue
        if not any(keyword in label for keyword in _ECONOMIC_LABEL_KEYWORDS):
            continue
        out[label] = group
    return out


def detect_necessity_restatement(
    blocks: list[dict], groups: list[dict] | None, *, threshold: int = NECESSITY_RESTATE_THRESHOLD
) -> list[dict]:
    """D44/B1：必要性节（s4*）整段复述指标卡已选经济值 → major issue（只检测）。

    只统计“值级复述”：块内出现的经济指标数值与指标卡选定值相同才计一次，
    因此正常引用一句“县域生产总值 120 亿元”不会命中；连续罗列已选经济指标数值
    （≥threshold 处，或并列 ≥2 个不同经济指标）才提示必要性节跑题。
    """
    economics = _economic_group_map(groups)
    if not economics:
        return []
    occurrences: list[dict] = []
    for block in blocks or []:
        if not isinstance(block, dict) or block.get("type") == "heading":
            continue
        block_id = str(block.get("id") or "")
        if not block_id.startswith(_NECESSITY_BLOCK_PREFIX):
            continue
        text = block_text(block)
        for item in _extract(text):
            group = economics.get(item["label"])
            if not group:
                continue
            selected = group["selected"]
            if item["unit"] != group.get("unit"):
                continue
            if _value_key(item["value_text"]) != _value_key(selected.get("value")):
                continue
            occurrences.append(
                {
                    "block_id": block_id,
                    "indicator": item["label"],
                    "value": item["value_text"],
                    "unit": item["unit"],
                    "year": item.get("year"),
                }
            )
    if len(occurrences) < threshold and len({item["indicator"] for item in occurrences}) < 2:
        return []
    labels = list(dict.fromkeys(item["indicator"] for item in occurrences))
    return [
        {
            "code": "REGIONAL_INDICATOR_NECESSITY_RESTATED",
            "severity": "major",
            "block_id": occurrences[0]["block_id"],
            "message": (
                f"必要性节复述了前文经济指标数值 {len(occurrences)} 处"
                f"（{'、'.join(labels[:4])}）；必要性应说明缺项/缺资料对方案的影响，"
                "不整段复述区域经济数据，请改写为影响分析。"
            ),
            "detail": {
                "indicator_labels": labels,
                "count": len(occurrences),
                "threshold": threshold,
                "occurrences": occurrences,
            },
        }
    ]

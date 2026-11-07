"""D45: fork frozen candidate 1.5.33 -> candidate 1.5.34 (chapter-7 quality/schedule/secrecy).

Adds a standalone secrecy card and a combined "质量、进度、保密" chapter card, plus
small additive sections in the quality and schedule cards.  Only skill files change.
1.5.33 stays the active root and is not modified; nothing is applied.
"""
from pathlib import Path
import json
import re
import sys

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import skills
from app.services import topic_coverage

OUT = Path("var/quality/s2-implementation-2026-10-29")
PARENT_VERSION = "1.5.33"
PARENT_HASH = "3be92fe6fb218ebc4444505edfc23ae1c535c62aeee31a26dfa494b45e646a52"
TARGET = OUT / "candidate-1.5.34"
PACKAGE = TARGET / "water_design_v1"

QUALITY_ADDITION = """
## 质量目标分层与岗位质量责任（1.5.34）

质量目标按三层表述：项目总目标写成果满足招标文件质量标准和审查要求；岗位目标按项目负责人、专业负责人、校核人、审查人、核定人分别写明本岗位对哪些成果、哪类问题负责；过程目标按设计输入、专业会签、计算复核、图纸出版等控制点设定检查项。目标指标采用可履约的承诺口径（如成果符合约定质量标准、审查意见按期闭环），不编造历史合格率、返工次数或获奖记录；没有资料支撑的量化指标不写具体数字。

岗位质量目标与组织机构章的岗位设置一致；同一成果的编制人与校核人分设，负责人兼任编制时另行安排独立校核人员。岗位目标与实际分工不一致时，先调整分工再表述目标。

## 外业与测绘成果的质量检查（1.5.34）

测量、勘察外业成果实行作业组自查、专业互检、专职检查、成果验收的分级检查，检查比例和记录方式在质量计划中明确；检查发现的问题退回作业组返补，复检合格后方可进入下道工序。外业原始记录当场填写，不事后追记；仪器使用前完成检校并记录。测绘成果的检查依据现行测绘成果质量评定标准，标准编号和版本按已核实的现行有效版本引用。
"""

SCHEDULE_ADDITION = """
## 进度计划的编制原则（1.5.34）

进度计划按合同工作范围和专业逻辑编制：遵守勘察设计程序，前后阶段衔接合理；各专业并行但不相互干扰，工作量均衡；对受外部审查、资料交付和现场条件影响较大的阶段留有余地；质量与进度冲突时以成果质量为先，通过资源调配而不是压缩必要校审时间保工期。计划以工作分解结构为基础，任务写明输入、输出、责任岗位和前置条件。

阶段天数只有在招标期限明确且资源配置可落实时才写，各阶段合计不超过服务期限；外部审查周期不由本单位承诺时，单列为发包人或审查单位控制的条件，不并入本单位作业天数。
"""

FORBIDDEN = [
    "越西", "西昌", "凉山", "昭觉", "四川", "河南", "米易", "威远",
    "越溪", "五马箐", "五里河", "河东大桥", "瓦岩沟",
]


def _append_section(path: Path, marker: str, addition: str) -> None:
    text = path.read_text("utf-8")
    if marker in text:
        # 允许在已复制并在上一次中断的运行上重跑；内容不重复追加
        assert text.count(addition.strip()) == 1
        return
    path.write_text(text.rstrip() + "\n\n" + addition.strip() + "\n", encoding="utf-8")


def main():
    parent = json.loads((OUT / f"candidate-{PARENT_VERSION}.json").read_text("utf-8"))
    assert parent["content_hash"] == PARENT_HASH
    assert skills.load_skill(root=Path(parent["root"]))["content_hash"] == PARENT_HASH
    assert skills.load_skill()["content_hash"] == PARENT_HASH, "active root changed"
    assert PACKAGE.is_dir(), "copy the parent tree first; refusing to invent one"

    _append_section(PACKAGE / "chapters" / "03-quality.md", "质量目标分层与岗位质量责任", QUALITY_ADDITION)
    _append_section(PACKAGE / "chapters" / "04-schedule.md", "进度计划的编制原则", SCHEDULE_ADDITION)

    manifest_path = PACKAGE / "manifest.yaml"
    manifest = yaml.safe_load(manifest_path.read_text("utf-8"))
    manifest.update(
        version="1.5.34",
        updated_at="2026-11-04",
        description=(
            "Candidate: chapter-7 three-theme coverage — standalone secrecy card and a combined "
            "quality/schedule/secrecy chapter card, with additive quality-objective and "
            "schedule-planning rules"
        ),
        description_notes=(
            "D45 chapter-7 start: the tender's content list puts quality, schedule and secrecy in one "
            "chapter, but only quality/schedule cards existed and keyword matching selected no card at "
            "all. Adds chapters/07-secrecy.md (system/responsibility, classification and access, paper "
            "and electronic carriers, personnel, external interfaces, incident handling) and "
            "chapters/08-measures.md as the combined chapter guidance, with additive sections in the "
            "quality (layered objectives, field/survey checks) and schedule (planning principles) cards. "
            "Retains all 1.5.33 content and rules."
        ),
    )
    # 重跑安全：先移除此脚本自己追加的两个条目，再按固定顺序校验并追加
    manifest["chapters"] = [c for c in manifest["chapters"] if c.get("key") not in {"secrecy", "measures"}]
    keys = [item["key"] for item in manifest["chapters"]]
    assert keys == ["org", "scheme", "quality", "schedule", "difficulty", "overview", "personnel"]
    manifest["chapters"].append(
        {
            "key": "secrecy",
            "title": "保密保证措施",
            "file": "chapters/07-secrecy.md",
            "keywords": ["保密保证措施", "保密措施", "保密管理", "保密", "机密", "涉密", "秘密"],
        }
    )
    manifest["chapters"].append(
        {
            "key": "measures",
            "title": "勘察设计质量、进度、保密等保证措施",
            "file": "chapters/08-measures.md",
            "keywords": [
                "质量、进度、保密等保证措施",
                "质量、进度、保密等保证",
                "质量、进度、保密",
            ],
        }
    )
    manifest_path.write_text(
        yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False, width=100), encoding="utf-8"
    )

    skill = skills.load_skill(root=TARGET)
    routing = {}
    for title, expected in [
        ("勘察设计质量、进度、保密等保证措施", "measures"),
        ("质量保证措施", "quality"),
        ("进度保证措施", "schedule"),
        ("保密保证措施", "secrecy"),
        ("拟投入的勘察设计人员", "personnel"),
        ("工程概况", "overview"),
    ]:
        guidance = skills.select_chapter_guidance(title, skill=skill)
        got = guidance["key"] if guidance else None
        assert got == expected, (title, got, expected)
        routing[title] = got
    topics = topic_coverage.expand_topics("勘察设计质量、进度、保密等保证措施")
    assert topics == ["勘察设计质量", "进度", "保密"], topics

    changed = ["chapters/03-quality.md", "chapters/04-schedule.md",
               "chapters/07-secrecy.md", "chapters/08-measures.md", "manifest.yaml"]
    leaks = {}
    latin = {}
    for rel in changed:
        text = (PACKAGE / rel).read_text("utf-8")
        hit = [term for term in FORBIDDEN if term in text]
        if hit:
            leaks[rel] = hit
        # 新卡要求全中文；既有卡只允许原有的 ISO/WBS 等行业缩写
        tokens = sorted(set(re.findall(r"[A-Za-z]{2,}", text)) - {"ISO", "WBS"})
        if tokens and (rel.startswith("chapters/07") or rel.startswith("chapters/08")):
            latin[rel] = tokens
    assert not leaks, leaks
    assert not latin, latin

    record = {
        "root": str(TARGET.resolve()),
        "version": skill["version"],
        "content_hash": skill["content_hash"],
        "files": skill["files"],
        "parent_version": PARENT_VERSION,
        "parent_hash": PARENT_HASH,
        "business_accepted": False,
        "adopted": False,
        "basis": (
            "D45 chapter-7 start: the chapter title carries three themes but no card matched it "
            "(keyword score below threshold), and the secrecy theme had no card at all. Adds a "
            "standalone secrecy card and a combined chapter card, plus additive quality-objective "
            "and schedule-planning rules. Frozen candidate, not applied; root remains 1.5.33."
        ),
        "routing": routing,
        "topics": topics,
    }
    (OUT / "candidate-1.5.34.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(json.dumps({
        "version": record["version"],
        "content_hash": record["content_hash"],
        "file_count": len(record["files"]),
        "routing": routing,
        "topics": topics,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

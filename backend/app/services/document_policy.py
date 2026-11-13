"""Document purpose, independent of tender-specific section ordinals.

format: also contains technical chapters, so its prefix is never a form classifier.
Legal forms retain the original template and verified business data; the prose
generator must not turn them into instructions about filling out the form.
"""
import re


_FORM_TITLES = re.compile(
    r"(?:法定代表人|单位负责人).*(?:授权书|身份证明)|联合体.*协议|"
    r"(?:报价函|投标函|承诺函|报价一览表|商务应答表|商务偏离表|"
    r"供应商基本情况表|投标人基本情况表|类似项目业绩一览表|技术应答表|技术偏离表)|"
    r"(?:资格|资质).*证明材料"
    r"|^保密承诺(?:书|函)?$"
    r"|(?:人员|设备)(?:情况|配置|投入|明细)表$"
)


def kind(title: str, section_key: str | None = None) -> str:
    title = re.sub(r"\s+", "", str(title or ""))
    if _FORM_TITLES.search(title):
        return "form"
    if any(word in title for word in ("履约能力", "企业能力", "服务能力", "公司业绩")):
        return "evidence"
    return "narrative"


def default_target(title: str, section_key: str | None = None) -> int:
    purpose = kind(title, section_key)
    if purpose == "form":
        return 0  # a form has fields, not a prose word quota
    if purpose == "evidence":
        return 1000
    if any(word in title for word in ("总体方案", "勘察设计方案", "技术方案")):
        return 6000
    if "人员" in title:
        return 1800
    return 3200


def effective_target(chapter, recommended_length: int | None = None) -> int:
    configured = getattr(chapter, 'target_length', None)
    # Preserve explicitly changed targets; replace the legacy automatic 3200 quota.
    if recommended_length is not None and configured in (None, 3200):
        return recommended_length
    return int(configured or default_target(chapter.title))


def length_bounds(chapter, recommended_length: int | None = None) -> tuple[int, int]:
    purpose = kind(chapter.title, getattr(chapter, "section_key", None))
    if purpose == "form":
        return 0, 0
    # Evidence chapters need sufficient real material, not a minimum essay size.
    if purpose == "evidence":
        return 0, 3000
    target = max(800, min(10000, effective_target(chapter, recommended_length)))
    return max(500, int(target * 0.65)), min(14000, int(target * 1.4))


def apply_to_outline(chapters: list[dict]) -> list[dict]:
    for item in chapters:
        purpose = kind(item['title'], item.get('section_key'))
        item['generation_kind'] = purpose
        if purpose == 'form':
            item['target_length'] = 0
            item['objective'] = '沿用本次采购原始格式模板，填写已核验企业及报价数据并核对签章；不生成填写说明。'
        elif item.get('level') == 1:
            item['target_length'] = default_target(item['title'], item.get('section_key'))
    return chapters

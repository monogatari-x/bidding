"""D9 补充：评分项分类（technical / commercial / price / rules）。

目的：技术标目录只应为“技术方案类”评分项负责；资信业绩、报价、评标规则类评分项
由商务标/报价文件/评标办法响应，不能算成“技术标缺章”。

规则：先排除评标规则，再判报价，再判商务/资信，剩余默认 technical（宁多不少）。
"""
from __future__ import annotations

# 评标办法/评分标准说明/得分计算/排序——不是可响应内容
_RULE_MARKERS = (
    "评标办法",
    "评分标准",
    "评审因素",
    "分值计算",
    "得分计算",
    "保留小数点",
    "保留两位",
    "四舍五入",
    "排序",
    "推荐中标候选人",
    "评标委员会",
    "综合评估法",
    "评分相等",
    "计算出得分",
    "评审标准",
    "评标程序",
    "评标方法",
    "打分",
    "计分",
)

# 报价/价格分/报价计算公式——由报价文件响应
_PRICE_MARKERS = (
    "投标报价",
    "评标价",
    "报价",
    "下浮率",
    "费率",
    "价格分",
    "报价得分",
    "评标基准价",
    "基准价",
    "报价计算",
    "价格标",
    "价格评审",
)

# 资信/业绩/资质/证书/职称/注册人员等——由商务标/资源库响应
_COMMERCIAL_MARKERS = (
    "资信",
    "业绩",
    "资质",
    "证书",
    "获奖",
    "奖项",
    "信用",
    "信誉",
    "财务",
    "营业执照",
    "职称",
    "注册",
    "人员资格",
    "企业荣誉",
    "认证",
    "纳税",
    "注册资本",
    "净资产",
    "类似项目",
    "审计报告",
    "履约评价",
    "ISO",
    "AAA",
)

TECHNICAL = "technical"
COMMERCIAL = "commercial"
PRICE = "price"
RULES = "rules"
SCORING_CLASSES = (TECHNICAL, COMMERCIAL, PRICE, RULES)

CLASS_LABELS = {
    TECHNICAL: "技术标",
    COMMERCIAL: "商务/资信",
    PRICE: "报价",
    RULES: "评标规则",
}


def _text(req) -> str:
    """以 quote 为主；只有 quote 为空时才退回 interpretation。

    不能把 interpretation 拼进来：S1 有商业业绩项的 interpretation 是“业绩评分标准”，
    拼进来会命中“评分标准”而误判为 rules。
    """
    if isinstance(req, dict):
        quote = req.get("quote") or ""
        interpretation = req.get("interpretation") or ""
    else:
        quote = getattr(req, "quote", "") or ""
        interpretation = getattr(req, "interpretation", "") or ""
    return quote if str(quote).strip() else interpretation


def classify_scoring(req) -> str:
    """把一条评分项归为 technical / commercial / price / rules。

    判定顺序：评标规则 → 报价 → 商务/资信 → 默认技术（拿不准算技术，宁多不少）。
    """
    text = _text(req)
    if not text.strip():
        return TECHNICAL
    if any(marker in text for marker in _RULE_MARKERS):
        return RULES
    if any(marker in text for marker in _PRICE_MARKERS):
        return PRICE
    if any(marker in text for marker in _COMMERCIAL_MARKERS):
        return COMMERCIAL
    return TECHNICAL

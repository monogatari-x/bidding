"""D28：STYLE_DEFENSIVE 确定性检测 + 一次模型重写 + 残留记 issue。"""
import json

from app.llm import LLMResult
from app.services import chapter_generation as cg
from app.services import style_lint


ELEVEN_SAMPLES = [
    ("按招标文件载明", "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。"),
    ("须结合确认", "料场位置须结合招标文件及现场调查确认。"),
    ("以…为准", "工程边界以招标文件及澄清文件确认的起止位置为准。"),
    ("不在本节预设", "疏浚深度与加固结构形式不在本节预设。"),
    ("系末位精度舍入", "与总口径相差0.005km，系末位精度舍入所致。"),
    ("以澄清为准", "最终堤防长度以澄清为准。"),
    ("不以任一…替代", "我单位不以任一单一口径替代招标文件的实质要求。"),
    ("尚缺乏", "既有资料尚缺乏系统量化记录。"),
    ("现阶段不…判定", "现阶段不对具体冲刷深度作出判定。"),
    ("资料依据不足", "资料依据不足，本段需重新生成。"),
    ("需以…为依据", "现有评价需以本阶段补充测量成果为依据。"),
]


def test_detect_all_eleven_defensive_patterns():
    blocks = [
        {"id": f"b{index + 1}", "type": "paragraph", "text": text}
        for index, (_, text) in enumerate(ELEVEN_SAMPLES)
    ]
    hits = style_lint.detect_defensive_statements(blocks)
    assert len(hits) == 11
    found = {name for hit in hits for name in hit["patterns"]}
    for name, _ in ELEVEN_SAMPLES:
        assert name in found


def test_detect_defensive_negative_keeps_normal_technical_text():
    blocks = [
        {
            "id": "p1",
            "type": "paragraph",
            "text": "拟按招标文件要求组织测绘、勘察与设计工作，项目负责人对成果质量负责。",
        },
        {
            "id": "p2",
            "type": "paragraph",
            "text": "越西县年平均气温13.3℃，多年平均降雨量1113.2毫米。",
        },
        {
            "id": "p3",
            "type": "paragraph",
            "text": "河道防洪治理需以设计洪水与水面线分析为基础确定堤顶高程和堤距。",
        },
    ]
    assert style_lint.detect_defensive_statements(blocks) == []


def test_lint_blocks_reports_style_defensive_for_paragraph_and_table():
    issues = style_lint.lint_blocks(
        [
            {"id": "b1", "type": "paragraph", "text": "工程边界以招标文件及澄清文件确认的起止位置为准。"},
            {
                "id": "t1",
                "type": "table",
                "headers": ["指标"],
                "rows": [["25.30km（分段合计24.29km，以澄清为准）"]],
            },
        ]
    )
    defensive = [issue for issue in issues if issue["code"] == "STYLE_DEFENSIVE"]
    assert len(defensive) == 2
    assert all(issue["severity"] == "minor" for issue in defensive)
    assert {issue["block_id"] for issue in defensive} == {"b1", "t1"}


def test_strip_defensive_keeps_facts_and_drops_boilerplate():
    assert (
        style_lint.strip_defensive_text(
            "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。"
        )
        == "本工程综合治理越西河河长14.07km。"
    )
    assert (
        style_lint.strip_defensive_text(
            "治理河长按分段计为6.065km与8.0km，分段合计14.065km，"
            "与总口径相差0.005km，系末位精度舍入所致。"
        )
        == "治理河长按分段计为6.065km与8.0km，分段合计14.065km，与总口径相差0.005km。"
    )
    assert style_lint.strip_defensive_text("资料依据不足，本段需重新生成。") == ""
    assert (
        style_lint.strip_defensive_text(
            "25.30km（分段合计24.29km，以澄清为准）", allow_fragment=True
        )
        == "25.30km（分段合计24.29km，以澄清为准）"
    )


def test_apply_defensive_rewrites_delete_and_guard_numbers():
    blocks = [
        {"id": "b1", "type": "paragraph", "text": "治理河长14.07km。工程边界以澄清为准。"},
        {"id": "b2", "type": "paragraph", "text": "本工程综合治理越西河河长14.07km。"},
    ]
    applied, rejected = style_lint.apply_defensive_rewrites(
        blocks,
        [
            {
                "block_id": "b1",
                "path": ["text"],
                "original": "工程边界以澄清为准。",
                "rewritten": "",
            },
            {
                "block_id": "b2",
                "path": ["text"],
                "original": "本工程综合治理越西河河长14.07km。",
                "rewritten": "本工程综合治理越西河河长25.30km。",
            },
        ],
    )
    assert applied == 0
    assert blocks[0]["text"] == "治理河长14.07km。工程边界以澄清为准。"
    assert any(item['reason']=='technical_condition_requires_review' for item in rejected)
    assert any(item["reason"] == "number_lost" for item in rejected)
    # 被拒绝的改写不得回写正文。
    assert blocks[1]["text"] == "本工程综合治理越西河河长14.07km。"


def test_public_prefixed_evidence_block_is_mapped_but_unknown_uuid_rejected():
    data = {
        "claims": [
            {
                "id": "c1",
                "block_id": "b1",
                "quote": "幅员面积2256.47平方公里",
                "quote_type": "paraphrase",
                "claim_type": "regional_background",
                "source_ids": ["public:blk-1", "public:unknown-block"],
            }
        ]
    }
    count = cg._expand_public_aliases(data, {}, {"blk-1"})
    assert count == 1
    assert data["claims"][0]["source_ids"] == ["blk-1"]


class _Stub:
    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False, *, tools=None):
        self.calls.append({"system": system, "prompt": messages[0]["content"]})
        return LLMResult(
            text=json.dumps(self.payload, ensure_ascii=False),
            thinking="",
            model="stub-model",
            input_tokens=10,
            output_tokens=20,
            raw={},
        )


def test_rewrite_defensive_calls_model_once_and_residual_gets_issue():
    blocks = [
        {
            "id": "b1",
            "type": "paragraph",
            "text": "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。",
        },
        {
            "id": "b2",
            "type": "paragraph",
            "text": "工程边界以招标文件及澄清文件确认的起止位置（14.07km）为准。",
        },
    ]
    issues = []
    warnings = []
    stub = _Stub(
        {
            "rewrites": [
                {
                    "block_id": "b1",
                    "path": ["text"],
                    "original": "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。",
                    "rewritten": "本工程综合治理越西河河长14.07km。",
                },
                {
                    "block_id": "b2",
                    "path": ["text"],
                    "original": "工程边界以招标文件及澄清文件确认的起止位置（14.07km）为准。",
                    # 残句：必须被拒绝，不能回写。
                    "rewritten": "工程边界",
                },
            ]
        }
    )
    cg._rewrite_defensive_statements(
        stub, blocks, [], {"14.07"}, issues, warnings
    )
    assert len(stub.calls) == 1
    assert blocks[0]["text"] == "本工程综合治理越西河河长14.07km。"
    remaining = style_lint.detect_defensive_statements(blocks)
    assert remaining and remaining[0]["block_id"] == "b2"
    statuses = {(issue["code"], issue.get("status"), issue.get("block_id")) for issue in issues}
    assert ("STYLE_DEFENSIVE", "verified", "b1") in statuses
    assert ("STYLE_DEFENSIVE", "suggested", "b2") in statuses


def test_rewrite_defensive_rejects_new_numbers():
    blocks = [
        {
            "id": "b1",
            "type": "paragraph",
            "text": "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。",
        }
    ]
    issues = []
    warnings = []
    stub = _Stub(
        {
            "rewrites": [
                {
                    "block_id": "b1",
                    "path": ["text"],
                    "original": "按招标文件载明的工程规模，本工程综合治理越西河河长14.07km。",
                    "rewritten": "本工程综合治理越西河河长99.9km。",
                }
            ]
        }
    )
    cg._rewrite_defensive_statements(
        stub, blocks, [], {"14.07"}, issues, warnings
    )
    assert "99.9" not in blocks[0]["text"]
    assert "14.07" in blocks[0]["text"]
    assert any("白名单外数值" in warning for warning in warnings)

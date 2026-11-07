"""D19 验收测试：工具执行循环、只读检索工具、公开来源、工程概况生成接入。

全部离线：网关用 stub client，HTTP 用 stub transport/白名单临时文件，不访问真实外网。
"""
import json
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest

from app.db import SessionLocal
from app.llm import AnthropicCompatClient, LLMError, LLMResult
from app.models import Chapter, ChapterRevision, PublicSource, ToolCallLog
from app.seed import TENANT_DEMO
from app.services import chapter_generation as cg
from app.services import chapter_research, research_tools as rt
from tests.test_d8_chapters import _chapter, _req


# ---------------------------------------------------------------------------
# 工具：stub 网关
# ---------------------------------------------------------------------------


class LoopGateway:
    """按轮返回原始 content 块，模拟 Anthropic 协议的工具循环。"""

    def __init__(self, rounds):
        self.rounds = [list(blocks) for blocks in rounds]
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False, *, tools=None):
        self.calls.append({"system": system, "messages": messages, "tools": tools})
        blocks = self.rounds.pop(0)
        return LLMResult(
            text="\n".join(b.get("text", "") for b in blocks if b.get("type") == "text"),
            thinking="",
            model="stub-model",
            input_tokens=10,
            output_tokens=5,
            raw={"content": blocks, "stop_reason": "tool_use" if any(b.get("type") == "tool_use" for b in blocks) else "end_turn"},
        )


def _make_loop_client(rounds, **kwargs):
    gateway = LoopGateway(rounds)
    client = AnthropicCompatClient.__new__(AnthropicCompatClient)
    client.base_url = "http://stub"
    client.api_key = "stub"
    client.model = "stub-model"
    client.timeout = 5
    client.chat = gateway.chat  # bound override
    return client, gateway


TOOLS = [
    {"name": "search_web", "description": "s", "input_schema": {"type": "object"}},
    {"name": "fetch_url", "description": "f", "input_schema": {"type": "object"}},
]


def test_tool_loop_two_rounds_returns_assistant_content_verbatim():
    thinking_block = {"type": "thinking", "thinking": "先搜索", "signature": "sig-1"}
    rounds = [
        [thinking_block, {"type": "text", "text": "先查资料"},
         {"type": "tool_use", "id": "t1", "name": "search_web", "input": {"query": "越西县 气候"}}],
        [{"type": "text", "text": "资料已足够，可开始撰写。"}],
    ]
    client, gateway = _make_loop_client(rounds)
    seen = []

    def on_tool_call(name, args):
        seen.append((name, args))
        return [{"title": "越西县气候", "url": "https://www.scyx.gov.cn/a", "snippet": "年均气温13.5℃"}]

    result = client.chat_with_tools("sys", [{"role": "user", "content": "取资料"}], TOOLS,
                                    max_rounds=4, budget=4, on_tool_call=on_tool_call)

    assert seen == [("search_web", {"query": "越西县 气候"})]
    assert result.rounds == 2
    assert result.stop_reason == "end_turn"
    assert len(result.tool_calls) == 1 and result.tool_calls[0]["status"] == "ok"
    assert result.input_tokens == 20 and result.output_tokens == 10
    # 第二轮请求里 assistant 消息必须原样携带 thinking + text + tool_use 块
    assistant = gateway.calls[1]["messages"][1]
    assert assistant["role"] == "assistant"
    assert assistant["content"] == rounds[0] or assistant["content"] == [
        thinking_block,
        {"type": "text", "text": "先查资料"},
        {"type": "tool_use", "id": "t1", "name": "search_web", "input": {"query": "越西县 气候"}},
    ]
    assert any(block.get("type") == "thinking" for block in assistant["content"])
    # tool_result 必须按 tool_use_id 对齐
    tool_reply = gateway.calls[1]["messages"][2]
    assert tool_reply["role"] == "user"
    assert tool_reply["content"][0]["tool_use_id"] == "t1"
    assert "年均气温13.5℃" in tool_reply["content"][0]["content"]
    assert result.messages[-1]["content"][0]["is_error"] is False


def test_tool_loop_budget_truncation_still_answers_every_tool_use():
    rounds = [
        [{"type": "tool_use", "id": "t1", "name": "search_web", "input": {"query": "a"}},
         {"type": "tool_use", "id": "t2", "name": "search_web", "input": {"query": "b"}},
         {"type": "tool_use", "id": "t3", "name": "search_web", "input": {"query": "c"}}],
        [{"type": "text", "text": "预算用尽，按现有资料撰写。"}],
    ]
    client, gateway = _make_loop_client(rounds)
    called = []
    result = client.chat_with_tools("s", [{"role": "user", "content": "q"}], TOOLS,
                                    max_rounds=4, budget=2,
                                    on_tool_call=lambda n, a: called.append(a["query"]) or {"ok": True})
    assert called == ["a", "b"]  # 第三个不再执行
    assert result.stop_reason == "budget_exhausted"
    replies = gateway.calls[1]["messages"][2]["content"]
    assert [r["tool_use_id"] for r in replies] == ["t1", "t2", "t3"]
    assert replies[2]["is_error"] is True and "预算" in replies[2]["content"]
    assert [c["status"] for c in result.tool_calls] == ["ok", "ok", "budget_exhausted"]


def test_tool_loop_max_rounds_marks_unfinished():
    tool_turn = [{"type": "tool_use", "id": "t1", "name": "search_web", "input": {"query": "x"}}]
    client, _ = _make_loop_client([tool_turn, tool_turn, tool_turn])
    result = client.chat_with_tools("s", [{"role": "user", "content": "q"}], TOOLS,
                                    max_rounds=3, budget=10, on_tool_call=lambda n, a: {"ok": True})
    assert result.rounds == 3
    assert result.stop_reason == "max_rounds_reached"
    assert len(result.tool_calls) == 3


def test_tool_exception_is_returned_as_error_result_and_loop_continues():
    rounds = [
        [{"type": "tool_use", "id": "t1", "name": "fetch_url", "input": {"url": "https://x.gov.cn/a"}}],
        [{"type": "text", "text": "抓取失败，改为依据已有资料说明缺口。"}],
    ]
    client, gateway = _make_loop_client(rounds)

    def boom(name, args):
        raise RuntimeError("域名不在白名单")

    result = client.chat_with_tools("s", [{"role": "user", "content": "q"}], TOOLS,
                                    max_rounds=3, budget=3, on_tool_call=boom)
    assert result.stop_reason == "end_turn"
    assert result.tool_calls[0]["status"] == "error"
    assert "域名不在白名单" in result.tool_calls[0]["error"]
    tool_reply = gateway.calls[1]["messages"][2]["content"][0]
    assert tool_reply["is_error"] is True
    assert "域名不在白名单" in tool_reply["content"]
    assert "说明缺口" in result.text


# ---------------------------------------------------------------------------
# 工具：白名单 / 私网 / 2MB / 解析
# ---------------------------------------------------------------------------


@pytest.fixture()
def allowlist_file(tmp_path, monkeypatch):
    path = tmp_path / "allow.txt"
    path.write_text("# test\ngov.cn\nweather.com.cn\n", encoding="utf-8")
    monkeypatch.setenv("BIDPOC_RESEARCH_ALLOWLIST", str(path))
    monkeypatch.setenv("BIDPOC_RESEARCH_PROXY", "direct")
    rt.reset_allowlist_cache()
    yield path
    rt.reset_allowlist_cache()


def test_allowlist_rejects_unknown_domain(allowlist_file):
    with pytest.raises(ValueError, match="白名单"):
        rt.validate_url("https://www.example.com/a")


def test_allowlist_accepts_subdomain(allowlist_file, monkeypatch):
    # 本机 DNS 是 TUN 代理的假 DNS，这里固定成公网地址验证“子域命中 + 非私网”通过
    monkeypatch.setattr(rt.socket, "getaddrinfo", lambda host, port: [(2, 1, 6, "", ("93.184.216.34", 0))])
    assert rt.validate_url("https://www.scyx.gov.cn/a") == "https://www.scyx.gov.cn/a"

@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.1.2.3/",
        "http://192.168.0.10/",
        "http://169.254.1.1/",
        "http://[::1]/",
    ],
)
def test_private_ip_urls_rejected_even_if_in_allowlist(url, allowlist_file):
    with pytest.raises(ValueError, match="内网|保留|回环|白名单"):
        rt.validate_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://www.gov.cn/a",
        "https://www.gov.cn:8443/a",
        "https://user:pass@www.gov.cn/a",
        "https://www.gov.cn@127.0.0.1/a",
        "https:///no-host",
    ],
)
def test_non_http_or_credentialed_urls_rejected(url):
    with pytest.raises(ValueError):
        rt.normalize_url(url)


def test_response_over_2mb_rejected_by_stream(allowlist_file, monkeypatch):
    monkeypatch.setattr(rt, "validate_url", lambda url, **kwargs: url)

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/html"},
                              content=b"x" * (rt.MAX_RESPONSE_BYTES + 10))

    transport = httpx.MockTransport(handler)
    client = httpx.Client(transport=transport)
    with pytest.raises(ValueError, match="2MB"):
        rt.http_get("https://www.gov.cn/big", client=client)


def test_timeout_is_configured_to_30_seconds():
    assert rt.TIMEOUT_SECONDS == 30.0
    assert rt.MAX_RESPONSE_BYTES == 2 * 1024 * 1024


def test_ddg_html_parsing_and_redirect_unwrap():
    html_doc = (
        "<html><body>"
        '<div class="result results_links">'
        '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.scyx.gov.cn%2Fa.html&rut=x">'
        "越西县概况</a>"
        '<a class="result__snippet">幅员面积2256.47平方公里</a>'
        "</div>"
        '<div class="result result--ad"><a class="result__a" href="https://ad.example.com">广告</a></div>'
        "</body></html>"
    ).encode("utf-8")
    results = rt.parse_ddg_html(html_doc)
    assert len(results) == 1
    assert results[0]["url"] == "https://www.scyx.gov.cn/a.html"
    assert results[0]["title"] == "越西县概况"
    assert "2256.47" in results[0]["snippet"]


def test_parse_failure_returns_empty_list_not_exception():
    assert rt.parse_ddg_html(b"<not html") == []


def test_extract_main_text_drops_scripts_and_truncates():
    body = "<p>" + ("越西县地处凉山州北部，" * 2000) + "</p>"
    doc = f"""<html><head><title>越西县基本情况</title></head><body>
      <script>var secret='x';</script><nav>导航</nav>
      {body}
      <p>2026-06-01 发布，2025年统计公报。</p>
    </body></html>""".encode("utf-8")
    parsed = rt.extract_main_text(doc, "text/html; charset=utf-8")
    assert parsed["title"] == "越西县基本情况"
    assert "var secret" not in parsed["text"] and "导航" not in parsed["text"]
    assert len(parsed["text"]) <= rt.MAX_TEXT_CHARS
    assert "2025" in parsed["stat_years"]



def test_listing_page_without_body_is_flagged_thin(monkeypatch):
    """栏目/列表页（只有标题没有正文数据）必须带 warning，且不进入取证来源。"""
    doc = (
        "<html><head><title>统计公报</title></head><body>"
        '<div class="nav"><a href="/a">首页</a><a href="/b">公开</a></div>'
        '<div class="list"><p>2025年</p><p>2024年</p><p>2023年</p></div>'
        "</body></html>"
    ).encode("utf-8")
    parsed = rt.extract_main_text(doc, "text/html; charset=utf-8")
    assert parsed["content_chars"] < rt.MIN_CONTENT_CHARS

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=doc)

    monkeypatch.setattr(rt, "validate_url", lambda url, **kwargs: url)
    monkeypatch.setattr(rt, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    page = rt.fetch_url("https://www.gov.cn/list/")
    assert page["content_chars"] < rt.MIN_CONTENT_CHARS
    # 首页/栏目页（URL 以 / 结尾）应被标记为栏目页并提示进入具体条目页
    assert page.get("is_index_page") is True
    assert ("栏目页" in page["warning"]) and ("具体条目页" in page["warning"])


def test_execute_tool_wraps_errors_without_raising(monkeypatch):
    def boom(query, top_k=5):
        raise ValueError("域名不在白名单")

    # 直接替换 execute_tool 用到的实现表，避免 monkeypatch search_web 后被 TOOL_IMPL 旧引用绕过
    monkeypatch.setitem(rt.TOOL_IMPL, "search_web", boom)
    run = rt.execute_tool("search_web", {"query": "越西县 气候"})
    assert run.ok is False and "白名单" in run.error
    unknown = rt.execute_tool("os_system", {"cmd": "ls"})
    assert unknown.ok is False and "允许范围" in str(unknown.value)


# ---------------------------------------------------------------------------
# 公开来源：幂等 / 确认权限 / 列表筛选
# ---------------------------------------------------------------------------


@pytest.fixture()
def project(as_alice):
    response = as_alice.post(
        "/api/v1/projects",
        json={"name": "D19公开资料测试项目", "engineering_type": "river", "service_stage": "实施阶段"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _seed_source(as_alice, project_id, url="https://www.scyx.gov.cn/a.html", status=None):
    page = {
        "url": url,
        "title": "越西县基本情况",
        "text": "越西县地处凉山州北部，幅员面积2256.47平方公里，总人口40万。" * 3,
        "domain": "www.scyx.gov.cn",
        "stat_years": ["2026"],
        "sha256": "a" * 64,
    }
    db = SessionLocal()
    try:
        from uuid import UUID

        row = chapter_research.upsert_public_source(
            db, tenant_id=TENANT_DEMO, project_id=UUID(project_id), chapter_id=None, page=page
        )
        db.commit()
        return str(row.id)
    finally:
        db.close()


def test_public_source_upsert_is_idempotent(as_alice, project):
    first = _seed_source(as_alice, project)
    second = _seed_source(as_alice, project)
    assert first == second
    db = SessionLocal()
    try:
        # PG 测试库跨轮持久：必须限定本项目，否则把其他测试残留行也数进来
        from uuid import UUID

        rows = (
            db.query(PublicSource)
            .filter(PublicSource.project_id == UUID(project))
            .all()
        )
        assert len(rows) == 1
        assert rows[0].status == "candidate"
        assert rows[0].stat_year == "2026"
    finally:
        db.close()


def test_public_source_upsert_does_not_reset_confirmed(as_alice, project):
    sid = _seed_source(as_alice, project)
    assert as_alice.post(f"/api/v1/public-sources/{sid}/confirm", json={}).status_code == 200
    _seed_source(as_alice, project)  # 再次取证
    db = SessionLocal()
    try:
        from uuid import UUID

        row = db.query(PublicSource).filter(PublicSource.id == UUID(sid)).first()
        assert row.status == "confirmed"
    finally:
        db.close()


def test_public_source_confirm_requires_owner_and_reject_blocks(as_alice, as_bob, project):
    sid = _seed_source(as_alice, project)
    # bob 不是项目成员 → 403
    assert as_bob.post(f"/api/v1/public-sources/{sid}/confirm", json={}).status_code == 403
    listed = as_alice.get(f"/api/v1/projects/{project}/public-sources?status=candidate")
    assert listed.status_code == 200
    assert listed.json()["total"] >= 1 and listed.json()["counts"]["candidate"] >= 1
    assert as_alice.post(f"/api/v1/public-sources/{sid}/reject", json={"reason": "旧数据"}).status_code == 200
    again = as_alice.post(f"/api/v1/public-sources/{sid}/confirm", json={})
    assert again.status_code == 409
    confirmed = as_alice.get(f"/api/v1/projects/{project}/public-sources?status=confirmed")
    assert confirmed.json()["total"] == 0
    rejected = as_alice.get(f"/api/v1/projects/{project}/public-sources?status=rejected")
    assert rejected.json()["total"] == 1


def test_public_source_list_rejects_invalid_status(as_alice, project):
    response = as_alice.get(f"/api/v1/projects/{project}/public-sources?status=whatever")
    assert response.status_code == 422


# ---------------------------------------------------------------------------
# 生成接入：overview 触发 / 降级 / 无工具章节不受影响
# ---------------------------------------------------------------------------


class SectionStub:
    """整章 stub：返回合法的章节 JSON（不触发专业分节路径时使用）。"""

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, system, messages, max_tokens=2048, thinking=False, *, tools=None):
        self.calls.append({"system": system, "prompt": messages[0]["content"], "tools": tools})
        return LLMResult(text=json.dumps(self.payload, ensure_ascii=False), thinking="",
                         model="stub-model", input_tokens=100, output_tokens=200, raw={})


def _chapter_payload(requirement_id, text="拟按招标文件与已核实资料编制本章内容。"):
    return {
        "blocks": [
            {"id": "b1", "type": "heading", "level": 2, "text": "区域背景"},
            {"id": "b2", "type": "paragraph", "text": text},
        ],
        "claims": [],
        "open_questions": [],
        "requirement_responses": [
            {"requirement_id": requirement_id, "block_ids": ["b2"], "coverage": "partial", "note": ""}
        ],
    }


def test_overview_chapter_triggers_tool_research_path(as_alice, monkeypatch):
    created = as_alice.post("/api/v1/projects", json={
        "name": "D19概况触发测试", "engineering_type": "river", "service_stage": "实施阶段"})
    pid = created.json()["id"]
    rid = _req(pid, "提供工程概况说明", status="confirmed", category="service")
    cid = _chapter(pid, [rid], title="工程概况")

    research_calls = []

    def fake_research(db, project, chapter, *, client=None, as_of=None):
        research_calls.append(chapter.title)
        outcome = chapter_research.ResearchOutcome(triggered=True, ok=True)
        outcome.sources = [{
            "id": str(uuid4()), "url": "https://www.scyx.gov.cn/a.html", "domain": "www.scyx.gov.cn",
            "org": "越西县人民政府", "title": "越西县基本情况", "stat_year": "2026",
            "published_date": "2026-06-01", "excerpt": "幅员面积2256.47平方公里", "status": "candidate",
            "block_ids": [], "fetched_at": "2026-10-28T00:00:00+00:00",
        }]
        outcome.prompt_section = "【本章公开资料来源】略"
        return outcome

    monkeypatch.setattr(cg.settings, "research_enabled", True)
    monkeypatch.setattr(cg.settings, "professional_sectional_generation", False)
    monkeypatch.setattr(cg.chapter_research, "run_research", fake_research)
    stub = SectionStub(_chapter_payload(rid))
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)

    result = as_alice.post(f"/api/v1/chapters/{cid}/generate", json={})
    assert result.status_code == 200, result.text
    assert research_calls == ["工程概况"]
    # 仅有来源元数据、没有正文块时，不能误导写作模型认为该来源可引用。
    assert "公开资料取证结果：不可用" in stub.calls[0]["prompt"]
    snapshot = result.json()["revision"]["input_snapshot"]
    assert snapshot["research"]["triggered"] is True
    assert snapshot["research"]["ok"] is True
    assert result.json()["revision"]["content_json"]["public_sources"][0]["cited"] is False


def test_overview_degradation_marks_research_unavailable(as_alice, monkeypatch):
    created = as_alice.post("/api/v1/projects", json={
        "name": "D19概况降级测试", "engineering_type": "river", "service_stage": "实施阶段"})
    pid = created.json()["id"]
    rid = _req(pid, "提供工程概况说明", status="confirmed", category="service")
    cid = _chapter(pid, [rid], title="工程概况")

    def failing_research(db, project, chapter, *, client=None, as_of=None):
        outcome = chapter_research.ResearchOutcome(triggered=True, ok=False)
        outcome.stop_reason = "budget_exhausted"
        outcome.error = "RuntimeError: 域名不在白名单"
        outcome.tool_calls = [{"name": "search_web", "status": "error"}]
        return outcome

    monkeypatch.setattr(cg.settings, "research_enabled", True)
    monkeypatch.setattr(cg.settings, "professional_sectional_generation", False)
    monkeypatch.setattr(cg.chapter_research, "run_research", failing_research)
    stub = SectionStub(_chapter_payload(rid, "区域背景公开资料待补充，其余按招标文件。"))
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)

    result = as_alice.post(f"/api/v1/chapters/{cid}/generate", json={})
    assert result.status_code == 200, result.text
    codes = [issue["code"] for issue in result.json()["issues"]]
    assert "RESEARCH_UNAVAILABLE" in codes
    assert "公开资料取证结果：不可用" in stub.calls[0]["prompt"]
    snapshot = result.json()["revision"]["input_snapshot"]
    assert snapshot["research"]["ok"] is False


def test_non_overview_chapter_never_runs_research(as_alice, monkeypatch):
    created = as_alice.post("/api/v1/projects", json={
        "name": "D19非概况测试", "engineering_type": "river", "service_stage": "实施阶段"})
    pid = created.json()["id"]
    rid = _req(pid, "提供质量保证措施", status="confirmed", category="service")
    cid = _chapter(pid, [rid], title="质量保证措施")

    def must_not_run(*args, **kwargs):
        raise AssertionError("非工程概况章节不应触发公开资料取证")

    monkeypatch.setattr(cg.settings, "research_enabled", True)
    monkeypatch.setattr(cg.settings, "professional_sectional_generation", False)
    monkeypatch.setattr(cg.chapter_research, "run_research", must_not_run)
    stub = SectionStub(_chapter_payload(rid))
    monkeypatch.setattr(cg, "AnthropicCompatClient", lambda *a, **k: stub)

    result = as_alice.post(f"/api/v1/chapters/{cid}/generate", json={})
    assert result.status_code == 200, result.text
    assert "RESEARCH_UNAVAILABLE" not in [i["code"] for i in result.json()["issues"]]
    snapshot = result.json()["revision"]["input_snapshot"]
    assert snapshot["research"]["triggered"] is False


def test_public_alias_expands_to_evidence_blocks_and_keeps_alias():
    alias = {"public:abc": ["blk-1"]}
    data = {"claims": [{
        "id": "c1", "block_id": "b1", "quote": "幅员面积2256.47平方公里",
        "quote_type": "paraphrase", "claim_type": "project_fact",
        "source_ids": ["public:abc", "public:missing"],
    }]}
    count = cg._expand_public_aliases(data, alias)
    assert count == 1
    claim = data["claims"][0]
    assert claim["source_ids"] == ["blk-1"]
    assert claim["public_source_ids"] == ["public:abc"]


def test_tool_call_log_model_exists_and_writes():
    db = SessionLocal()
    try:
        row = rt.log_tool_call(
            db, tenant_id=TENANT_DEMO, name="fetch_url", input_summary='{"url":"https://www.gov.cn"}',
            status="error", result_bytes=0, elapsed_ms=12, error="域名不在白名单",
        )
        db.commit()
        assert row.id is not None
        assert db.query(ToolCallLog).filter(ToolCallLog.id == row.id).first().status == "error"
    finally:
        db.close()

def test_bing_rss_is_used_when_ddg_returns_nothing(monkeypatch):
    """DDG 限流（空结果）时必须自动退到 Bing RSS，不能直接报"没搜到"。"""
    rss = (
        "<?xml version=\"1.0\" encoding=\"utf-8\"?><rss version=\"2.0\"><channel>"
        "<item><title>越西县2023年统计公报</title><link>http://www.scyx.gov.cn/a.html</link>"
        "<description>年末总人口391318人</description></item></channel></rss>"
    ).encode("utf-8")

    def fake_http_get(url, **kwargs):
        if "duckduckgo" in url:
            return url, b"<html><body>no results</body></html>", "text/html"
        return url, rss, "text/xml; charset=utf-8"

    import app.services.research_tools as rt_mod
    monkeypatch.setattr(rt_mod, "http_get", fake_http_get)
    monkeypatch.setattr(rt_mod, "time", SimpleNamespace(sleep=lambda *_: None, monotonic=lambda: 0.0))
    rt_mod._search_cache.clear()
    results = rt_mod.search_web("越西县 2023年 统计公报", 3)
    assert results and results[0]["url"] == "http://www.scyx.gov.cn/a.html"
    assert results[0]["title"] == "越西县2023年统计公报"

def test_fetch_url_returns_same_domain_links(monkeypatch):
    """栏目页要能给出同域条目链接，模型才能从列表页跳到具体条目页。"""
    doc = (
        "<html><head><title>统计公报</title></head><body>"
        '<div><a href="/a/t20240101_1.html">越西县2023年国民经济和社会发展统计公报</a>'
        '<a href="https://other.example.com/x">外站链接</a>'
        '<a href="#top">回到顶部</a></div>'
        "</body></html>"
    ).encode("utf-8")

    def handler(request):
        return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, content=doc)

    monkeypatch.setattr(rt, "validate_url", lambda url, **kwargs: url)
    monkeypatch.setattr(rt, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handler)))
    page = rt.fetch_url("https://www.gov.cn/list/")
    urls = [item["url"] for item in page["links"]]
    assert "https://www.gov.cn/a/t20240101_1.html" in urls
    assert all("other.example.com" not in u for u in urls)
    assert all(u.startswith("http") for u in urls)


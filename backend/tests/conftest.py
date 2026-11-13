"""测试环境：独立 SQLite 文件（每个测试会话一个），验证持久化与隔离。

必须在导入 app 模块之前设置 BIDPOC_DATABASE_URL。
"""
import os
import tempfile
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="bidpoc-tests-"))
# 默认 SQLite；显式设置 BIDPOC_DATABASE_URL 时按该库跑（双库验收用 PostgreSQL）
os.environ.setdefault("BIDPOC_DATABASE_URL", f"sqlite:///{(_TMP / 'poc.db').as_posix()}")
# D10：测试导出的 DOCX 落在本会话临时目录，不污染 backend/var/exports
os.environ.setdefault("BIDPOC_EXPORT_DIR", (_TMP / "exports").as_posix())
# D15：默认关闭 LLM 结构辅助提取，避免旧测试意外访问真实网关；
# 需要验证 fallback 的测试用 monkeypatch 打开 tender_structure._llm_fallback_enabled
os.environ.setdefault("BIDPOC_LLM_STRUCTURE_FALLBACK", "0")
# D16：子大纲默认只走规则骨架，避免旧测试的 stub 序列被额外 LLM 调用打乱；
# 需要验证 LLM 增强的测试显式传 use_llm=True 并 monkeypatch 客户端。
os.environ.setdefault("BIDPOC_SUB_OUTLINE_LLM", "0")
# 旧的单次模型stub保持原调用数；方法卡前向测试显式开启专业路径。
os.environ.setdefault("BIDPOC_PROFESSIONAL_SECTIONAL_GENERATION", "0")
# D19：公开资料取证默认关闭，避免旧测试真连网关/外网；D19 测试显式打开并 stub 工具。
os.environ.setdefault("BIDPOC_RESEARCH_ENABLED", "0")
os.environ.setdefault("BIDPOC_STANDARDS_LOOKUP_ENABLED", "0")
# D28：防御性表述自动重写默认关闭，保持历史测试对替换后文本的断言；D28 测试显式开启。
os.environ.setdefault("BIDPOC_STYLE_DEFENSIVE_REWRITE", "0")
# D51: legacy single-response model stubs do not contain an audit response.
# Evidence-audit unit tests call the real audit directly; real generation runs
# keep this enabled. This prevents accidental extra network calls in old tests.
os.environ.setdefault("BIDPOC_GENERATION_EVIDENCE_REVIEW", "0")
# 模型协议固定为 anthropic：本地 .env 可能切到 openai（DeepSeek 官方），
# 而历史测试的 stub 序列与"网络错误不重试"等契约均按 Anthropic 路径编写。
os.environ.setdefault("BIDPOC_LLM_PROVIDER", "anthropic")
os.environ.setdefault("BIDPOC_LLM_MODEL", "deepseek-v4.1-flash")

# 防呆：PostgreSQL 测试必须使用独立测试库（库名以 _test 结尾），避免污染开发/演示库
_url = os.environ.get("BIDPOC_DATABASE_URL", "")
if _url.startswith("postgresql") and not _url.split("?")[0].rstrip("/").endswith("_test"):
    raise RuntimeError(
        "BIDPOC_DATABASE_URL 指向非 *_test 库，拒绝运行测试以免污染开发数据。"
        "请使用 bid_poc_test（例：postgresql+psycopg://bid_poc:...@localhost:15432/bid_poc_test）"
    )


import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.main import create_app  # noqa: E402


@pytest.fixture(scope="session")
def app():
    return create_app()


@pytest.fixture()
def client(app):
    # with 语句触发 lifespan（init_db + seed）
    with TestClient(app) as c:
        yield c


def _as(app, account: str):
    c = TestClient(app)
    c.headers.update({"X-POC-User": account})
    return c


@pytest.fixture()
def as_alice(app):
    with _as(app, "alice") as c:
        yield c


@pytest.fixture()
def as_bob(app):
    with _as(app, "bob") as c:
        yield c


@pytest.fixture()
def as_carol(app):
    with _as(app, "carol") as c:
        yield c

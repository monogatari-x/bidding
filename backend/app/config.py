"""POC 配置。所有值可用环境变量覆盖；密钥只允许经环境/.env 注入，不落库不进日志。"""
from pathlib import Path

from pydantic_settings import BaseSettings

_ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


class Settings(BaseSettings):
    app_name: str = "water-bid-poc"
    # D1 默认 SQLite 便于零依赖启动；compose 拉起后改为：
    # postgresql+psycopg://bid_poc:bid_poc_dev@localhost:54329/bid_poc
    database_url: str = "sqlite:///./var/poc.db"
    # POC 认证桩：以 X-POC-User 头携带账号。D2+ 换正式会话/OIDC，禁止用于生产。
    poc_auth_header: str = "x-poc-user"
    auth_mode: str = "poc"  # production explicitly selects workbench; no fallback on failure
    workbench_identity_url: str = "http://127.0.0.1:8081/api/v1/auths/"
    workbench_tenant_id: str = ""
    workbench_tenant_name: str = "设计院"
    # D10：Word 导出产物目录；默认 backend/var/exports，可用 BIDPOC_EXPORT_DIR 覆盖（测试用临时目录）
    export_dir: str = ""

    # ---- 模型网关 ----
    # provider: anthropic（默认，公司 llm-transfer 网关）| openai（OpenAI 兼容，如 DeepSeek 官方）
    llm_provider: str = "anthropic"
    llm_base_url: str = ""  # anthropic 例：https://llm-transfer.../compute-api/anthropic；openai 例：https://api.deepseek.com
    llm_api_key: str = ""   # 只从环境/.env 读取，绝不写入代码、日志、响应
    llm_model: str = "deepseek-v4.1-flash"
    # Authoring/planning/review must explicitly choose a quality model. No alias fallback.
    llm_quality_model: str = "deepseek-v4-pro"
    llm_quality_expected_model: str = "deepseek-v4-pro"
    llm_quality_timeout_seconds: float = 300.0
    llm_timeout_seconds: float = 120.0
    # D15：规则法结构提取不完整时是否调用 LLM 辅助；测试环境设为 0 关闭真实网关调用
    llm_structure_fallback: bool = True
    # D16：子大纲是否追加一次轻量 LLM 增强；规则骨架始终生效。测试环境设为 0 避免额外网关调用。
    sub_outline_llm: bool = True
    # 核心方案默认消费专业方法卡；非核心章节保持原路径。
    professional_sectional_generation: bool = True
    # 文风由Skill约束，lint默认只报告；不得靠后处理删掉必要技术条件。
    style_defensive_rewrite: bool = False
    # Optional Skill evidence audit; offline tests explicitly disable this extra
    # model round, while its dedicated tests and real runs exercise the path.
    generation_evidence_review: bool = True

    # ---- D 包：常驻 GPU 解析服务（ocr-worker）----
    # 为空 = 完全走原有 subprocess 路径（生产行为与接入前一致）；设置后 OCR 走 worker。
    ocr_worker_url: str = ""          # 例：http://127.0.0.1:8100（同机内网回环）
    ocr_worker_token: str = ""        # worker 侧 Bearer 令牌（与 worker OCR_WORKER_TOKEN 一致）
    ocr_worker_mode: str = "structured"  # structured=PP-StructureV3 结构化；basic=纯文字
    ocr_worker_timeout_seconds: float = 900.0  # 整任务预算（含排队），与旧 900s 对齐

    # ---- D19：工程概况公开资料取证（只读检索工具）----
    # 总开关：关闭后工程概况章节退化为无工具路径（不联网）
    research_enabled: bool = True
    # 每次生成允许的执行工具调用次数上限（预算）
    research_tool_budget: int = 12
    # 工具循环最大轮数
    research_max_rounds: int = 8
    research_cache_minutes: int = 60
    # 外部网页访问代理；设为 off/direct 则直连（内网调试用）
    research_proxy: str = "http://192.168.1.10:8886"

    model_config = {"env_prefix": "BIDPOC_", "env_file": _ENV_FILE, "extra": "ignore"}


settings = Settings()

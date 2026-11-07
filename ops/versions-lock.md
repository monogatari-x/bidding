# POC 版本锁定（D1 基线）

日期：2026-10-22。锁定原则：运行环境、直接依赖、容器镜像全部记录版本；不使用 latest；升级需重跑相关验收。

## 运行环境（本机实测）

| 项 | 版本 |
|---|---|
| Windows | 11（开发机） |
| Python | 3.12.10 |
| Node | v24.18.1（前端 D2+ 使用） |
| Docker | 29.6.2 / Compose v5.3.1 |

## 后端直接依赖（冻结于 backend/requirements.lock.txt，40 项）

| 包 | 版本 |
|---|---|
| fastapi | 0.159.1 |
| uvicorn | 0.54.0 |
| SQLAlchemy | 2.1.6 |
| pydantic | 2.14.1 |
| pydantic-settings | 2.16.1 |
| psycopg / psycopg-binary | 3.3.6 |
| pytest | 9.1.1 |
| httpx | 0.28.1 |
| pypdf | 6.21.2（D2：PDF 文字层解析） |
| python-multipart | 0.0.32（D2：文件上传） |
| reportlab | 5.1.0（仅测试：合成 PDF） |
| python-docx | 1.2.0（D10：Word 模板与 DOCX 导出） |
| lxml | 6.1.3（python-docx 依赖） |

安装方式：`python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.in.txt`，随后 `pip freeze > requirements.lock.txt`。

## 容器镜像（ops/docker-compose.dev.yml，2026-10-22 晚已拉起）

| 服务 | 镜像 | 状态 |
|---|---|---|
| PostgreSQL | postgres:16-alpine | ✅ healthy（宿主端口 15432；54316-54415 在 Windows 保留端口段，54329 不可用） |
| Valkey | valkey/valkey:8-alpine | ✅ healthy（宿主端口 6379） |

## 前端依赖（frontend/package.json，2026-10-22 冻结）

| 包 | 版本 |
|---|---|
| vue | 3.5.44 |
| vue-router | 4.6.4 |
| pinia | 3.0.4 |
| vite | 7.3.7 |
| @vitejs/plugin-vue | 6.0.10 |

构建目标 `chrome109`（Win7 最后一代 Chromium 兼容基线）。registry：npmmirror。

## 模型网关（2026-10-22 用户提供并实测）

| 项 | 值 |
|---|---|
| 端点 | https://llm-transfer.dev.aishangxue.site:60443/compute-api/anthropic（Anthropic 协议） |
| 模型 | deepseek-v4.1-flash |
| Key | 存 backend/.env（BIDPOC_LLM_API_KEY，已 gitignore，不入库不入日志） |
| 冒烟 | scripts/llm_smoke.py → LLM_SMOKE_OK（in=46/out=32 tokens；注意：思考型模型 thinking 计入输出 token，max_tokens 需给足） |

## 尚未引入（按任务书日程）

| 项 | 计划引入日 |
|---|---|
| Alembic 迁移 | D3（解析链路扩展时） |
| ~~解析器~~ | ✅ D2 已冻结主链路：pypdf 文字层 + PaddleOCR 扫描页（见 docs/2026-10-23-POC-D02收官-解析器对照与主链路ADR.md） |
| Celery + Valkey 客户端 | D3（要求抽取任务化时） |
| LibreOffice 渲染镜像 | D8（本机未装 soffice） |
| 模型 SDK（任务化调用与 UsageEvent 落库） | D5（网关客户端 app/llm.py 已就绪） |

## 解析器专用环境（backend/.venv-parsers，2026-10-23 冻结）

| 包 | 版本 | 用途 |
|---|---|---|
| paddleocr | 3.7.0 | 主链路-扫描页 OCR（enable_mkldnn=False 规避 paddle 3.4 bug） |
| paddlepaddle | 3.4.0 | CPU 运行时（官方源安装） |
| docling | 2.141.0 | 对照组（不进主链路） |
| sentence-transformers | （随装） | 本地 embedding 服务（bge-small-zh-v1.5@hf-mirror） |
| pypdf / reportlab | 6.21.2 / 5.1.0 | 与主环境一致 |

## RAGFlow 栈（对照环境，非主链路）

v0.27.2 全栈（ragflow/infinity/mysql/silo/valkey 五容器）+ 本地 embedding 服务（backend/embedding_server.py，端口 8111）。已验证 DeepDoc 全链路与质量（S1 覆盖 95.9%+扫描页编号），因 CPU 耗时（100 分钟/118 页）与 v0.27.2 REST bug 定位为对照/备用；处置：tender2 解析完成后 `docker compose down`（数据卷保留）。

## 说明

- SQLite 仅用于 D1 零依赖启动与单元测试（已开启 `PRAGMA foreign_keys=ON`）；连 PostgreSQL 用环境变量 `BIDPOC_DATABASE_URL=postgresql+psycopg://bid_poc:bid_poc_dev@localhost:54329/bid_poc`。
- 本文件随每个工作日更新；升级任何锁定版本须在当日交底中记录原因与回归结果。

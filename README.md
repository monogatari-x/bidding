# 技术标书生成平台（water-bid-poc / techbid）

面向水利设计院投标业务的**技术标书 AI 辅助生成平台**：从上传招标文件开始，一站式完成文件解析（含扫描件 OCR）、投标要求与项目事实抽取、响应目录生成、章节正文起草、人员与业绩资料组织，最终产出可直接编辑交付的响应文件 Word（资格性响应册 / 其他响应册 / 最终报价表）。

- 后端：Python 3.12 · FastAPI · SQLAlchemy（PostgreSQL 16 / 零依赖时可退化为 SQLite）
- 前端：Vue 3 · Vite 7（构建目标 chrome109，兼容 Win7 末代 Chromium）
- 模型：DeepSeek 官方 API（OpenAI 兼容协议），亦支持公司 llm-transfer 网关（Anthropic 协议）
- OCR：常驻 GPU 解析服务（PP-StructureV3），异步作业 + 按页检查点 + 内容寻址缓存
- 质量：约 880 个 pytest 用例全量回归作为发布门槛；生成结果带逐块来源引用与数值校验

> 本仓库为公司内部项目。`docs/`（设计/交底/运维手册）、`workbench/`（个人工作台，含客户资料）等目录已在 `.gitignore` 中排除，**不随本仓库分发**，需要时向维护人索取（见文末「内部文档索引」）。

---

## 目录

1. [平台能力总览](#1-平台能力总览)
2. [总体架构](#2-总体架构)
3. [仓库结构](#3-仓库结构)
4. [环境要求](#4-环境要求)
5. [快速开始（本地开发）](#5-快速开始本地开发)
6. [配置参考（环境变量）](#6-配置参考环境变量)
7. [模型接入与档位（★易踩坑）](#7-模型接入与档位易踩坑)
8. [测试](#8-测试)
9. [前端生产构建（★必读）](#9-前端生产构建必读)
10. [生产部署拓扑](#10-生产部署拓扑)
11. [发布与回退流程](#11-发布与回退流程)
12. [日常运维](#12-日常运维)
13. [常见问题排查](#13-常见问题排查)
14. [安全红线](#14-安全红线)
15. [内部文档索引](#15-内部文档索引)

---

## 1. 平台能力总览

| 阶段 | 能力 | 说明 |
| --- | --- | --- |
| 资料与解析 | 上传招标 Word/PDF → 结构化解析 | 原生 PDF 走文字层（pypdf），扫描件走 OCR worker（PP-StructureV3），解析结果落 `source_blocks`，表格按行列展开 |
| 要求与事实 | 抽取资格条件、评分办法、项目事实 | 人工核对确认后才进入后续环节；补遗版本可覆盖原文 |
| 目录与响应 | 按评分项生成响应目录 | 要求按标题/用途/语义分配到应响应章节（同一要求可关联多章），确认目录后才可生成正文 |
| 章节编写 | 按目录批量/单章生成技术正文 | 总体方案、质量安全、进度、团队、履约等章节由 DeepSeek 起草；受专业能力包（Skill）约束；支持父版本修订、定向修复、数值与引用逐块校验 |
| 公开取证 | 工程概况区域背景联网检索（D19） | 白名单域内政府站点只读抓取，证据可确认/撤销，带截止时点（不超过投标截止日） |
| 规范查询 | 院内规范库条文检索 | 项目级搜索与原文读取 API；结果为 candidate，现行/废止状态需人工核对 |
| 人员与业绩 | 专家人员库、项目名单、证明材料 | 真实人员/证书/业绩由人确认，模型不编造；同一人只能占一个岗位 |
| 审查与导出 | 逐条响应、偏离表、双册 Word | 按招标原模板组装资格册/其他册/最终报价表；证明 PDF 以页插入；中文字体降级兜底 |
| 审计 | 全程留痕 | 章节版本、生成任务、工具调用、审计事件落库，可追溯 |

核心纪律：**模型起草，程序校验，人来批准**。生成任务成功 ≠ 投标成果合格；所有章节默认 `draft / needs_check`，需专业人员复核。

## 2. 总体架构

```mermaid
flowchart LR
  subgraph 用户侧
    U[浏览器] -->|"nginx 子路径 /apps/techbid/"| FE[前端 dist\nVue3 + Vite]
  end
  FE -->|"/api/v1"| BE[bidpoc-app\nFastAPI :8901]
  subgraph 外部服务
    LLM[DeepSeek 官方 API\n或公司 llm-transfer 网关]
    OCR[ocr-worker\nPP-StructureV3 :8100]
    STD[院内规范查询服务]
    WB[OpenWebUI 工作台\n登录/身份 :8081]
    EXP[经验库 bridge :8912]
  end
  BE --> LLM
  BE --> OCR
  BE --> STD
  BE -->|workbench 认证| WB
  BE -.->|可选| EXP
  BE --> PG[(bidpoc-pg\nPostgreSQL 16)]
```

关键设计点：

- **两套模型链**：业务抽取链（要求/事实抽取、结构 fallback）与质量链（章节起草、审读、修复）分离配置，详见[第 7 节](#7-模型接入与档位易踩坑)。
- **专业能力包（Skill）**：专业约束（文风、方法、合同边界、规范核验规则）以版本化 YAML 包形式管理（`backend/skills/`、`backend/skill_candidates/`），发布走独立流程并以运行时加载 hash 为准。
- **解析可选升级**：`BIDPOC_OCR_WORKER_URL` 为空时完全走原有 subprocess 路径；设置后扫描件解析走常驻 GPU worker。
- **多租户**：数据按 `tenant_id` 隔离；POC 阶段用 `X-POC-User` 头认证桩，生产用工作台（OpenWebUI）会话认证。

## 3. 仓库结构

```
bidding/
├── backend/                  # FastAPI 后端
│   ├── app/
│   │   ├── main.py           # 应用入口（lifespan 建表/种子/任务恢复）
│   │   ├── config.py         # pydantic-settings，全部 BIDPOC_ 前缀环境变量
│   │   ├── llm.py            # 模型网关客户端 + 回显名校验（_verified_model）
│   │   ├── auth.py           # POC 认证桩；workbench_auth.py 对接 OpenWebUI 会话
│   │   ├── models.py         # SQLAlchemy 模型（chapters/chapter_revisions/...）
│   │   ├── routers/          # REST 接口（projects/documents/chapters/exports/...）
│   │   └── services/         # 业务服务（60+ 模块）
│   │       ├── chapter_generation.py / section_generation.py   # 章节生成主链
│   │       ├── chapter_research.py / research_tools.py         # D19 公开取证
│   │       ├── outline_plan.py / blueprint.py                  # 目录与蓝图
│   │       ├── proposal_requirements.py / proposal_acceptance.py # 要求路由与合同控制
│   │       ├── proposed_schedule.py                            # 拟定进度表校验
│   │       ├── response_package.py / response_word.py / docx_export.py # 响应文件与 Word
│   │       ├── personnel.py / resource_context.py              # 人员库与资源上下文
│   │       ├── standards_gateway.py / standards_tools.py       # 院内规范查询
│   │       └── skills.py / method_assets.py                    # 专业能力包管理
│   ├── skills/               # 当前默认能力包（water_design_v1）
│   ├── skill_candidates/     # 历次候选包（按发布批次归档，不删除）
│   ├── scripts/skill_quality/ # 发布/验收/巡检脚本（部分含写操作，先读说明）
│   ├── templates/ assets/    # Word 模板与静态资源
│   └── tests/                # pytest 全量回归（880+ 用例）
├── frontend/                 # Vue 3 + Vite 前端
│   ├── src/pages/            # P02资料与解析 → P09人员库 分步页面
│   └── vite.config.js        # ★base 受 BIDPOC_BASE_URL 控制，见第 9 节
├── ocr-worker/               # 常驻 GPU 文档解析服务（独立 README）
├── integrations/
│   ├── portal/               # OpenWebUI 门户 overlay（内部系统入口，Svelte）
│   └── openwebui/            # 工作台工具安装/经验库 bridge 脚本
├── ops/
│   ├── docker-compose.dev.yml # 本地 PostgreSQL 16 + Valkey 8
│   ├── research_allowlist.txt # 公开取证域名白名单（生产只读挂载，5 秒热加载）
│   └── versions-lock.md       # 版本锁定纪律：运行环境/依赖/镜像全记录，禁 latest
├── workbench/                # 个人工作台（gitignore，9.5GB，含客户资料，不入库）
├── docs/                     # 设计/交底/运维文档（gitignore，仅本地，见第 15 节）
├── var/                      # 本地运行时数据（gitignore）
└── demo-start.ps1            # Windows 一键演示启动脚本
```

## 4. 环境要求

| 项 | 要求 | 实测版本 |
| --- | --- | --- |
| 操作系统（开发） | Windows 10/11（脚本为 PowerShell；Linux/macOS 亦可跑后端与前端） | Windows 11 |
| Python | 3.12 | 3.12.10 |
| Node.js | ≥22.12（满足 Vite 7） | v24.18.1 |
| Docker | 用于本地 PostgreSQL/Valkey（可选，SQLite 零依赖启动） | 29.6.2 / Compose v5.3.1 |
| 模型 API | DeepSeek 官方（`https://api.deepseek.com`，OpenAI 兼容）或公司网关 | — |
| GPU（可选） | 仅 ocr-worker 需要（如 NVIDIA L40）；本地开发/测试无需 GPU | — |

版本锁定纪律见 `ops/versions-lock.md`：不使用 latest 镜像，升级依赖需重跑相关验收。

## 5. 快速开始（本地开发）

### 5.1 后端

```powershell
# 1) 建虚拟环境并安装依赖（仓库根目录执行）
py -3.12 -m venv backend\.venv
.\backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.lock.txt

# 2)（可选）拉起本地 PostgreSQL + Valkey
docker compose -f ops\docker-compose.dev.yml up -d
#   连接串：postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc

# 3) 启动（默认 SQLite 零依赖；用 PG 时先设 BIDPOC_DATABASE_URL）
cd backend
$env:BIDPOC_DATABASE_URL = "postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc"   # 或跳过用 SQLite
$env:BIDPOC_AUTH_MODE     = "poc"
$env:BIDPOC_LLM_API_KEY   = ""    # 本地测试不调真实网关
$env:BIDPOC_LLM_BASE_URL  = ""
$env:BIDPOC_RESEARCH_ENABLED = "false"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8901
```

- 健康检查：`http://127.0.0.1:8901/healthz` 应返回 `{"status":"ok",...}`。
- 首次启动自动建表并播种 POC 账号（`alice` 等，见 `backend/app/seed.py`）；POC 认证以请求头 `X-POC-User: alice` 携带账号，**禁止用于生产**。
- 密钥只经环境变量或 `backend/.env` 注入（已 gitignore），绝不写进代码、日志或响应。

### 5.2 前端

```powershell
cd frontend
npm ci
npm run dev        # http://127.0.0.1:5173 ，/api 与 /healthz 自动代理到 8901
```

### 5.3 一键演示（Windows）

```powershell
powershell -ExecutionPolicy Bypass -File demo-start.ps1
```

现场演示脚本：清除代理环境变量（`BIDPOC_RESEARCH_PROXY=direct`）、启动基础容器与 8901/5173、分项探测并如实汇报各服务状态。可重复执行、不杀他人进程。

### 5.4 ocr-worker（可选，无需 GPU 即可开发）

```bash
cd ocr-worker
python -m pytest tests/ -q     # 约 29 个用例，FakeEngine 驱动，无需 paddle/GPU
```

服务端构建、队列、缓存与恢复机制见 `ocr-worker/README.md`。

## 6. 配置参考（环境变量）

全部配置集中在 `backend/app/config.py`，环境变量加 `BIDPOC_` 前缀覆盖，或写入 `backend/.env`。

### 基础

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BIDPOC_DATABASE_URL` | `sqlite:///./var/poc.db` | 生产为 PostgreSQL（psycopg 驱动） |
| `BIDPOC_AUTH_MODE` | `poc` | `poc`＝X-POC-User 头；生产必须 `workbench`，失败不回退 |
| `BIDPOC_WORKBENCH_IDENTITY_URL` | `http://127.0.0.1:8081/api/v1/auths/` | 工作台会话校验地址（OpenWebUI） |
| `BIDPOC_WORKBENCH_TENANT_ID` | 空 | 生产租户 |
| `BIDPOC_EXPORT_DIR` | 空（`backend/var/exports`） | Word 导出产物目录；**生产必须挂载持久化** |

### 模型

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BIDPOC_LLM_PROVIDER` | `anthropic` | `openai`（DeepSeek 官方）或 `anthropic`（公司网关） |
| `BIDPOC_LLM_BASE_URL` | 空 | 如 `https://api.deepseek.com` |
| `BIDPOC_LLM_API_KEY` | 空 | 只从环境/.env 读取 |
| `BIDPOC_LLM_MODEL` | — | 业务抽取链模型（生产用 `deepseek-chat` 别名） |
| `BIDPOC_LLM_QUALITY_MODEL` | `deepseek-v4-pro` | 质量链模型，**必须等于网关回显名**（见第 7 节） |
| `BIDPOC_LLM_QUALITY_EXPECTED_MODEL` | `deepseek-v4-pro` | 与上者必须同值，否则结果被丢弃 |
| `BIDPOC_LLM_TIMEOUT_SECONDS` / `..._QUALITY_TIMEOUT_SECONDS` | 120 / 300 | 超时秒数 |
| `BIDPOC_LLM_STRUCTURE_FALLBACK` | true | 规则法结构提取不完整时是否调 LLM 辅助（测试关掉） |
| `BIDPOC_SUB_OUTLINE_LLM` | true | 子大纲是否追加轻量 LLM 增强 |

### OCR（D 包）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BIDPOC_OCR_WORKER_URL` | 空 | 空＝完全走原 subprocess 路径；如 `http://127.0.0.1:8100` |
| `BIDPOC_OCR_WORKER_TOKEN` | 空 | 与 worker 侧 `OCR_WORKER_TOKEN` 一致的 Bearer 令牌 |
| `BIDPOC_OCR_WORKER_MODE` | `structured` | `structured`＝PP-StructureV3；`basic`＝纯文字 |
| `BIDPOC_OCR_WORKER_TIMEOUT_SECONDS` | 900 | 整任务预算（含排队） |

### 公开取证（D19）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `BIDPOC_RESEARCH_ENABLED` | true | 关闭后工程概况退化为无工具路径（不联网） |
| `BIDPOC_RESEARCH_TOOL_BUDGET` | 12 | 每次生成允许的工具调用次数上限 |
| `BIDPOC_RESEARCH_MAX_ROUNDS` | 8 | 工具循环最大轮数 |
| `BIDPOC_RESEARCH_CACHE_MINUTES` | 60 | 检索结果复用窗口 |
| `BIDPOC_RESEARCH_PROXY` | 内网代理 | 外网访问代理；`off`/`direct`＝直连 |
| （白名单文件） | `ops/research_allowlist.txt` | 只读挂载到容器 `/app/ops`，**5 秒热加载**；空白名单＝所有 fetch_url 被拒 |

## 7. 模型接入与档位（★易踩坑）

两条链路，**别混**：

| 链路 | 用途 | 配置 | 校验方式 |
| --- | --- | --- | --- |
| 业务抽取链 | 要求/事实抽取、结构 fallback、子大纲增强 | `BIDPOC_LLM_MODEL` | 别名解析（如 `deepseek-chat`），**无**回显名强校验 |
| 质量链 | 章节起草、审读、修复、取证检索 | `BIDPOC_LLM_QUALITY_MODEL` + `BIDPOC_LLM_QUALITY_EXPECTED_MODEL` | `llm.py` 逐次比对网关**回显的模型名**，不一致即判 `LLM_MODEL_MISMATCH` 丢弃结果 |

**模型名陷阱（真实踩过）**：DeepSeek 官方网关真实模型 id 只有 `deepseek-flash`（=V4.1-Flash）与 `deepseek-v4-pro`；**不存在** `deepseek-v4.1-flash`，写它＝全链路 `model_not_found`。切档时 QUALITY 两行必须**同值且等于网关回显名**。生产当前档位：质量链 `deepseek-flash`（节约额度），业务抽取链 `deepseek-chat`。

Docker 部署注意：`--env-file` 的变更在**容器创建时**固化，改 `.env` 后必须**重建容器**，`docker restart` 不生效。

## 8. 测试

```powershell
cd backend
# 干净环境（不碰真实网关/生产配置）
Remove-Item Env:\BIDPOC_DATABASE_URL, Env:\BIDPOC_EXPORT_DIR -ErrorAction SilentlyContinue
$env:BIDPOC_LLM_API_KEY = ""; $env:BIDPOC_LLM_BASE_URL = ""
.\.venv\Scripts\python.exe -m pytest -q -p no:cacheprovider
```

- 全量约 **880+ 用例**（2026-12-02 收集 883 个），含解析、抽取、目录、生成、修复、取证、人员、响应文件、导出、权限等；默认走临时 SQLite 与模拟模型回包，不产生真实 API 费用。
- 针对单模块：`pytest tests/test_d19_research.py tests/test_d21_review_fixes.py -q` 之类按文件跑。
- **全量通过是发布门槛**；历史基线：843 passed（2026-11-13 批次）。
- ocr-worker 独立测试见其 README（无需 GPU）。

## 9. 前端生产构建（★必读）

生产部署在 nginx 子路径 `/apps/techbid/` 下，而 `vite.config.js` 的 `base` 默认 `/`。**必须带环境变量构建**：

```powershell
cd frontend
npm ci
$env:BIDPOC_BASE_URL = "/apps/techbid/"
npm run build          # 产物 frontend/dist
Remove-Item Env:\BIDPOC_BASE_URL -ErrorAction SilentlyContinue
```

两个真实踩过的坑：

1. **漏设 `BIDPOC_BASE_URL`** → index.html 引用 `/assets/...`（根绝对路径）→ 门户子路径下 JS/CSS 全 404 → **白屏**。构建后检查 `dist/index.html` 引用应为 `/apps/techbid/assets/...`。验收不能只对 index hash——hash 一样但资产路径错照样白屏，要在浏览器实际经门户路径加载一次。
2. **别在 Git Bash 设该变量**：MSYS 会把 `/apps/techbid/` 改写成 Git 安装盘路径。用 **PowerShell** `$env:` 设置。

本地开发不需要该变量（vite dev server 用 `/`，API 走代理）。

## 10. 生产部署拓扑

生产运行在客户内网 Linux 服务器（Docker + nginx），由公司工作台门户统一入口。详细主机信息、凭据与访问方式见内部手册《客户服务器部署信息与访问手册》（仅本地 docs/，含敏感信息不入库）。

| 组件 | 形态 | 说明 |
| --- | --- | --- |
| 前端静态 | nginx 站点 `/apps/techbid/` | 产物目录由站点配置指向；入口与静态资源属主按站点要求（如 `www:www` / 644） |
| 后端 | 容器 `bidpoc-app`（host 网络，回环 8901） | `--env-file` 注入配置；挂载见下表 |
| 数据库 | 容器 `bidpoc-pg`（PostgreSQL 16，库 `bid_poc`） | 备份需库 + 资料目录两者可恢复 |
| OCR | 容器 `ocr-worker`（GPU，:8100） | 扫描件解析；`/readyz` 就绪门控 |
| 工作台 | `workbench-openwebui` | 登录/身份/门户入口 |
| 经验库 | `techbid-experience-bridge`（:8912） | 工作台经验库对接，可选 |

**`bidpoc-app` 容器三个关键挂载（重建时一个都不能丢）**：

```text
-v <宿主>/apps/techbid/backend:/app/backend                    # 源码挂载（改 .py 后重启容器即生效）
-v <宿主>/apps/techbid/ops:/app/ops:ro                         # 取证白名单（只读，热加载）
-v <宿主>/apps/techbid/var:/home/zk/apps/techbid/var           # 导出文件持久化（防重建丢失）
```

历史教训：白名单没挂载 → 容器内 `/app/ops` 为空 → 所有 `fetch_url` 100% 被拒；导出目录没挂载 → 容器重建导出文件全丢。

## 11. 发布与回退流程

完整流程见内部手册《技术标平台维护与继续开发手册》（本地 docs/）。要点摘要：

1. **准备**：从已核对的线上版本做改动；本地/测试全量回归通过；给本次发布唯一版本号（如 `20261201-example-r1`），列清每个文件的旧/新 SHA-256。
2. **放行**：生产任何写操作（上传、覆盖、停容器、SQL、备份外的删除）先向负责人说清**改什么/影响谁/怎么回退**，明确获准后才执行。
3. **窗口**：确认无人在上传/生成（`processing_tasks`、`chapter_generation_jobs` 待处理数为 0）。
4. **执行**（按改动范围）：
   - 只改 Python：上传到发布暂存目录 → 核对暂存文件 hash → 备份线上旧文件 → `docker stop bidpoc-app` → 覆盖 → `docker start`；
   - 只改前端：上传 `dist`（带 `BIDPOC_BASE_URL` 构建）→ 先放新 `assets/`，最后换 `index.html`（旧资源保留供回退）；
   - 改依赖/环境变量/库表：单独立项——env 变更需**重建容器**；库表变更先备份目标表、迁移可重跑。
5. **验证**：`/healthz`（直连与经 nginx 两处）、容器内实际文件 hash、nginx 实际返回的 index hash、Skill 运行时加载版本与内容 hash、员工账号实际走一遍功能。
6. **回退**：从备份目录恢复旧文件再启容器；前端先恢复静态资源再恢复入口；库表按批准的回退方案处理。

历史发布脚本在 `backend/scripts/skill_quality/`（部分固定了日期/版本，仅作流程参考；有些脚本无 `--apply` 也会写暂存，先读说明）。

## 12. 日常运维

### 只读巡检（随时可做）

```bash
docker ps --format '{{.Names}} {{.Status}}' --filter name=bidpoc --filter name=ocr-worker
curl -fsS http://127.0.0.1:8901/healthz                       # 直连后端
curl -fsS -H 'Host: <门户域名>' http://127.0.0.1/apps/techbid/healthz   # 经 nginx
docker logs --since 10m --tail 80 bidpoc-app
# 待处理任务数（发布前必查应为 0）：
docker exec bidpoc-pg psql -X -qAt -U bid_poc -d bid_poc -c \
  "SELECT 'processing='||count(*) FROM processing_tasks WHERE status IN ('queued','running');
   SELECT 'generation='||count(*) FROM chapter_generation_jobs WHERE status IN ('queued','running');"
```

### 常用维护操作

| 事项 | 做法 |
| --- | --- |
| 调整取证白名单 | 编辑宿主 `<techbid>/ops/research_allowlist.txt`（每行一个域名），容器内 5 秒热加载，无需重启；验证：`docker exec bidpoc-app cat /app/ops/research_allowlist.txt` |
| 切换模型档位 | 改 `backend/.env` 的 QUALITY 两行（同值、等于网关回显名）→ **重建容器**（不是 restart） |
| 专业能力包（Skill） | 候选包放 `backend/skill_candidates/<批次>/`，按发布脚本登记/激活；**以生产运行时加载的版本与内容 hash 为准**，不要只看本地目录 |
| 版本升级 | 更新 `requirements.in.txt` → 安装 → `pip freeze > requirements.lock.txt` → 登记 `ops/versions-lock.md` → 重跑相关验收 |
| 备份 | 数据库（pg_dump）+ `<techbid>/var`（导出文件等）两者都要；.env 变更前先留副本 |
| 生成质量复盘 | 查 `chapter_revisions.model`、任务耗时/token、issue 计数、`tool_call_logs` 中 `fetch_url` 的 ok/error 分布 |

### 排查常用数据表

`document_versions`、`source_blocks`、`requirement_revisions`、`fact_revisions`、`chapters`、`chapter_revisions`、`chapter_generation_jobs`、`response_packages`、`expert_persons`、`personnel_assignments`、`audit_events`。从项目 ID 出发定位组织、资料版本、章版本与任务时间；生产库用只读账号或只读事务。

## 13. 常见问题排查

| 现象 | 先查什么 |
| --- | --- |
| 门户里白屏 / JS 404 | 前端构建是否带了 `BIDPOC_BASE_URL`（第 9 节）；`dist/index.html` 里的资产引用前缀 |
| 生成失败 `LLM_MODEL_MISMATCH` | QUALITY 两行是否同值且等于网关回显名（第 7 节） |
| 生成失败 `model_not_found` | 模型 id 拼写（不存在 `deepseek-v4.1-flash`） |
| 全部 `fetch_url` 被拒「域名不在白名单」 | 容器内 `/app/ops/research_allowlist.txt` 是否存在（挂载是否丢了） |
| 改了 `.env` 不生效 | env 在容器创建时固化，需**重建**而非 restart |
| 扫描件一直解析中 | ocr-worker 容器状态与 `/readyz`；GPU 是否可用（报 `OCR_ENGINE_UNAVAILABLE` 不会静默回退） |
| 导出的 Word 丢中文字体 | 字体降级兜底逻辑（`services/fonts.py`）；检查服务器字体与模板 |
| 人员库有人但章节仍「待补材料」 | 项目与人员的组织归属、人员争议状态、岗位确认、证明上传、响应资料是否已保存 |
| 下载按钮不可用 | 按钮旁说明：签署人/人员/报价/技术章节是否齐全，账号是否有项目权限 |
| 生成任务成功但内容不合格 | 正常：生成成功 ≠ 成果合格；看章节 issue 列表与审读意见，补真实资料后修订 |

## 14. 安全红线

- **密钥**：模型 API key、worker token 等只经环境变量/`backend/.env` 注入（已 gitignore），绝不进代码、日志、响应或提交。
- **客户资料**：`workbench/`、`ocr-worker/work/`、`docs/` 均含客户数据/内部文档，已 gitignore，**不得随意对外分发**；发给外部 AI 的日志先脱敏。
- **生产纪律**：生产环境一切改动（写文件、SQL 写操作、重启/重建、部署）必须先向负责人确认「改什么/影响/怎么回退」并获明确放行；查询类只读操作可直接做。
- **认证**：POC 认证桩（`X-POC-User`）禁止用于生产；生产必须 `BIDPOC_AUTH_MODE=workbench` 且失败不回退。
- **多租户**：接口层校验同租户与项目成员权限，不能因外部服务（如规范库）公开就放开本项目数据。

## 15. 内部文档索引

以下文档**仅存在于本地 `docs/` 目录**（gitignore，不随 GitHub 分发），按名字向维护人索取：

| 主题 | 文档 |
| --- | --- |
| 部署与访问（含凭据） | 《2026-11-07-客户服务器部署信息与访问手册》 |
| 运维与继续开发 | 《2026-12-01-技术标平台维护与继续开发手册》《2026-11-12-会话交接-OCR上线与生产运维》 |
| 使用指南 | 《2026-12-01-技术标平台使用指南》《2026-11-07-技术标平台使用说明-微信转发版》 |
| 架构说明 | 《2026-11-09-技术标平台-架构说明（移交版）》《2026-10-22-水利投标AI系统-产品与架构方案》 |
| OCR 线 | 《2026-11-10-技术标OCR升级方案-GPU文档解析版》《2026-11-11-D包-技术标接入OCR-worker-交底》 |
| 近期发布批次 | 《2026-11-13-技术标Skill165质量修复与规范库接入交底》《2026-11-13-新会话关键上下文交接》 |
| 历史开发过程 | `docs/` 下 D01–D21 各工作包任务书与交底（命名 `YYYY-MM-DD-POC-Dxx-*`） |

子目录自带文档：`ocr-worker/README.md`（OCR 服务）、`ops/versions-lock.md`（版本锁定）。

---

*维护约定：本 README 描述的是仓库结构、本地开发与通用运维约定；线上实际版本、发布记录与客户环境细节以本地 docs/ 最新交底文档为准。发现本文与实际不符时，以代码和线上实测为准，并顺手更新本文件。*

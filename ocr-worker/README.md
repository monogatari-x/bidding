# ocr-worker：常驻 GPU 文档解析服务

技术标平台与 AI 工作台共用的本地 OCR/文档解析服务（PP-StructureV3 + L40）。
设计依据：`docs/2026-11-10-工作台内部系统入口与OCR升级-一期实施计划书.md` §4 与
`docs/2026-11-10-OCR升级独立复核-GPT.md`（C 工作包：固定 GPU 运行环境、常驻服务、队列/页级结果/缓存/恢复）。

## 设计要点

- **异步作业**：`POST /v1/jobs` 上传 PDF → 轮询 `GET /v1/jobs/{id}` → 终态后取 `/result` 与裁图 artifacts；
  单 GPU 串行队列、有界排队（满则 429）、启动预热、`/readyz` 就绪门控。
- **按页检查点**：每页落盘即提交；进程崩溃后重启自动恢复（`recover()`），已完成页不重跑。
- **内容寻址缓存**：键 = (mode, 文件 sha256, 配置指纹, 页号)；配置或引擎版本变化产生新解析版本，不覆盖旧结果。
- **权威引用文本**：每页 `text` 由版面块按阅读顺序线性化生成（表格按行-列展开），
  是入库 SourceBlock.text 与下游 quote 校验的唯一基准；markdown / html_tables / blocks 为辅助视图。
- **复核标记**：公式/图块一律带 `review` 待核标志并持久化原图裁片；表格解析失败显式报错，不静默吞内容；
  GPU 不可用报 `OCR_ENGINE_UNAVAILABLE`，绝不静默回退成无结构文本。
- **边界**：不持有业务数据库与用户凭据；不挂 Docker socket；仅内网监听（可选 Bearer 令牌）。

## 本地开发与测试（无需 GPU / paddle）

```bash
cd ocr-worker
python -m pytest tests/ -q          # 29 个用例：契约/清洗/线性化/队列/缓存/检查点/取消/恢复
```

paddle 系依赖只在 `app/engine.py` 方法内惰性导入，本地全量测试用 FakeEngine 驱动。

## 服务器构建与运行（需用户放行后执行）

```bash
cd /home/zk/ocr-worker   # 代码上传后
docker build -t ocr-worker:1.0.0 .          # 构建期一次性预取模型（需访问 bcebos CDN）
docker run -d --name ocr-worker --gpus all --restart unless-stopped \
  -p 127.0.0.1:8100:8100 -v ocr-worker-data:/data \
  -e OCR_WORKER_TOKEN=<内网令牌> ocr-worker:1.0.0
curl http://127.0.0.1:8100/readyz           # ready=true 后方可接任务
```

锁定版本组合（2026-11-09/10 ocr-bench 实测可用）：paddlepaddle-gpu 3.3.1（paddle 官方 cu126 源）
+ paddleocr 3.7.0 + paddlex[ocr] 3.7.2，模型缓存固化进镜像。

## 挑战集验证

```bash
# 1. 渲染挑战页图 + 生成带 hash 的 manifest（本地）
python tools/select_challenge.py --manifest tools/challenge_manifest.json --out work/challenge
# 2. 提交挑战集并产出复核包（对 worker）
python tools/run_challenge.py --base http://127.0.0.1:8100 \
  --challenge work/challenge/manifest.json --upload-dir work/challenge/pdfs \
  --out work/challenge/results --mode structured
```

挑战集覆盖：扫描正文+水印+条号、科学计数法单位、公式下标、工程图、双联横排+希腊字母、
横排数字表+跨页、文字层乱码×2、真实评分表跨页、电子版分流基线（10 case / 15 页）。

## 目录

```
app/contract.py    结果契约（schema_version、页结果、结构校验、配置指纹）
app/sanitize.py    受限 HTML 表格清洗 + 网格占位 cells 解析
app/linearize.py   版面块 → 权威引用文本
app/engine.py      basic / structured 两种引擎适配（paddle 惰性导入）
app/jobs.py        队列 / 检查点 / 缓存 / 取消 / 崩溃恢复
app/main.py        FastAPI 路由（薄壳）
tools/             挑战集构建与运行工具
tests/             29 个离线测试
```

# 演示环境启动（2026-11-06 修订版，按 GPT 复核清单修正）
# 用法：powershell -ExecutionPolicy Bypass -File demo-start.ps1
# 设计原则：可重复执行、不清杀他人进程、分服务如实报状态、不误报"生成可用"

$ErrorActionPreference = "Continue"
$ROOT   = "D:\Glow\Projects\bidding"
$BACK   = Join-Path $ROOT "backend"
$FRONT  = Join-Path $ROOT "frontend"
$LOGDIR = Join-Path $BACK "var\demo-logs"
New-Item -ItemType Directory -Force -Path $LOGDIR | Out-Null
$STAMP = Get-Date -Format "yyyyMMddTHHmmss"
$results = [ordered]@{}   # 服务 -> 状态

function Probe([string]$name, [string]$url, [int[]]$okCodes, [int]$timeoutSec = 8) {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec $timeoutSec -MaximumRedirection 0 -ErrorAction Stop
        $code = [int]$r.StatusCode
    } catch {
        $resp = $_.Exception.Response
        $code = if ($resp) { [int]$resp.StatusCode } else { 0 }
    }
    $ok = $okCodes -contains $code
    $script:results[$name] = if ($ok) { "OK ($code)" } else { "FAIL ($code)" }
    Write-Host ("  {0,-22} {1}" -f $name, $script:results[$name]) -ForegroundColor $(if ($ok) {"Green"} else {"Red"})
    return $ok
}

function PortOwner([int]$port) {
    $line = netstat -ano | Select-String ":$port\s.*LISTENING" | Select-Object -First 1
    if (-not $line) { return $null }
    return (($line.ToString().Trim() -split '\s+')[-1])
}

function BelongsToProject([int]$procId) {
    if (-not $procId) { return $false }
    try {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$procId" -ErrorAction Stop
        return ($p.CommandLine -like "*$ROOT*" -or $p.CommandLine -like "*uvicorn*app.main*" -or $p.CommandLine -like "*vite*")
    } catch { return $false }
}

Write-Host "`n== 0. 现场模式：清除全部代理（含 research_proxy） ==" -ForegroundColor Cyan
foreach ($v in @("HTTP_PROXY","HTTPS_PROXY","http_proxy","https_proxy","ALL_PROXY","all_proxy")) {
    Remove-Item "Env:$v" -ErrorAction SilentlyContinue
}
# 关键：research_proxy 默认硬编码 192.168.1.10，现场必须显式 direct
$env:BIDPOC_RESEARCH_PROXY = "direct"
$env:BIDPOC_DATABASE_URL   = 'postgresql+psycopg://bid_poc:bid_poc_dev@localhost:15432/bid_poc'
$env:PYTHONIOENCODING      = 'utf-8'
Write-Host "  BIDPOC_RESEARCH_PROXY=direct（公开检索不走代理）"

Write-Host "`n== 1. 启动基础容器（仅技术标 + M1 工作台范围，不含 tools） ==" -ForegroundColor Cyan
# workbench-tools 为旧 0.3.0 且对全网卡开放，演示范围(M1)不需要，故不启动
docker start bid-poc-db bid-poc-valkey workbench-pg workbench-embedding workbench-openwebui 2>&1 | ForEach-Object { "  $_" }

Write-Host "`n== 2. 等待数据库就绪 ==" -ForegroundColor Cyan
$dbReady = $false
for ($i = 0; $i -lt 20; $i++) {
    $out = docker exec bid-poc-db pg_isready -U bid_poc 2>&1
    if ($LASTEXITCODE -eq 0 -and "$out" -match "accepting") { $dbReady = $true; break }
    Start-Sleep -Seconds 2
}
Write-Host ("  PostgreSQL(bid-poc-db) " + $(if ($dbReady) {"ready"} else {"NOT READY"}))

Write-Host "`n== 3. 技术标后端 8901 ==" -ForegroundColor Cyan
$pid8901 = PortOwner 8901
if ($pid8901) {
    if (BelongsToProject $pid8901) {
        Write-Host "  8901 已由本项目进程占用 (PID $pid8901)，复用（不重启）"
        Write-Host "  注意：该进程的代理环境以它启动时为准；若它是在办公室代理环境下启动的，生成/检索可能失败" -ForegroundColor Yellow
    } else {
        Write-Host "  8901 被其他进程占用 (PID $pid8901)，中止。请手动确认后关闭。" -ForegroundColor Red
        $results["技术标后端 8901"] = "BLOCKED(端口被占)"
        exit 1
    }
} else {
    Start-Process -WindowStyle Hidden -FilePath (Join-Path $BACK ".venv\Scripts\python.exe") `
        -ArgumentList "-m","uvicorn","app.main:app","--port","8901" `
        -WorkingDirectory $BACK `
        -RedirectStandardOutput (Join-Path $LOGDIR "backend-$STAMP.out.log") `
        -RedirectStandardError  (Join-Path $LOGDIR "backend-$STAMP.err.log")
    Write-Host "  已后台启动 8901（日志 $LOGDIR）"
}

Write-Host "`n== 4. 技术标前端 5173（固定端口，禁止自动换端口） ==" -ForegroundColor Cyan
$pid5173 = PortOwner 5173
if ($pid5173) {
    if (BelongsToProject $pid5173) {
        Write-Host "  5173 已由本项目进程占用 (PID $pid5173)，复用"
    } else {
        Write-Host "  5173 被其他进程占用 (PID $pid5173)。请手动处理（不自动杀进程）。" -ForegroundColor Red
        $results["技术标前端 5173"] = "BLOCKED(端口被占)"
    }
} else {
    $feLog = Join-Path $LOGDIR ("frontend-$STAMP.log")
    Start-Process -WindowStyle Hidden -FilePath "cmd.exe" -ArgumentList "/c npx vite --port 5173 --strictPort > `"$feLog`" 2>&1" -WorkingDirectory $FRONT
    Write-Host "  已后台启动 5173（--strictPort，日志 $LOGDIR）"
}

Write-Host "`n== 5. 有上限轮询就绪（每项最多 40 秒） ==" -ForegroundColor Cyan
function WaitFor([string]$name, [string]$url, [int[]]$codes, [int]$seconds = 40) {
    for ($i = 0; $i -lt [math]::Ceiling($seconds / 2); $i++) {
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 4 -ErrorAction Stop
            if ($codes -contains [int]$r.StatusCode) { return $true }
        } catch {
            $resp = $_.Exception.Response
            if ($resp -and ($codes -contains [int]$resp.StatusCode)) { return $true }
        }
        Start-Sleep -Seconds 2
    }
    return $false
}
$null = WaitFor "8901" "http://127.0.0.1:8901/healthz" @(200) 40
$null = WaitFor "5173" "http://127.0.0.1:5173/" @(200) 40
$null = WaitFor "owui" "http://127.0.0.1:13880/health" @(200) 40

Write-Host "`n== 6. 分项验证（服务 / 业务读取 / 前端转发 / 版本） ==" -ForegroundColor Cyan
$null = Probe "后端 /healthz"        "http://127.0.0.1:8901/healthz" @(200)
$null = Probe "后端 /api/v1/skills"  "http://127.0.0.1:8901/api/v1/skills" @(200,401)
$null = Probe "前端 5173"            "http://127.0.0.1:5173/" @(200)
$null = Probe "OpenWebUI /health"    "http://127.0.0.1:13880/health" @(200)

Write-Host "`n  --- Skill 版本（应为 1.6.0 / released） ---" -ForegroundColor Cyan
try {
    $sk = Invoke-RestMethod -Uri "http://127.0.0.1:8901/api/v1/skills" -TimeoutSec 8
    $item = $sk | Where-Object { $_.name -eq "water_design_v1" } | Select-Object -First 1
    Write-Host ("  version=" + $item.version + "  status=" + $item.status + "  active=" + $item.active_version)
    $results["Skill版本"] = if ($item.active_version -eq "1.6.0") { "OK (1.6.0)" } else { "MISMATCH ($($item.active_version))" }
} catch { Write-Host "  读取 Skill 需登录态（401 属正常），跳过" -ForegroundColor Yellow; $results["Skill版本"] = "需登录态" }

Write-Host "`n== 7. 前端→后端转发（经 5173 的代理） ==" -ForegroundColor Cyan
$null = Probe "5173→8901 /api" "http://127.0.0.1:5173/api/v1/skills" @(200,401)

Write-Host "`n== 8. 网络链路分项（不把 HTTP 200 当生成可用） ==" -ForegroundColor Cyan
try {
    $g = Invoke-WebRequest -Uri "https://llm-transfer.dev.aishangxue.site:60443/" -UseBasicParsing -TimeoutSec 10 -ErrorAction Stop
    $gcode = [int]$g.StatusCode
} catch { $gcode = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { 0 } }
if ($gcode -gt 0) { Write-Host "  模型网关: 可达 (HTTP $gcode) —— 仅表示网络通，生成能力需实测" -ForegroundColor Yellow; $results["模型网关可达"] = "可达($gcode)" }
else { Write-Host "  模型网关: 不可达 —— 现场不能生成，转 Plan B" -ForegroundColor Red; $results["模型网关可达"] = "不可达" }

Write-Host "`n  --- 公开检索链路（research_proxy=direct 时是否可用） ---" -ForegroundColor Cyan
Write-Host "  提示：此处只报网络连通性。真正验证请在前端触发一次区域背景检索（有据可查的只读搜索）。"

Write-Host "`n== 汇总 ==" -ForegroundColor Cyan
$results.GetEnumerator() | ForEach-Object { Write-Host ("  {0,-22} {1}" -f $_.Key, $_.Value) }

Write-Host "`n== 演示入口 ==" -ForegroundColor Cyan
Write-Host "  技术标平台: http://127.0.0.1:5173   (账号 alice)"
Write-Host "  OpenWebUI : http://127.0.0.1:13880"
Write-Host "  成品兜底  : 优先 a2c4482b (D52 较新)；旧 110fc147 备用"
Write-Host ""
Write-Host "  Plan B 纪律：不现场上传/解析新招标资料；只展示既有资料、目录、已验收修订、保存的问答、本地 Word/PDF。" -ForegroundColor Yellow

#!/bin/bash
# 经 SSH 隧道在本地驱动服务器上的 ocr-worker 跑挑战集
# 用法: bash tools/run_challenge_via_tunnel.sh [mode]   (默认 structured)
set -e
MODE="${1:-structured}"
TUNNEL_PORT=18100
cd "$(dirname "$0")/../.."   # 仓库根

echo "=== 建隧道 127.0.0.1:$TUNNEL_PORT -> 服务器 8100 ==="
ssh -o BatchMode=yes -o ConnectTimeout=90 -o ExitOnForwardFailure=yes \
    -f -N -L $TUNNEL_PORT:127.0.0.1:8100 zk@100.67.247.46
TUNNEL_PID=$(ssh -o BatchMode=yes zk@100.67.247.46 'echo dummy' >/dev/null 2>&1; ps aux | grep "[N].*tcp.*$TUNNEL_PORT" | awk '{print $1}' | head -1 || true)
# Windows Git Bash 下 -f 的 pid 不好取，改用端口探活
for i in $(seq 1 10); do
  if curl -s -m 5 http://127.0.0.1:$TUNNEL_PORT/healthz | grep -q ok; then break; fi
  sleep 3
done
curl -s -m 5 http://127.0.0.1:$TUNNEL_PORT/healthz
echo " <- healthz"
curl -s -m 5 http://127.0.0.1:$TUNNEL_PORT/readyz
echo " <- readyz"

echo "=== 提交挑战集 ($MODE) ==="
python -X utf8 ocr-worker/tools/run_challenge.py \
  --base http://127.0.0.1:$TUNNEL_PORT \
  --challenge ocr-worker/work/challenge/manifest.json \
  --upload-dir ocr-worker/work/challenge/pdfs \
  --out ocr-worker/work/challenge/results-$MODE \
  --mode $MODE

echo "=== 清理隧道 ==="
# 杀掉占用隧道的 ssh（本机）
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort $TUNNEL_PORT -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id \$_.OwningProcess -Force }" || true
echo done

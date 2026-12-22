#!/usr/bin/env bash
# 一条命令跑 §11 演示剧本的浏览器走查：新数据目录 → 生成 12 批次 → 识别 → 启动服务 → Playwright。
#   bash tests/e2e/run_walkthrough.sh [端口]       截图与结果在 out/walk/
set -euo pipefail
cd "$(dirname "$0")/../.."
PORT="${1:-8010}"
DATA="$(mktemp -d)"
export DEMO_DATA_DIR="$DATA"
python -m backend.tools.gen_history --data "$DATA" > /dev/null
python -m backend.offline.recognize > /dev/null
[ -d frontend/dist ] || (cd frontend && npm run build > /dev/null)
uvicorn backend.api.main:app --port "$PORT" --log-level warning &
SRV=$!
trap 'kill $SRV 2>/dev/null; rm -rf "$DATA"' EXIT
for _ in $(seq 1 50); do curl -sf "http://127.0.0.1:$PORT/api/batches" > /dev/null && break; sleep 0.2; done
BASE="http://127.0.0.1:$PORT" OUT=out/walk node tests/e2e/walkthrough.js

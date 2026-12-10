#!/usr/bin/env bash
# cobsquay-01 本地一键起服务（端口默认 14811）。
# 用法：bash scripts/run_qy01_server.sh [port]
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-14811}}"
export PYTHONPATH="$ROOT/backend${PYTHONPATH:+:$PYTHONPATH}"
export COBSQUAY_DB="${COBSQUAY_DB:-$ROOT/data/cobsquay.sqlite}"
export COBSQUAY_SESSION_SECRET="${COBSQUAY_SESSION_SECRET:-qy01-shift-secret}"

PY="$ROOT/.venv/bin/python"
if [[ ! -x "$PY" ]]; then
  PY="python3"
fi

echo "cobsquay-01 on http://127.0.0.1:${PORT}/  db=${COBSQUAY_DB}"
exec "$PY" -m uvicorn cobsquay.app:app --host 0.0.0.0 --port "$PORT"

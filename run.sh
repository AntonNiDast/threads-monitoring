#!/usr/bin/env bash
# Запуск Threads Monitor: ставит зависимости при необходимости и поднимает сервер.
set -e
cd "$(dirname "$0")"

if ! python3 -c "import fastapi, uvicorn, sqlalchemy, httpx, apscheduler" 2>/dev/null; then
  echo "[run] Устанавливаю зависимости…"
  if ! python3 -m pip --version >/dev/null 2>&1; then
    python3 - <<'EOF'
import urllib.request
urllib.request.urlretrieve('https://bootstrap.pypa.io/get-pip.py', '/tmp/get-pip.py')
EOF
    python3 /tmp/get-pip.py --break-system-packages --quiet || python3 /tmp/get-pip.py --quiet
  fi
  python3 -m pip install --quiet --break-system-packages -r requirements.txt 2>/dev/null \
    || python3 -m pip install --quiet -r requirements.txt
fi

export HOST="${HOST:-0.0.0.0}"
export PORT="${PORT:-8000}"
exec python3 -m uvicorn app.api:app --host "$HOST" --port "$PORT"

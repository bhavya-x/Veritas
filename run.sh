#!/bin/sh
# Local run: starts the private PostgreSQL and the app on http://127.0.0.1:8000
cd "$(dirname "$0")"
scripts/dev_db.sh start >/dev/null
exec .venv/bin/uvicorn veritas.app:app --host 127.0.0.1 --port "${PORT:-8000}" "$@"

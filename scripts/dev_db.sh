#!/bin/sh
# Start a private PostgreSQL for development inside ./var/pg (port 5544).
# Usage: scripts/dev_db.sh [start|stop|status]
set -e
cd "$(dirname "$0")/.."
PG_BIN="${PG_BIN:-/opt/homebrew/opt/postgresql@18/bin}"
DATA="$PWD/var/pg"
PORT="${PGPORT:-5544}"
case "${1:-start}" in
  start)
    if [ ! -d "$DATA" ]; then
      mkdir -p var
      "$PG_BIN/initdb" -D "$DATA" -U veritas --auth=trust -E UTF8 --locale=C >/dev/null
      printf "port = %s\nunix_socket_directories = '%s'\nlisten_addresses = '127.0.0.1'\n" "$PORT" "$PWD/var" >> "$DATA/postgresql.conf"
    fi
    if ! "$PG_BIN/pg_ctl" -D "$DATA" status >/dev/null 2>&1; then
      "$PG_BIN/pg_ctl" -D "$DATA" -l "$PWD/var/pg.log" -w start >/dev/null
    fi
    "$PG_BIN/psql" -h 127.0.0.1 -p "$PORT" -U veritas -d postgres -tAc "select 1 from pg_database where datname='veritas'" | grep -q 1 \
      || "$PG_BIN/createdb" -h 127.0.0.1 -p "$PORT" -U veritas veritas
    "$PG_BIN/psql" -h 127.0.0.1 -p "$PORT" -U veritas -d postgres -tAc "select 1 from pg_database where datname='veritas_test'" | grep -q 1 \
      || "$PG_BIN/createdb" -h 127.0.0.1 -p "$PORT" -U veritas veritas_test
    echo "postgresql://veritas@127.0.0.1:$PORT/veritas"
    ;;
  stop) "$PG_BIN/pg_ctl" -D "$DATA" stop ;;
  status) "$PG_BIN/pg_ctl" -D "$DATA" status ;;
esac

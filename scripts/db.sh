#!/usr/bin/env bash
# Local Postgres cluster for development (no sudo needed). Usage: scripts/db.sh start|stop|status
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PGBIN="$(ls -d /usr/lib/postgresql/*/bin | sort -V | tail -1)"
DATA="$ROOT/.pgdata"
PORT="${PGPORT:-5433}"
case "${1:-start}" in
  start)
    if [ ! -d "$DATA" ]; then
      "$PGBIN/initdb" -D "$DATA" -U hisab --auth=trust -E UTF8 >/dev/null
    fi
    "$PGBIN/pg_ctl" -D "$DATA" -o "-p $PORT -k $DATA -c listen_addresses=localhost" -l "$DATA/server.log" -w start >/dev/null || true
    for db in hisab_dev hisab_test; do
      "$PGBIN/psql" -h localhost -p "$PORT" -U hisab -d postgres -tAc "select 1 from pg_database where datname='$db'" | grep -q 1 \
        || "$PGBIN/createdb" -h localhost -p "$PORT" -U hisab "$db"
    done
    echo "postgres on localhost:$PORT (user hisab)";;
  stop) "$PGBIN/pg_ctl" -D "$DATA" stop;;
  status) "$PGBIN/pg_ctl" -D "$DATA" status;;
esac

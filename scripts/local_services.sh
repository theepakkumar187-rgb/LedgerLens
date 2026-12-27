#!/usr/bin/env bash
# Local services without Docker: Postgres 16 + pgvector on 127.0.0.1:5432, data in .local/pgdata.
# The object store and mail use the local filesystem (.env: OBJECT_STORE_BACKEND=local, MAIL_BACKEND=file).
#
# Postgres binaries are looked up in this order:
#   1. $PG_BIN (directory containing pg_ctl)
#   2. Postgres.app 16 (/Applications/Postgres.app/Contents/Versions/16/bin), which bundles pgvector
#   3. .local/pg/bin (written by scripts/bootstrap.sh from the pgserver wheel, bundles pgvector)
#   4. pg_ctl on PATH
#
# Usage: scripts/local_services.sh start|stop|status

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DATA_DIR="$ROOT/.local/pgdata"
SOCKET_DIR="$ROOT/.local/pgsock"
LOG_FILE="$ROOT/.local/postgres.log"
PORT="${PGPORT:-5432}"
DB_USER="ledgerlens"
DB_PASSWORD="ledgerlens"

find_pg_bin() {
  local candidates=(
    "${PG_BIN:-}"
    "/Applications/Postgres.app/Contents/Versions/16/bin"
    "$ROOT/.local/pg/bin"
  )
  for dir in "${candidates[@]}"; do
    if [[ -n "$dir" && -x "$dir/pg_ctl" ]]; then
      echo "$dir"
      return 0
    fi
  done
  if command -v pg_ctl >/dev/null 2>&1; then
    dirname "$(command -v pg_ctl)"
    return 0
  fi
  echo "No Postgres binaries found. Run scripts/bootstrap.sh or install Postgres.app 16." >&2
  return 1
}

init_cluster() {
  local bin="$1"
  mkdir -p "$ROOT/.local" "$SOCKET_DIR"
  local pwfile="$ROOT/.local/.pgpass-init"
  printf '%s\n' "$DB_PASSWORD" >"$pwfile"
  "$bin/initdb" -D "$DATA_DIR" -U "$DB_USER" --pwfile="$pwfile" -A scram-sha-256 -E UTF8 --locale=C >/dev/null
  rm -f "$pwfile"
}

start() {
  local bin
  bin="$(find_pg_bin)"
  if [[ ! -f "$DATA_DIR/PG_VERSION" ]]; then
    echo "Initialising Postgres cluster in $DATA_DIR"
    init_cluster "$bin"
    local fresh=1
  fi
  mkdir -p "$SOCKET_DIR" "$ROOT/.local/objects" "$ROOT/.local/mail"
  if "$bin/pg_ctl" -D "$DATA_DIR" status >/dev/null 2>&1; then
    echo "Postgres already running on port $PORT"
  else
    "$bin/pg_ctl" -D "$DATA_DIR" -l "$LOG_FILE" -w \
      -o "-p $PORT -k $SOCKET_DIR -c listen_addresses=127.0.0.1" start
  fi
  if [[ "${fresh:-0}" == 1 ]]; then
    PGPASSWORD="$DB_PASSWORD" "$bin/psql" -h 127.0.0.1 -p "$PORT" -U "$DB_USER" -d postgres \
      -v ON_ERROR_STOP=1 -c "CREATE DATABASE ledgerlens OWNER $DB_USER" >/dev/null
    PGPASSWORD="$DB_PASSWORD" "$bin/psql" -h 127.0.0.1 -p "$PORT" -U "$DB_USER" -d ledgerlens \
      -v ON_ERROR_STOP=1 -f "$ROOT/scripts/db/init.sql" >/dev/null
    echo "Created databases ledgerlens and ledgerlens_test with pgvector"
  fi
  echo "Postgres ready: postgresql://$DB_USER:$DB_PASSWORD@127.0.0.1:$PORT/ledgerlens"
}

stop() {
  local bin
  bin="$(find_pg_bin)"
  if [[ -f "$DATA_DIR/PG_VERSION" ]] && "$bin/pg_ctl" -D "$DATA_DIR" status >/dev/null 2>&1; then
    "$bin/pg_ctl" -D "$DATA_DIR" -m fast -w stop
  else
    echo "Postgres is not running"
  fi
}

status() {
  local bin
  bin="$(find_pg_bin)"
  "$bin/pg_ctl" -D "$DATA_DIR" status || true
}

case "${1:-}" in
  start) start ;;
  stop) stop ;;
  status) status ;;
  *)
    echo "Usage: $0 start|stop|status" >&2
    exit 2
    ;;
esac

#!/bin/sh
# Linux/macOS twin of scripts/dev-db.ps1: a local PostgreSQL 16 on 127.0.0.1:55432 for
# development and tests. Needs postgres 16 server binaries on PATH (or PG_BIN).
# Writes .localdb/admin-url and .localdb/dev.env. Passwords stay in .localdb.
#   scripts/dev-db.sh        start (create on first run)
#   scripts/dev-db.sh stop   stop
set -eu
REPO=$(cd "$(dirname "$0")/.." && pwd)
ROOT="$REPO/.localdb"
DATA="$ROOT/pgdata"
PORT=55432
BIN=${PG_BIN:-$(dirname "$(command -v pg_ctl)")}

if [ "${1:-}" = "stop" ]; then "$BIN/pg_ctl" -D "$DATA" stop -m fast; exit 0; fi

mkdir -p "$ROOT"; chmod 700 "$ROOT"
secret() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }

if [ ! -f "$DATA/PG_VERSION" ]; then
  secret > "$ROOT/superuser.pw"
  "$BIN/initdb" -D "$DATA" -U postgres --pwfile="$ROOT/superuser.pw" -A scram-sha-256 -E UTF8 --locale=C >/dev/null
fi
if ! "$BIN/pg_ctl" -D "$DATA" status >/dev/null 2>&1; then
  "$BIN/pg_ctl" -D "$DATA" -l "$ROOT/postgres.log" -w -o "-p $PORT -c listen_addresses=127.0.0.1" start >/dev/null
fi

SU=$(cat "$ROOT/superuser.pw")
export PGPASSWORD="$SU"
printf 'postgresql://postgres:%s@127.0.0.1:%s/postgres' "$SU" "$PORT" > "$ROOT/admin-url"
[ -f "$ROOT/migrator.pw" ] || secret > "$ROOT/migrator.pw"
[ -f "$ROOT/app.pw" ] || secret > "$ROOT/app.pw"
MIG=$(cat "$ROOT/migrator.pw"); APP=$(cat "$ROOT/app.pw")

PSQL="$BIN/psql -h 127.0.0.1 -p $PORT -U postgres -X -q"
[ "$($PSQL -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='businesspilot'")" = "1" ] \
  || $PSQL -d postgres -c 'CREATE DATABASE businesspilot'
$PSQL -d businesspilot -v db_name=businesspilot -v migrator_user=bp_migrator \
  -v migrator_password="$MIG" -v app_user=businesspilot_app -v app_password="$APP" \
  -f "$REPO/infrastructure/postgres-init/01-create-app-roles.sql" >/dev/null

cat > "$ROOT/dev.env" <<EOF
DATABASE_URL=postgresql+asyncpg://businesspilot_app:$APP@127.0.0.1:$PORT/businesspilot
ALEMBIC_DATABASE_URL=postgresql+psycopg://bp_migrator:$MIG@127.0.0.1:$PORT/businesspilot
EOF
echo "PostgreSQL 16 running on 127.0.0.1:$PORT. Wrote .localdb/admin-url and .localdb/dev.env"

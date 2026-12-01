#!/bin/sh
# Docker entrypoint init hook. Runs once, when the data volume is first created.
# Passes role names and passwords from env vars into the SQL file as psql variables.
set -eu

psql -v ON_ERROR_STOP=1 \
  --username "$POSTGRES_USER" \
  --dbname "$POSTGRES_DB" \
  -v db_name="$POSTGRES_DB" \
  -v migrator_user="$MIGRATOR_DB_USER" \
  -v migrator_password="$MIGRATOR_DB_PASSWORD" \
  -v app_user="$APP_DB_USER" \
  -v app_password="$APP_DB_PASSWORD" \
  -f /docker-entrypoint-initdb.d/sql/01-create-app-roles.sql

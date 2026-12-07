#!/bin/sh
# Runs automatically on first start of the postgres container (docker-entrypoint-initdb.d).
set -e
psql -v ON_ERROR_STOP=1 -v app_password="$APP_DB_PASSWORD" \
  --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /docker-entrypoint-initdb.d/roles.sql.in

#!/bin/sh
# Container entrypoint for the single-container deploy (see ../Dockerfile and ../render.yaml).
set -e

# Roles first (as the owner), then the API connects as the restricted app_user.
DATABASE_URL="$(python -m app.bootstrap)"
export DATABASE_URL

alembic upgrade head
# Seeds the demo tenants on the first boot only; later deploys keep the data.
python -m app.seed --if-empty

exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8000}" --proxy-headers --forwarded-allow-ips='*'

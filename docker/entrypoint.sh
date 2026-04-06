#!/bin/sh
# Legacy: Docker image uses tools/docker_entrypoint.py (avoids Windows CRLF issues).
set -e
cd /app

DB_HOST="${DB_HOST:-db}"
echo "Waiting for PostgreSQL at ${DB_HOST}:5432 ..."
n=0
while ! pg_isready -h "$DB_HOST" -p 5432 -U cidb -d cidb >/dev/null 2>&1; do
  n=$((n + 1))
  if [ "$n" -gt 60 ]; then
    echo "PostgreSQL did not become ready in time."
    exit 1
  fi
  sleep 2
done

echo "Applying SQL migrations..."
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/01_extensions.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/02_schema.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/03_views.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/06_rag_audit.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/07_boq_hierarchy.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/08_rag_agent_audit.sql
psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f /app/sql/09_ref_depth.sql

echo "Loading catalogue + BOQ (+ embeddings if OPENAI_API_KEY is set)..."
exec python /app/tools/sync_all.py "$@"

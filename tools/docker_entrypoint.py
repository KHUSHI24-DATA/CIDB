#!/usr/bin/env python3
"""Docker entrypoint: wait for Postgres, run SQL migrations, then sync_all.py (no shell CRLF issues on Windows)."""
from __future__ import annotations

import os
import subprocess
import sys
import time


def wait_for_postgres() -> None:
    host = os.environ.get("DB_HOST", "db")
    print(f"Waiting for PostgreSQL at {host}:5432 ...")
    for attempt in range(60):
        r = subprocess.run(
            ["pg_isready", "-h", host, "-p", "5432", "-U", "cidb", "-d", "cidb"],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            return
        time.sleep(2)
    print("PostgreSQL did not become ready in time.", file=sys.stderr)
    raise SystemExit(1)


def main() -> None:
    wait_for_postgres()
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set.", file=sys.stderr)
        raise SystemExit(1)

    print("Applying SQL migrations...")
    for name in (
        "01_extensions.sql",
        "02_schema.sql",
        "03_views.sql",
        "06_rag_audit.sql",
        "07_boq_hierarchy.sql",
        "08_rag_agent_audit.sql",
        "09_ref_depth.sql",
    ):
        path = f"/app/sql/{name}"
        subprocess.run(
            ["psql", url, "-v", "ON_ERROR_STOP=1", "-f", path],
            check=True,
        )

    print("Loading catalogue + BOQ (+ embeddings if OPENAI_API_KEY is set)...")
    sync = "/app/tools/sync_all.py"
    os.execvp(sys.executable, [sys.executable, sync, *sys.argv[1:]])


if __name__ == "__main__":
    main()

# CIDB with Docker

## Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (or Docker Engine + Compose v2)

## Quick start

From the project root (`f:\CIDB`):

```powershell
docker compose up --build
```

This will:

1. Start **PostgreSQL 16** with **pgvector** on **`localhost:5433`** by default (user `cidb`, password `cidb`, database `cidb`). Port **5433** avoids conflicts when something else already uses **5432** (common with a local Postgres install).
2. Start **Adminer** on **http://localhost:8080** and **pgAdmin** on **http://localhost:5050** — Docker pulls both images; see below.
3. Build the **cidb** image (Python + `psql` client).
4. Wait for the DB, run `sql/01_extensions.sql`, `02_schema.sql`, `03_views.sql`.
5. Run `tools/sync_all.py` (loads Prodesign catalogue + all BOQ files; runs OpenAI embeddings if `OPENAI_API_KEY` is set).

When the **cidb** container finishes, it exits; **db** and **adminer** keep running until you stop Compose.

## Database UI in the browser (Adminer)

After `docker compose up`:

1. Open **http://localhost:8080**
2. Log in:
   - **System:** PostgreSQL
   - **Server:** `db` (Docker service name; Adminer runs on the same network)
   - **Username:** `cidb`
   - **Password:** `cidb`
   - **Database:** `cidb`

If port **8080** is busy, set `ADMINER_PORT=8081` in `.env` and use that port instead.

## pgAdmin in the browser (Docker pulls the image)

1. After `docker compose up`, open **http://localhost:5050**
2. Log in with **Email** `cidb@example.com` and **Password** `cidb` (override with `PGADMIN_EMAIL` / `PGADMIN_PASSWORD` in `.env`)
3. **Object browser** → right-click **Servers** → **Register** → **Server**
4. **General** tab: Name `CIDB` (any name)
5. **Connection** tab:
   - **Host:** `db`
   - **Port:** `5432`
   - **Username:** `cidb`
   - **Password:** `cidb`
   - Enable **Save password**
6. **Save** — expand **Servers → CIDB → Databases → cidb → Schemas → public → Tables**

If port **5050** is busy, set `PGADMIN_PORT=5051` in `.env`.

If pgAdmin was created earlier with the invalid default email and keeps restarting, reset its data volume once (this clears saved pgAdmin settings only):

`docker compose down` then `docker volume rm cidb_cidb_pgadmin` then `docker compose up -d`.

**Desktop pgAdmin / DBeaver** (optional): connect to **127.0.0.1**, port **5433**, user/password/database **cidb**.

## OpenAI embeddings (optional)

Create or edit `.env` in the project root (same folder as `docker-compose.yml`):

```env
OPENAI_API_KEY=sk-...
```

Compose substitutes `${OPENAI_API_KEY}` into the container. Do **not** put `DATABASE_URL` in `.env` for Docker unless you know what you are doing — the compose file sets `DATABASE_URL` to the `db` service for you.

To load **without** calling OpenAI:

```powershell
docker compose run --rm cidb --skip-embed
```

(Arguments after the service name are passed to `sync_all.py`.)

## Typical commands

| Goal | Command |
|------|--------|
| Start only Postgres | `docker compose up -d db` |
| Re-run load pipeline | `docker compose run --rm --build cidb` |
| More embeddings per run | `docker compose run --rm cidb --embed-limit 2000` |
| Stop everything | `docker compose down` |
| Stop and delete DB volume | `docker compose down -v` |

## Connect from your PC

- **URL:** `postgresql://cidb:cidb@localhost:5433/cidb` (default host port; container still uses 5432 internally)
- To use host port **5432** instead, add to `.env`: `CIDB_DB_PORT=5432` (only if nothing else is bound to 5432)
- Run inspect SQL: `psql postgresql://cidb:cidb@localhost:5433/cidb -f sql/05_inspect_data.sql`

## Data folder

`./Data` is mounted read-only into the container. Update Excel files on the host, then run `docker compose run --rm cidb` again (migrations are idempotent; loads upsert/truncate per script).

## RAG chat (OpenAI + pgvector)

After the stack has loaded data and embeddings exist in `boq_line_embeddings`:

- **URL:** **http://localhost:8000** — ChatGPT-style UI with **citations**, **per-turn token usage** (chat + embedding), and audit rows in `rag_sessions` / `rag_messages` / `rag_citations`.
- Requires **`OPENAI_API_KEY`** in `.env` (same as the loader).
- SQL migration **`sql/06_rag_audit.sql`** runs automatically with the **cidb** container entrypoint (after `03_views.sql`).

**Local dev (API + hot UI):** from `rag/backend` run `uvicorn app.main:app --reload --port 8000`, and from `rag/web` run `npm install` then `npm run dev` (proxies `/api` to port 8000). Set `DATABASE_URL` in `.env` to match your Postgres (e.g. `localhost:5433`).

"""
Load Prodesign catalogue + all BOQ Excel files, then embed priced lines (OpenAI).

Reads f:\\CIDB\\.env for DATABASE_URL and OPENAI_API_KEY.

Usage (from repo root or tools/):
  python tools/sync_all.py
  python tools/sync_all.py --embed-limit 2000
  python tools/sync_all.py --skip-embed
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

_TOOLS = Path(__file__).resolve().parent
if str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

from env_bootstrap import load_env


def main() -> None:
    load_env()
    if not os.environ.get("DATABASE_URL"):
        print("Missing DATABASE_URL in .env — copy .env.example to .env and edit.", file=sys.stderr)
        sys.exit(1)

    ap = argparse.ArgumentParser(description="Load catalogue + BOQ into Postgres, optional embeddings")
    ap.add_argument("--skip-embed", action="store_true", help="Only load relational data (no OpenAI calls)")
    ap.add_argument("--embed-limit", type=int, default=500, help="Max BOQ lines to embed per run")
    ap.add_argument("--embed-model", default="text-embedding-3-small", help="OpenAI embedding model")
    args = ap.parse_args()

    import load_boq_to_pg as loader

    print("=== Prodesign catalogue ===")
    loader.cmd_catalogue()
    print("=== BOQ files ===")
    loader.cmd_boq()

    if args.skip_embed:
        print("Skipped embeddings (--skip-embed).")
        return

    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY not set in .env — skipping embeddings. Relational data is loaded.")
        return

    import embed_boq_lines

    print(f"=== Embeddings (limit={args.embed_limit}, model={args.embed_model}) ===")
    embed_boq_lines.run_embed(limit=args.embed_limit, backend="openai", model=args.embed_model)


if __name__ == "__main__":
    main()

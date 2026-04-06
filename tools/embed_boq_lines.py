"""
Populate boq_line_embeddings for pgvector semantic search.

Loads DATABASE_URL and OPENAI_API_KEY from f:\\CIDB\\.env via python-dotenv.

Example:
  pip install -r requirements.txt
  Copy .env.example to .env and set DATABASE_URL + OPENAI_API_KEY
  python embed_boq_lines.py --limit 500

Local sentence-transformers (change vector dimension in schema to match):
  python embed_boq_lines.py --backend st --model all-MiniLM-L6-v2 --limit 500
"""
from __future__ import annotations

import argparse
import os

import psycopg

from env_bootstrap import load_env


def connect():
    load_env()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL in .env (see .env.example)")
    return psycopg.connect(url)


def embed_openai(texts: list[str], model: str) -> list[list[float]]:
    load_env()
    if not os.environ.get("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY in .env for OpenAI embeddings")
    from openai import OpenAI

    client = OpenAI()
    out: list[list[float]] = []
    batch = 64
    for i in range(0, len(texts), batch):
        chunk = texts[i : i + batch]
        resp = client.embeddings.create(model=model, input=chunk)
        for d in sorted(resp.data, key=lambda x: x.index):
            out.append(list(d.embedding))
    return out


def embed_st(texts: list[str], model: str) -> list[list[float]]:
    from sentence_transformers import SentenceTransformer

    m = SentenceTransformer(model)
    vecs = m.encode(texts, convert_to_numpy=True, show_progress_bar=True)
    return [v.tolist() for v in vecs]


def run_embed(
    *,
    limit: int = 200,
    backend: str = "openai",
    model: str = "text-embedding-3-small",
) -> int:
    """Embed up to ``limit`` priced BOQ lines missing embeddings. Returns count embedded."""
    load_env()
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT bl.boq_line_id,
                  TRIM(CONCAT_WS(
                    ' | ',
                    CASE WHEN bl.hierarchy_level IS NOT NULL AND bl.hierarchy_level <> ''
                      THEN 'level:' || bl.hierarchy_level END,
                    CASE WHEN bl.inferred_section_code IS NOT NULL AND TRIM(bl.inferred_section_code) <> ''
                      THEN 'section:' || bl.inferred_section_code END,
                    CASE WHEN sec.section_name IS NOT NULL AND TRIM(sec.section_name) <> ''
                      THEN 'section_title:' || TRIM(sec.section_name) END,
                    CASE WHEN bl.section_ref IS NOT NULL AND TRIM(bl.section_ref) <> ''
                      THEN 'section_ref:' || bl.section_ref END,
                    CASE WHEN bl.location_ref IS NOT NULL AND TRIM(bl.location_ref) <> ''
                      THEN 'location_ref:' || bl.location_ref END,
                    CASE WHEN bl.system_ref IS NOT NULL AND TRIM(bl.system_ref) <> ''
                      THEN 'system_ref:' || bl.system_ref END,
                    CASE WHEN bl.cgd_ref IS NOT NULL AND TRIM(bl.cgd_ref) <> ''
                      THEN 'cgd_ref:' || bl.cgd_ref END,
                    CASE WHEN bl.wbs_cgd_heading IS NOT NULL AND TRIM(bl.wbs_cgd_heading) <> ''
                      THEN 'cgd:' || bl.wbs_cgd_heading END,
                    CASE WHEN bl.ref_code IS NOT NULL AND TRIM(bl.ref_code) <> ''
                      THEN 'ref:' || bl.ref_code END,
                    CASE
                      WHEN bl.ref_code IS NOT NULL AND trim(bl.ref_code) <> '' THEN
                        'ref_depth:' || (
                          array_length(string_to_array(trim(bl.ref_code), '.'), 1)
                        )::text
                    END,
                    CASE WHEN bl.description IS NOT NULL AND TRIM(bl.description) <> ''
                      THEN TRIM(bl.description) END,
                    CASE WHEN bl.unit IS NOT NULL AND TRIM(bl.unit) <> ''
                      THEN 'unit:' || bl.unit END
                  )) AS t
                FROM boq_lines bl
                LEFT JOIN LATERAL (
                  SELECT sc.section_name
                  FROM section_catalog sc
                  WHERE bl.inferred_section_code IS NOT NULL
                    AND TRIM(bl.inferred_section_code) <> ''
                    AND UPPER(TRIM(sc.section_code)) = UPPER(TRIM(bl.inferred_section_code))
                  LIMIT 1
                ) sec ON TRUE
                LEFT JOIN boq_line_embeddings e ON e.boq_line_id = bl.boq_line_id
                WHERE bl.is_priced_line AND LENGTH(TRIM(COALESCE(bl.description,''))) > 10
                  AND e.boq_line_id IS NULL
                ORDER BY bl.boq_line_id
                LIMIT %s
                """,
                (limit,),
            )
            rows = cur.fetchall()
            if not rows:
                print("No rows to embed.")
                return 0
            ids = [r[0] for r in rows]
            texts = [r[1] for r in rows]

        if backend == "openai":
            vectors = embed_openai(texts, model)
        else:
            vectors = embed_st(texts, model)

        with conn.cursor() as cur:
            for bid, vec in zip(ids, vectors):
                cur.execute(
                    """
                    INSERT INTO boq_line_embeddings (boq_line_id, embedding, model_name)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (boq_line_id) DO UPDATE SET
                      embedding = EXCLUDED.embedding,
                      model_name = EXCLUDED.model_name
                    """,
                    (bid, vec, model),
                )
        conn.commit()
    print(f"Embedded {len(ids)} lines.")
    return len(ids)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=("openai", "st"), default="openai")
    ap.add_argument("--model", default="text-embedding-3-small")
    ap.add_argument("--limit", type=int, default=200)
    args = ap.parse_args()
    run_embed(limit=args.limit, backend=args.backend, model=args.model)


if __name__ == "__main__":
    main()

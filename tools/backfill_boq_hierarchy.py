"""Recompute Prodesign hierarchy columns from stored ref_code per sheet (after sql/07_boq_hierarchy.sql)."""
from __future__ import annotations

import argparse
import os

import psycopg
from psycopg.rows import dict_row

from boq_ref_decode import decode_row, reconcile_priced_flags
from env_bootstrap import load_env
from load_boq_to_pg import priced_line


def connect():
    load_env()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL")
    return psycopg.connect(url, row_factory=dict_row)


def run(*, dry_run: bool = False) -> int:
    updated = 0
    with connect() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT DISTINCT source_document_id, sheet_name
            FROM boq_lines
            ORDER BY 1, 2
            """
        )
        sheets = cur.fetchall()
        for s in sheets:
            sid, sn = s["source_document_id"], s["sheet_name"]
            cur.execute(
                """
                SELECT boq_line_id, ref_code, level_kind, quantity, amount, is_priced_line
                FROM boq_lines
                WHERE source_document_id = %s AND sheet_name = %s
                ORDER BY excel_row
                """,
                (sid, sn),
            )
            rows = cur.fetchall()
            ref_set = {
                str(r["ref_code"]).strip()
                for r in rows
                if r.get("ref_code") and str(r["ref_code"]).strip()
            }
            for r in rows:
                dec = decode_row(
                    r.get("ref_code"),
                    ref_set,
                    excel_level_kind=r.get("level_kind"),
                )
                is_priced_h = priced_line(r.get("quantity"), r.get("amount"))
                is_priced, rnote = reconcile_priced_flags(
                    dec, is_priced_h, r.get("quantity"), r.get("amount")
                )
                dn = dec.decode_notes
                if rnote:
                    dn = (dn + "; " if dn else "") + rnote
                if dry_run:
                    updated += 1
                    continue
                cur.execute(
                    """
                    UPDATE boq_lines SET
                      hierarchy_level = %s,
                      parent_ref = %s,
                      section_ref = %s,
                      location_ref = %s,
                      system_ref = %s,
                      cgd_ref = %s,
                      is_structural_row = %s,
                      is_commercial_row = %s,
                      decode_status = %s,
                      decode_notes = %s,
                      is_priced_line = %s
                    WHERE boq_line_id = %s
                    """,
                    (
                        dec.hierarchy_level,
                        dec.parent_ref,
                        dec.section_ref,
                        dec.location_ref,
                        dec.system_ref,
                        dec.cgd_ref,
                        dec.is_structural_row,
                        dec.is_commercial_row,
                        dec.decode_status,
                        dn,
                        is_priced,
                        r["boq_line_id"],
                    ),
                )
                updated += 1
        if not dry_run:
            conn.commit()
    return updated


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--dry-run", action="store_true", help="Count rows only, no UPDATE")
    args = p.parse_args()
    n = run(dry_run=args.dry_run)
    print(f"Processed {n} boq_lines rows ({'dry-run' if args.dry_run else 'committed'}).")


if __name__ == "__main__":
    main()

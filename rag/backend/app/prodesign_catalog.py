"""Resolve Prodesign section codes (e.g. V11) against section_catalog + cgd_catalog loaded from Master catalogue xlsx."""
from __future__ import annotations

import json
import re
from typing import Any


def parse_section_codes_csv(csv: str) -> list[str]:
    out: list[str] = []
    for part in (csv or "").split(","):
        c = re.sub(r"[^A-Za-z0-9/\-]", "", part.strip())
        if not c:
            continue
        c = c[:32]
        if c not in out:
            out.append(c)
        if len(out) >= 24:
            break
    return out


def lookup_catalog(
    conn,
    *,
    section_codes: str,
    include_cgd_detail: bool = True,
) -> tuple[str, str | None]:
    """
    Returns (json_body, error_message).
    """
    codes = parse_section_codes_csv(section_codes)
    if not codes:
        return "", "provide one or more section codes separated by commas (e.g. V11, R12)"

    codes_u = [c.upper() for c in codes]
    ph = ",".join(["%s"] * len(codes_u))

    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT discipline, section_code, section_name, scope_intent
                FROM section_catalog
                WHERE UPPER(TRIM(section_code)) IN ({ph})
                ORDER BY discipline, section_code
                """,
                codes_u,
            )
            sec_cols = [d.name for d in cur.description] if cur.description else []
            sec_rows = [dict(zip(sec_cols, row)) for row in cur.fetchall()]

            cgd_rows: list[dict[str, Any]] = []
            if include_cgd_detail:
                cur.execute(
                    f"""
                    SELECT discipline, section_code, section_name, system_name, cgd_code,
                           LEFT(COALESCE(cgd_description, ''), 400) AS cgd_description_excerpt,
                           functional_order
                    FROM cgd_catalog
                    WHERE UPPER(TRIM(section_code)) IN ({ph})
                    ORDER BY discipline, functional_order NULLS LAST, system_name, cgd_code
                    LIMIT 300
                    """,
                    codes_u,
                )
                cg_cols = [d.name for d in cur.description] if cur.description else []
                cgd_rows = [dict(zip(cg_cols, row)) for row in cur.fetchall()]
    except Exception as e:
        return "", str(e)

    payload: dict[str, Any] = {
        "requested_codes": codes,
        "section_catalog_matches": sec_rows,
        "section_catalog_row_count": len(sec_rows),
        "cgd_catalog_matches": cgd_rows,
        "cgd_catalog_row_count": len(cgd_rows),
        "source_note": (
            "Loaded from Prodesign Master catalogue workbook: sheet 'New list of sections' → section_catalog; "
            "sheets Plumbing / Mechanical / Electrical catalogue → cgd_catalog; 'CDG Dictionary' → cgd_dictionary_rules."
        ),
    }
    return json.dumps(payload, ensure_ascii=False, default=str), None

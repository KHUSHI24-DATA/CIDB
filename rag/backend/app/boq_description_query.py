"""Parameterized BOQ description queries — avoids LLM-authored SQL for common text+aggregate patterns."""
from __future__ import annotations

import re
from typing import Any

from psycopg.rows import dict_row

_MAX_PHRASE_LEN = 120
_MAX_PHRASES_PER_GROUP = 14

AGGREGATES = frozenset({"sum_amount", "sum_quantity", "count_lines", "list_lines"})


def sanitize_boq_phrase(raw: str) -> str:
    s = raw.strip()
    if not s:
        return ""
    s = re.sub(r"[%';\\]", "", s)
    s = re.sub(r"[\x00-\x1f]", "", s)
    return s[:_MAX_PHRASE_LEN]


def split_phrase_csv(s: str) -> list[str]:
    out: list[str] = []
    for part in (s or "").split(","):
        p = sanitize_boq_phrase(part)
        if p:
            out.append(p)
        if len(out) >= _MAX_PHRASES_PER_GROUP:
            break
    return out


def _where_clause(phrases_any: list[str], phrases_all: list[str]) -> tuple[str, list[Any]]:
    parts: list[str] = []
    params: list[Any] = []
    if phrases_any:
        or_clauses = ["bl.description ILIKE %s"] * len(phrases_any)
        parts.append("(" + " OR ".join(or_clauses) + ")")
        params.extend(f"%{p}%" for p in phrases_any)
    for p in phrases_all:
        parts.append("bl.description ILIKE %s")
        params.append(f"%{p}%")
    if not parts:
        return "", []
    return " AND " + " AND ".join(parts), params


def run_boq_description_query(
    conn,
    *,
    aggregate: str,
    phrases_any: str = "",
    phrases_all: str = "",
    row_limit: int = 50,
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """
    Run a safe query on boq_lines.description with ILIKE patterns.
    phrases_any: OR group (synonyms, e.g. "RMU,ring main").
    phrases_all: AND group (all must match, e.g. "630,kVA,transformer").
    """
    agg = aggregate.strip().lower().replace("-", "_")
    if agg not in AGGREGATES:
        return [], [], f"aggregate must be one of: {', '.join(sorted(AGGREGATES))}"

    any_l = split_phrase_csv(phrases_any)
    all_l = split_phrase_csv(phrases_all)
    if not any_l and not all_l:
        return (
            [],
            [],
            "provide non-empty phrases_any and/or phrases_all (comma-separated substrings to match description)",
        )

    where_extra, params = _where_clause(any_l, all_l)
    base_where = "bl.is_priced_line" + where_extra

    if agg == "sum_amount":
        sql = f"SELECT COALESCE(SUM(bl.amount), 0) AS total_amount FROM boq_lines bl WHERE {base_where}"
    elif agg == "sum_quantity":
        sql = f"SELECT COALESCE(SUM(bl.quantity), 0) AS total_quantity FROM boq_lines bl WHERE {base_where}"
    elif agg == "count_lines":
        sql = f"SELECT COUNT(*)::bigint AS line_count FROM boq_lines bl WHERE {base_where}"
    else:
        lim = max(1, min(int(row_limit) if row_limit else 50, 100))
        sql = f"""
            SELECT bl.boq_line_id, LEFT(COALESCE(bl.description, ''), 800) AS description,
                   bl.unit, bl.quantity, bl.unit_rate, bl.amount, p.project_name
            FROM boq_lines bl
            JOIN projects p ON p.project_id = bl.project_id
            WHERE {base_where}
            ORDER BY bl.boq_line_id
            LIMIT {lim}
            """

    try:
        with conn.cursor(row_factory=dict_row) as cur:
            cur.execute("SET LOCAL statement_timeout = '30000'")
            cur.execute(sql, params)
            if cur.description is None:
                return [], [], "no result set"
            cols = [d.name for d in cur.description]
            rows_raw = cur.fetchall()
            out: list[dict[str, Any]] = []
            for r in rows_raw:
                row_dict: dict[str, Any] = {}
                for c in cols:
                    v = r[c]
                    if v is None:
                        row_dict[c] = None
                    elif isinstance(v, (bytes, memoryview)):
                        row_dict[c] = "<binary>"
                    else:
                        s = str(v)
                        if len(s) > 800:
                            s = s[:799] + "…"
                        row_dict[c] = s
                out.append(row_dict)
            return cols, out, None
    except Exception as e:
        return [], [], str(e)

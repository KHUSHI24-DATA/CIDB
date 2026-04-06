"""Read-only SQL guardrails for agent text-to-SQL (allowlist + sqlglot parse)."""
from __future__ import annotations

import json
import re
from typing import Any

import sqlglot
import sqlglot.expressions as exp

ALLOWED_TABLES = frozenset(
    {
        "projects",
        "systems",
        "section_catalog",
        "cgd_catalog",
        "cgd_dictionary_rules",
        "source_documents",
        "boq_lines",
        "boq_items",
        "v_boq_priced_lines",
        "project_system_costs",
        "project_metrics",
        "price_index",
        "exchange_rates",
        "boq_line_embeddings",
    }
)

FORBIDDEN_NODE_TYPES = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.TruncateTable,
    exp.Merge,
    exp.Command,
    exp.Copy,
)

MAX_LIMIT = 500
MAX_CELL_LEN = 800


def _forbidden_substrings(sql: str) -> str | None:
    s = sql.lower()
    bad = (
        "pg_sleep",
        "pg_read_file",
        "lo_import",
        "dblink",
        "into outfile",
        "copy ",
        "\\\\copy",
    )
    for b in bad:
        if b in s:
            return f"forbidden pattern: {b}"
    return None


def _all_cte_aliases(tree: exp.Expression) -> set[str]:
    aliases: set[str] = set()
    for w in tree.find_all(exp.With):
        for e in w.expressions:
            if isinstance(e, exp.CTE) and e.alias:
                al = e.alias
                if isinstance(al, exp.TableAlias) and al.this:
                    aliases.add(al.this.name.lower())
                elif isinstance(al, str):
                    aliases.add(al.lower())
    return aliases


def _collect_table_names(tree: exp.Expression) -> set[str]:
    cte = _all_cte_aliases(tree)
    names: set[str] = set()
    for t in tree.find_all(exp.Table):
        n = (t.name or "").lower()
        if n and n not in cte:
            names.add(n)
    return names


def _ensure_limit_inner(node: exp.Expression, cap: int) -> exp.Expression:
    if isinstance(node, (exp.Select, exp.Union)) and not node.args.get("limit"):
        return node.limit(cap)
    return node


def _ensure_limit_root(tree: exp.Expression, cap: int) -> exp.Expression:
    if isinstance(tree, exp.With):
        inner = tree.this
        new_inner = _ensure_limit_inner(inner, cap)
        if new_inner is not inner:
            tree.set("this", new_inner)
        return tree
    return _ensure_limit_inner(tree, cap)


def validate_and_cap_sql(raw: str, *, max_limit: int = MAX_LIMIT) -> tuple[bool, str, str]:
    """
    Returns (ok, error_message, executable_sql).
    On success executable_sql is PostgreSQL-safe SELECT with a LIMIT cap.
    """
    s = raw.strip().rstrip(";")
    if not s:
        return False, "empty SQL", ""

    sub_err = _forbidden_substrings(s)
    if sub_err:
        return False, sub_err, ""

    if ";" in s:
        return False, "multiple statements are not allowed", ""

    try:
        expressions = sqlglot.parse(s, read="postgres")
    except Exception as e:
        return False, f"parse error: {e}", ""

    if len(expressions) != 1:
        return False, "expected exactly one SQL statement", ""

    tree = expressions[0]

    for cls in FORBIDDEN_NODE_TYPES:
        if tree.find(cls):
            return False, f"forbidden operation ({cls.__name__})", ""

    if not isinstance(tree, (exp.Select, exp.With, exp.Union)):
        return False, "only SELECT / WITH / UNION queries are allowed", ""

    tables = _collect_table_names(tree)
    for name in tables:
        if name not in ALLOWED_TABLES:
            return False, f"table not allowed: {name}", ""

    tree = _ensure_limit_root(tree, max_limit)
    final_sql = tree.sql(dialect="postgres")
    m = re.search(r"\blimit\s+(\d+)\s*;?\s*$", final_sql.lower())
    if m and int(m.group(1)) > max_limit:
        return False, f"LIMIT exceeds maximum ({max_limit})", ""
    return True, "", final_sql


def execute_readonly_query(
    conn,
    sql: str,
    *,
    max_rows: int = MAX_LIMIT,
    max_cell_len: int = MAX_CELL_LEN,
) -> tuple[list[str], list[dict[str, Any]], str | None]:
    """
    Run validated SQL. Returns (column_names, rows_as_dicts, error).
    """
    ok, err, final_sql = validate_and_cap_sql(sql, max_limit=max_rows)
    if not ok:
        return [], [], err
    try:
        with conn.cursor() as cur:
            cur.execute(f"SET LOCAL statement_timeout = '30000'")
            cur.execute(final_sql)
            if cur.description is None:
                return [], [], "no result set"
            cols = [d.name for d in cur.description]
            rows = cur.fetchmany(max_rows + 1)
            if len(rows) > max_rows:
                return [], [], f"query returned more than {max_rows} rows; refine the query"
            out = []
            for r in rows:
                row_dict: dict[str, Any] = {}
                for i, c in enumerate(cols):
                    v = r[i]
                    if v is None:
                        row_dict[c] = None
                    elif isinstance(v, (bytes, memoryview)):
                        row_dict[c] = "<binary>"
                    else:
                        s = str(v)
                        if len(s) > max_cell_len:
                            s = s[: max_cell_len - 1] + "…"
                        row_dict[c] = s
                out.append(row_dict)
            return cols, out, None
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "column" in low and ("does not exist" in low or "undefinedcolumn" in low.replace(" ", "")):
            msg += (
                " Hint: on boq_lines / boq_items use amount (line total), unit_rate, quantity, unit, "
                "description, is_priced_line — not total_price or extended_cost."
            )
        return [], [], msg


def format_query_result(cols: list[str], rows: list[dict[str, Any]]) -> str:
    if not cols:
        return "(no columns)"
    preview = {"columns": cols, "row_count": len(rows), "rows": rows[:50]}
    if len(rows) > 50:
        preview["truncated"] = True
    return json.dumps(preview, ensure_ascii=False, default=str)

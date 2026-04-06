"""Derive how the agent retrieved data from tool_trace (for API + UI)."""
from __future__ import annotations

from typing import Any

STRUCTURED_SQL_TOOLS = frozenset(
    {"run_readonly_sql", "boq_aggregate_on_description", "sql_first_pipeline"}
)


def compute_routing_from_trace(trace: list[dict[str, Any]]) -> dict[str, Any]:
    """
    Infer routing from executed tools.
    - sql: at least one run_readonly_sql call
    - vector: at least one vector_search call
    - hybrid: both
    """
    sql_n = sum(1 for t in trace if t.get("tool") in STRUCTURED_SQL_TOOLS)
    vec_n = sum(1 for t in trace if t.get("tool") == "vector_search")
    schema_n = sum(1 for t in trace if t.get("tool") == "get_database_schema")

    sql_err = any(t.get("tool") in STRUCTURED_SQL_TOOLS and t.get("error") for t in trace)
    vec_hits = sum(int(t.get("vector_hits") or 0) for t in trace if t.get("tool") == "vector_search")
    sql_rows = sum(int(t.get("row_count") or 0) for t in trace if t.get("tool") in STRUCTURED_SQL_TOOLS)

    if sql_n and vec_n:
        mode = "hybrid"
        label = "Hybrid: SQL + Vector"
    elif sql_n:
        mode = "sql"
        label = "SQL (structured query)"
    elif vec_n:
        mode = "vector"
        label = "Vector (semantic search)"
    else:
        mode = "direct"
        label = "Direct reply (no SQL/vector tools)"

    return {
        "mode": mode,
        "label": label,
        "sql_calls": sql_n,
        "vector_calls": vec_n,
        "schema_calls": schema_n,
        "sql_rows_returned": sql_rows,
        "vector_chunks_retrieved": vec_hits,
        "had_sql_error": sql_err,
    }

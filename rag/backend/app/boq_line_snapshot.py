"""Verbatim BOQ numerics for RAG / hybrid answers (avoid LLM inventing qty or rates)."""
from __future__ import annotations

from app.db import get_conn


def exact_numeric_snapshot_for_ids(boq_line_ids: list[int], *, max_ids: int = 48) -> str:
    """Pull unit_rate, amount, quantity from DB for retrieved line ids."""
    ids_list: list[int] = []
    for x in boq_line_ids:
        if x is None:
            continue
        try:
            ids_list.append(int(x))
        except (TypeError, ValueError):
            continue
    ids = list(dict.fromkeys(ids_list))[:max_ids]
    if not ids:
        return ""
    placeholders = ",".join(["%s"] * len(ids))
    id_order = {bid: i for i, bid in enumerate(ids)}
    lines_out: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT bl.boq_line_id, bl.ref_code,
                       bl.unit_rate::text AS unit_rate,
                       bl.amount::text AS amount,
                       bl.quantity::text AS quantity,
                       bl.unit,
                       LEFT(COALESCE(bl.description, ''), 220) AS description_excerpt,
                       p.project_name,
                       sd.file_name
                FROM boq_lines bl
                JOIN projects p ON p.project_id = bl.project_id
                JOIN source_documents sd ON sd.source_document_id = bl.source_document_id
                WHERE bl.boq_line_id IN ({placeholders}) AND bl.is_priced_line
                """,
                tuple(ids),
            )
            rows = list(cur.fetchall())
    rows.sort(key=lambda r: id_order.get(int(r["boq_line_id"]), 9999))
    for r in rows:
        lines_out.append(
            f"boq_line_id={r['boq_line_id']} | unit_rate={r['unit_rate']} | amount={r['amount']} | "
            f"quantity={r['quantity']} | unit={r['unit']} | ref={r['ref_code']} | "
            f"project={r['project_name']} | file={r['file_name']} | desc={r['description_excerpt']}"
        )
    return "\n".join(lines_out)

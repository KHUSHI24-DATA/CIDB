"""Read-only aggregates for LLM grounding (Phase 1 SQL-style questions)."""

from app.db import get_conn


def fetch_database_summary_markdown() -> str:
    lines: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS n FROM projects")
            lines.append(f"- Projects: **{cur.fetchone()['n']}**")
            cur.execute(
                "SELECT COUNT(*) AS n FROM boq_lines WHERE is_priced_line"
            )
            lines.append(f"- Priced BOQ lines: **{cur.fetchone()['n']}**")
            cur.execute("SELECT COUNT(*) AS n FROM boq_line_embeddings")
            lines.append(f"- Rows with embeddings (RAG): **{cur.fetchone()['n']}**")
            cur.execute("SELECT COUNT(*) AS n FROM systems")
            lines.append(f"- System codes (sections): **{cur.fetchone()['n']}**")
            cur.execute("SELECT COUNT(*) AS n FROM cgd_catalog")
            lines.append(f"- CGD catalogue rows: **{cur.fetchone()['n']}**")

            cur.execute(
                """
                SELECT p.project_name,
                       COUNT(*) FILTER (WHERE bl.is_priced_line) AS priced,
                       COALESCE(SUM(bl.amount) FILTER (WHERE bl.is_priced_line), 0) AS total_amt
                FROM projects p
                LEFT JOIN boq_lines bl ON bl.project_id = p.project_id
                GROUP BY p.project_id, p.project_name
                ORDER BY total_amt DESC NULLS LAST
                LIMIT 8
                """
            )
            rows = cur.fetchall()
            if rows:
                lines.append("\n**Top projects by summed priced amount (raw BOQ currency):**")
                for r in rows:
                    lines.append(
                        f"  - {r['project_name']}: {r['priced']} priced lines, total ≈ {r['total_amt']}"
                    )

            cur.execute(
                """
                SELECT s.system_code, s.system_name,
                       SUM(psc.raw_cost) AS tot
                FROM project_system_costs psc
                JOIN systems s ON s.system_id = psc.system_id
                GROUP BY s.system_id, s.system_code, s.system_name
                ORDER BY tot DESC NULLS LAST
                LIMIT 10
                """
            )
            rows = cur.fetchall()
            if rows:
                lines.append("\n**Largest system totals (project_system_costs, aggregated):**")
                for r in rows:
                    lines.append(
                        f"  - {r['system_code']} {r['system_name'] or ''}: Σ raw_cost ≈ {r['tot']}"
                    )

    return "\n".join(lines)

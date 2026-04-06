from __future__ import annotations

import unittest

from app.routing_meta import compute_routing_from_trace


class TestRoutingMeta(unittest.TestCase):
    def test_sql_only(self) -> None:
        r = compute_routing_from_trace(
            [{"tool": "run_readonly_sql", "row_count": 3, "error": None}]
        )
        self.assertEqual(r["mode"], "sql")
        self.assertEqual(r["sql_calls"], 1)
        self.assertEqual(r["vector_calls"], 0)

    def test_hybrid(self) -> None:
        r = compute_routing_from_trace(
            [
                {"tool": "run_readonly_sql", "row_count": 10, "error": None},
                {"tool": "vector_search", "vector_hits": 5, "error": None},
            ]
        )
        self.assertEqual(r["mode"], "hybrid")
        self.assertEqual(r["sql_calls"], 1)
        self.assertEqual(r["vector_calls"], 1)
        self.assertEqual(r["vector_chunks_retrieved"], 5)

    def test_direct(self) -> None:
        r = compute_routing_from_trace([])
        self.assertEqual(r["mode"], "direct")

    def test_boq_aggregate_counts_as_sql(self) -> None:
        r = compute_routing_from_trace(
            [{"tool": "boq_aggregate_on_description", "row_count": 1, "error": None}]
        )
        self.assertEqual(r["mode"], "sql")
        self.assertEqual(r["sql_calls"], 1)
        self.assertEqual(r["sql_rows_returned"], 1)

    def test_hybrid_with_boq_aggregate(self) -> None:
        r = compute_routing_from_trace(
            [
                {"tool": "boq_aggregate_on_description", "row_count": 1, "error": None},
                {"tool": "vector_search", "vector_hits": 3, "error": None},
            ]
        )
        self.assertEqual(r["mode"], "hybrid")
        self.assertEqual(r["sql_calls"], 1)


if __name__ == "__main__":
    unittest.main()

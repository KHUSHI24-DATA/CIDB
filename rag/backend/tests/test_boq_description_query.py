from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from app.boq_description_query import sanitize_boq_phrase, split_phrase_csv, run_boq_description_query


class TestBoqDescriptionQuery(unittest.TestCase):
    def test_sanitize_strips_injection_chars(self) -> None:
        self.assertEqual(sanitize_boq_phrase("  RM%U  "), "RMU")
        self.assertEqual(sanitize_boq_phrase("a'; DROP--"), "a DROP--")

    def test_split_csv(self) -> None:
        self.assertEqual(split_phrase_csv("RMU, ring main ,,"), ["RMU", "ring main"])

    def test_invalid_aggregate_no_db(self) -> None:
        conn = MagicMock()
        _c, _r, err = run_boq_description_query(conn, aggregate="nope", phrases_any="x")
        self.assertIsNotNone(err)
        conn.cursor.assert_not_called()

    def test_empty_phrases_no_db(self) -> None:
        conn = MagicMock()
        _c, _r, err = run_boq_description_query(conn, aggregate="sum_amount", phrases_any="", phrases_all="")
        self.assertIsNotNone(err)
        conn.cursor.assert_not_called()


if __name__ == "__main__":
    unittest.main()

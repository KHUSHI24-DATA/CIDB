from __future__ import annotations

import unittest

from app.sql_first_chat import (
    _dimension_led_fallback_sql,
    _extract_search_tokens,
    _keyword_fallback_select_sql,
    _primary_dimension_sql_clause,
)
from app.sql_safe import validate_and_cap_sql


class TestSqlFirstFallback(unittest.TestCase):
    def test_tokens_feeder(self) -> None:
        t = _extract_search_tokens("What is the rate for feeder cable termination?")
        self.assertIn("feeder", t)
        self.assertIn("cable", t)
        self.assertIn("termination", t)

    def test_tokens_pvc(self) -> None:
        t = _extract_search_tokens("What is the quantity of heavy-duty PVC sleeves (160 mm)?")
        self.assertIn("pvc", t)
        self.assertIn("160", t)
        self.assertTrue(any(x.startswith("sleeve") for x in t))

    def test_tokens_dimension_multiply_sign(self) -> None:
        t = _extract_search_tokens("GMS ductwork (425 × 300 mm) fresh air")
        self.assertIn("425x300", t)

    def test_fallback_sql_validates(self) -> None:
        sql = _keyword_fallback_select_sql(
            "What is the rate for feeder cable termination?", mode="and"
        )
        self.assertIsNotNone(sql)
        ok, err, _ = validate_and_cap_sql(sql or "")
        self.assertTrue(ok, err)

    def test_fallback_or_validates(self) -> None:
        sql = _keyword_fallback_select_sql("feeder cable termination kit", mode="or")
        self.assertIsNotNone(sql)
        ok, err, _ = validate_and_cap_sql(sql or "")
        self.assertTrue(ok, err)

    def test_fallback_ductwork_dimension_validates(self) -> None:
        sql = _keyword_fallback_select_sql(
            "quantity rectangular GMS ductwork 425 × 300 mm fresh air supply",
            mode="and",
        )
        self.assertIsNotNone(sql)
        self.assertIn("425", sql or "")
        self.assertIn("300", sql or "")
        ok, err, _ = validate_and_cap_sql(sql or "")
        self.assertTrue(ok, err)

    def test_primary_dimension_clause_includes_unicode_multiply(self) -> None:
        blob = "lower(coalesce(bl.description, ''))"
        cl = _primary_dimension_sql_clause("return air grille 600 × 600 mm", blob)
        self.assertIsNotNone(cl)
        self.assertIn("\u00d7", cl or "")

    def test_dimension_led_fallback_validates(self) -> None:
        sql = _dimension_led_fallback_sql(
            "What is the quantity of return air grille (600 × 600 mm)?"
        )
        self.assertIsNotNone(sql)
        ok, err, _ = validate_and_cap_sql(sql or "")
        self.assertTrue(ok, err)
        self.assertIn("grille", (sql or "").lower())


if __name__ == "__main__":
    unittest.main()

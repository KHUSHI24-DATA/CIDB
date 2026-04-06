"""Smoke tests for read-only SQL guardrails."""
from __future__ import annotations

import unittest

from app.sql_safe import validate_and_cap_sql


class TestValidateSql(unittest.TestCase):
    def test_select_allowed_table_gets_limit(self) -> None:
        ok, err, sql = validate_and_cap_sql("SELECT project_id FROM projects")
        self.assertTrue(ok, err)
        self.assertEqual(err, "")
        self.assertIn("LIMIT 500", sql.upper())

    def test_reject_insert(self) -> None:
        ok, err, _sql = validate_and_cap_sql("INSERT INTO projects (project_name) VALUES ('x')")
        self.assertFalse(ok)
        self.assertIn("forbidden", err.lower())

    def test_reject_disallowed_table(self) -> None:
        ok, err, _sql = validate_and_cap_sql("SELECT * FROM pg_user")
        self.assertFalse(ok)
        self.assertIn("not allowed", err.lower())

    def test_cte_uses_inner_table(self) -> None:
        ok, err, sql = validate_and_cap_sql(
            "WITH x AS (SELECT project_id FROM projects) SELECT * FROM x"
        )
        self.assertTrue(ok, err)
        self.assertIn("LIMIT", sql.upper())

    def test_reject_multiple_statements(self) -> None:
        ok, err, _ = validate_and_cap_sql("SELECT 1; SELECT 2")
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()

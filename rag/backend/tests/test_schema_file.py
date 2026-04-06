from __future__ import annotations

import unittest

from app.schema_digest import _QUERY_SCHEMA_PATH, get_schema_digest, get_query_schema_for_sql_first


class TestQuerySchemaFile(unittest.TestCase):
    def test_file_exists(self) -> None:
        self.assertTrue(_QUERY_SCHEMA_PATH.is_file(), "query_schema.md should ship with the app")

    def test_digest_contains_boq(self) -> None:
        d = get_schema_digest("all")
        self.assertIn("boq_lines", d)
        self.assertIn("amount", d)

    def test_topic_section(self) -> None:
        d = get_schema_digest("boq")
        self.assertIn("Totals", d)

    def test_sql_first_blob(self) -> None:
        t = get_query_schema_for_sql_first(max_chars=5000)
        self.assertGreater(len(t), 100)


if __name__ == "__main__":
    unittest.main()

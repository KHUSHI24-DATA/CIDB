from __future__ import annotations

import unittest

from app.sql_first_chat import extract_one_select


class TestExtractOneSelect(unittest.TestCase):
    def test_plain(self) -> None:
        self.assertEqual(
            extract_one_select("SELECT 1 AS x"),
            "SELECT 1 AS x",
        )

    def test_fenced(self) -> None:
        self.assertEqual(
            extract_one_select("Here:\n```sql\nSELECT 2\n```"),
            "SELECT 2",
        )

    def test_strip_semicolon(self) -> None:
        self.assertEqual(
            extract_one_select("SELECT 3;"),
            "SELECT 3",
        )


if __name__ == "__main__":
    unittest.main()

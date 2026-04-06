from __future__ import annotations

import unittest

from app.prodesign_catalog import parse_section_codes_csv


class TestProdesignCatalog(unittest.TestCase):
    def test_parse_codes(self) -> None:
        self.assertEqual(parse_section_codes_csv("V11"), ["V11"])
        self.assertEqual(parse_section_codes_csv("v11, R12, "), ["v11", "R12"])
        self.assertEqual(parse_section_codes_csv(""), [])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest

from app.chat_routing import should_prefer_sql_first


class TestChatRouting(unittest.TestCase):
    def test_total_amount_transformer(self) -> None:
        self.assertTrue(
            should_prefer_sql_first("What is the total amount for the 500 kVA transformer?")
        )

    def test_unit_for_mats(self) -> None:
        self.assertTrue(
            should_prefer_sql_first("What is the unit used for insulating mats?")
        )

    def test_rate_bus_coupler(self) -> None:
        self.assertTrue(should_prefer_sql_first("What is the rate of the bus coupler?"))

    def test_how_many(self) -> None:
        self.assertTrue(should_prefer_sql_first("How many fire extinguishers are there?"))

    def test_similar_only_uses_agent(self) -> None:
        self.assertFalse(
            should_prefer_sql_first("Find items similar to a 630 kVA transformer")
        )

    def test_similar_with_total_still_sql(self) -> None:
        self.assertTrue(
            should_prefer_sql_first("Total amount for items similar to RMU")
        )


if __name__ == "__main__":
    unittest.main()

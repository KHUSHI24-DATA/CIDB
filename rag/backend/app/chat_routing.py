"""Decide when to answer via SQL-first (exact DB numbers) vs full RAG agent (vector + tools)."""
from __future__ import annotations

import re

# User is exploring similarity, not asking for a single numeric fact from the DB.
_SEMANTIC_ONLY = re.compile(
    r"\b(similar to|items like|anything like|fuzzy|analogous to)\b",
    re.I,
)

# Questions that should hit Postgres first — never rely on embeddings for these answers.
_SQL_FIRST_TRIGGERS = (
    r"\btotal amount\b",
    r"\btotal cost\b",
    r"\bsum of\b",
    r"\bwhat is the (total )?amount\b",
    r"\bamount for\b",
    r"\brate (of|for) the\b",
    r"\bwhat is the rate\b",
    r"\brate per\b",
    r"\bunit (is |used )?for\b",
    r"\bwhat (is|'s) the unit\b",
    r"\bwhich unit\b",
    r"\bquantity of\b",
    r"\bhow many\b",
)


def should_prefer_sql_first(message: str) -> bool:
    """
    If True, chat uses sql_first_chat (one SELECT from query_schema.md → exact rows → NL).
    Vector search is not used, so totals/rates/units match the database.
    """
    t = message.strip().lower()
    if not t:
        return False
    has_numeric_intent = any(re.search(p, t) for p in _SQL_FIRST_TRIGGERS)
    if not has_numeric_intent:
        return False
    if _SEMANTIC_ONLY.search(t) and not re.search(
        r"\btotal|amount|rate|quantity|how many|unit\b|sum\b",
        t,
    ):
        return False
    return True

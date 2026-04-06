from contextlib import contextmanager
from typing import Generator

import psycopg
from psycopg.rows import dict_row

from app.config import get_settings


@contextmanager
def get_conn() -> Generator[psycopg.Connection, None, None]:
    s = get_settings()
    with psycopg.connect(s.database_url, row_factory=dict_row) as conn:
        yield conn

import os
import sqlite3
from contextlib import contextmanager

SCHEMA = os.path.join(os.path.dirname(__file__), "schema.sql")


def connect(path: str) -> sqlite3.Connection:
    # isolation_level=None: we manage transactions ourselves with tx()
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


# Columns added after the first release: (table, column, DDL). Existing databases get them on start.
MIGRATIONS = [
    ("users", "monthly_target_paise", "INTEGER NOT NULL DEFAULT 0"),
    ("customers", "credit_limit_paise", "INTEGER NOT NULL DEFAULT 0"),
]


def init_schema(conn):
    with open(SCHEMA, encoding="utf-8") as f:
        conn.executescript(f.read())
    for table, col, ddl in MIGRATIONS:
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


@contextmanager
def tx(conn):
    """One business transaction = one DB transaction. Nested calls join the outer one."""
    if conn.in_transaction:
        yield conn
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

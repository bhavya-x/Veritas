"""Connection pool and small query helpers."""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://veritas@127.0.0.1:5544/veritas")
_pool: ConnectionPool | None = None


def _close():
    if _pool is not None:
        try:
            _pool.close(timeout=1)
        except Exception:
            pass


def pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        import atexit
        atexit.register(_close)
        # min_size 0 and a short idle time let a serverless database (Neon free) scale to zero between uses.
        _pool = ConnectionPool(DATABASE_URL, min_size=int(os.environ.get("DB_POOL_MIN", "0")), max_size=int(os.environ.get("DB_POOL", "8")),
                               max_idle=120,
                               kwargs={"row_factory": dict_row, "autocommit": False}, open=True)
    return _pool


def reset_pool(url: str) -> None:
    """Point the pool at another database (tests)."""
    global _pool, DATABASE_URL
    if _pool is not None:
        _pool.close()
    _pool = None
    DATABASE_URL = url


@contextmanager
def tx():
    with pool().connection() as conn:
        with conn.transaction():
            yield conn


def all(sql: str, params=None, conn=None) -> list[dict]:
    if conn is not None:
        return conn.execute(sql, params or ()).fetchall()
    with tx() as c:
        return c.execute(sql, params or ()).fetchall()


def one(sql: str, params=None, conn=None) -> dict | None:
    rows = all(sql, params, conn)
    return rows[0] if rows else None


def run(sql: str, params=None, conn=None) -> None:
    if conn is not None:
        conn.execute(sql, params or ())
        return
    with tx() as c:
        c.execute(sql, params or ())


def migrate() -> None:
    sql = (Path(__file__).parent / "schema.sql").read_text()
    with tx() as c:
        c.execute(sql)


def bump(conn=None) -> int:
    """Every write that changes what can be seen bumps this; caches key on it."""
    row = one("update memory_version set n = n + 1 where id = 1 returning n", conn=conn)
    return row["n"]


def version() -> int:
    return one("select n from memory_version where id = 1")["n"]


def wipe(conn=None) -> None:
    tables = ["access_log", "usage", "jobs", "questions", "reviews", "fact_entities", "facts", "aliases",
              "entities", "passages", "sources", "connections", "terms", "posts", "people", "teams", "club"]
    run("truncate " + ", ".join(tables) + " restart identity cascade", conn=conn)
    run("update memory_version set n = n + 1", conn=conn)

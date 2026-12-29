"""数据访问层。当前驱动 SQLite；PostgreSQL（psycopg）适配在阶段 8 接入同一接口。

新业务模块统一经此模块访问数据库；server.py 的既有路径保持不变。
"""

import sqlite3
from contextlib import contextmanager

import app_config


@contextmanager
def connect():
    con = sqlite3.connect(app_config.db_path(), timeout=5)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def fetch_one(con, sql, params=()):
    return con.execute(sql, params).fetchone()


class _StepConnection:
    """Delay analysis and pressure writes until model calls succeed."""
    def __init__(self, con):
        self.execute = con.execute
        self.pending = []

    def defer(self, sql, params):
        self.pending.append((sql, params))


@contextmanager
def interview_step():
    with connect() as con:
        step = _StepConnection(con)
        yield step
        # Same transaction as the next question. Exceptions discard pending updates.
        for sql, params in step.pending:
            con.execute(sql, params)

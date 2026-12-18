"""Tiny database layer that works with SQLite (local) and MySQL (RDS).

Write SQL with %s placeholders everywhere; for SQLite they are converted to ?.
"""
import os
import sqlite3
from contextlib import contextmanager
from flask import g

import config

try:
    import pymysql
    import pymysql.cursors
    IntegrityError = (sqlite3.IntegrityError, pymysql.err.IntegrityError)
except ImportError:  # pymysql not installed locally is fine for SQLite
    pymysql = None
    IntegrityError = (sqlite3.IntegrityError,)

IS_MYSQL = config.DB_ENGINE == "mysql"


def _connect():
    if IS_MYSQL:
        return pymysql.connect(host=config.DB_HOST, user=config.DB_USER, password=config.DB_PASS,
                               database=config.DB_NAME, cursorclass=pymysql.cursors.DictCursor,
                               autocommit=True, charset="utf8mb4")
    conn = sqlite3.connect(config.SQLITE_PATH, isolation_level=None)  # autocommit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db():
    if "db" not in g:
        g.db = _connect()
    return g.db


def close_db(_exc=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def _sql(sql):
    return sql if IS_MYSQL else sql.replace("%s", "?")


def _row(r):
    return dict(r) if r is not None and not isinstance(r, dict) else r


def query(sql, args=(), one=False):
    cur = get_db().cursor()
    cur.execute(_sql(sql), args)
    rows = [_row(r) for r in cur.fetchall()]
    cur.close()
    return (rows[0] if rows else None) if one else rows


def execute(sql, args=()):
    """Run INSERT/UPDATE/DELETE. Returns (lastrowid, rowcount)."""
    cur = get_db().cursor()
    cur.execute(_sql(sql), args)
    result = (cur.lastrowid, cur.rowcount)
    cur.close()
    return result


@contextmanager
def transaction():
    """All statements inside run as one unit: either all saved or none."""
    conn = get_db()
    if IS_MYSQL:
        conn.begin()
    else:
        conn.execute("BEGIN")
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db():
    here = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(here, "schema.sql")) as f:
        script = f.read()
    if not IS_MYSQL:
        script = script.replace("INT AUTO_INCREMENT PRIMARY KEY", "INTEGER PRIMARY KEY AUTOINCREMENT")
    script = "\n".join(l for l in script.splitlines() if not l.strip().startswith("--"))
    conn = _connect()
    cur = conn.cursor()
    for stmt in script.split(";"):
        stmt = stmt.strip()
        if stmt:
            cur.execute(stmt)
    cur.close()
    conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)

"""Storage. SQLite for local work and tests, Postgres when DATABASE_URL is set.

The SQL sticks to what both understand; the only difference is ? versus %s.
"""
import json
import sqlite3
from contextlib import contextmanager
from functools import lru_cache

from . import config

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS restaurants (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, cuisine TEXT NOT NULL,
        description TEXT NOT NULL, lat DOUBLE PRECISION NOT NULL, lng DOUBLE PRECISION NOT NULL,
        rating DOUBLE PRECISION NOT NULL, open_hours TEXT NOT NULL, is_open INTEGER NOT NULL,
        price_band INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS dishes (
        id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
        name TEXT NOT NULL, veg_type TEXT NOT NULL, jain_friendly INTEGER NOT NULL,
        spice_level INTEGER NOT NULL, allergens TEXT NOT NULL, price INTEGER NOT NULL,
        prep_minutes INTEGER NOT NULL, rating DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS users (
        id TEXT PRIMARY KEY, email TEXT UNIQUE, password_hash TEXT, name TEXT NOT NULL,
        diet TEXT NOT NULL, allergens TEXT NOT NULL, budget INTEGER,
        address TEXT NOT NULL, city TEXT NOT NULL,
        lat DOUBLE PRECISION NOT NULL, lng DOUBLE PRECISION NOT NULL,
        created_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS tokens (
        token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        expires_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS cart_items (
        user_id TEXT NOT NULL REFERENCES users(id), dish_id TEXT NOT NULL REFERENCES dishes(id),
        quantity INTEGER NOT NULL CHECK (quantity > 0), PRIMARY KEY (user_id, dish_id))""",
    """CREATE TABLE IF NOT EXISTS confirmations (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        fingerprint TEXT NOT NULL, step INTEGER NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL, used INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS orders (
        id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id),
        restaurant_id TEXT NOT NULL REFERENCES restaurants(id), items TEXT NOT NULL,
        total INTEGER NOT NULL, eta_minutes INTEGER NOT NULL, address TEXT NOT NULL,
        placed_at DOUBLE PRECISION NOT NULL, cancelled_at DOUBLE PRECISION)""",
    # The customer's own word that the food arrived. Its own table, so databases that are already
    # in use get it on the next start without changing the orders table.
    """CREATE TABLE IF NOT EXISTS receipts (
        order_id TEXT PRIMARY KEY REFERENCES orders(id), received_at DOUBLE PRECISION NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS chats (
        user_id TEXT PRIMARY KEY REFERENCES users(id), state TEXT NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS orders_by_user ON orders (user_id, placed_at)",
]


class Database:
    """One transaction. Commits if the block succeeds, rolls back if it raises."""

    def __init__(self, conn, postgres: bool):
        self.conn, self.postgres = conn, postgres

    def run(self, sql: str, params=()):
        return self.conn.execute(sql.replace("?", "%s") if self.postgres else sql, params)

    def many(self, sql: str, rows) -> None:
        self.conn.cursor().executemany(sql.replace("?", "%s") if self.postgres else sql, rows)

    def lock_user(self, user_id: str) -> None:
        """Make other requests that lock the same user wait until this transaction ends.

        Assistants send tool calls in parallel. Without this, two of them can read the same
        cart and overwrite each other's change.
        """
        if self.postgres:
            self.run("SELECT id FROM users WHERE id = ? FOR UPDATE", (user_id,))
        else:
            self.run("BEGIN IMMEDIATE")  # SQLite can only lock the whole database

    def one(self, sql: str, params=()) -> dict | None:
        row = self.run(sql, params).fetchone()
        return dict(row) if row else None

    def all(self, sql: str, params=()) -> list[dict]:
        return [dict(r) for r in self.run(sql, params).fetchall()]


@contextmanager
def transaction():
    postgres = bool(config.DATABASE_URL)
    if postgres:
        import psycopg
        from psycopg.rows import dict_row
        # No prepared statements: Neon's connection pooler may give us a different session each time.
        conn = psycopg.connect(config.DATABASE_URL, row_factory=dict_row, prepare_threshold=None, connect_timeout=15)
    else:
        conn = sqlite3.connect(config.SQLITE_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield Database(conn, postgres)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init() -> None:
    """Create tables and load the dataset. Safe to run on every start."""
    with transaction() as db:
        if db.postgres:  # several copies of the app may start at once; let them take turns
            db.run("SELECT pg_advisory_xact_lock(7001)")
        for statement in SCHEMA:
            db.run(statement)
        if db.one("SELECT COUNT(*) AS n FROM dishes")["n"]:
            return
        for table in ("restaurants", "dishes"):
            rows = json.loads((config.DATA_DIR / f"{table}.json").read_text(encoding="utf-8"))
            columns = list(rows[0])
            db.many(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                [tuple(_to_column(row[c]) for c in columns) for row in rows])


def _to_column(value):
    if isinstance(value, list):
        return json.dumps(value)
    return int(value) if isinstance(value, bool) else value


@lru_cache(maxsize=1)
def catalog() -> tuple[dict, dict]:
    """(restaurants, dishes) by id. The menu never changes at runtime, so read it once."""
    with transaction() as db:
        restaurants = {r["id"]: r for r in db.all("SELECT * FROM restaurants ORDER BY id")}
        dishes = {d["id"]: d for d in db.all("SELECT * FROM dishes ORDER BY id")}
    for r in restaurants.values():
        r["is_open"] = bool(r["is_open"])
    for d in dishes.values():
        d["jain_friendly"] = bool(d["jain_friendly"])
        d["allergens"] = json.loads(d["allergens"])
    return restaurants, dishes

"""Checks the database in DATABASE_URL step by step. Run: python -m scripts.check_database

Creates the tables and loads the dataset if needed. Never prints the password.
"""
import re
import time
from urllib.parse import urlsplit

from app import config, db, users


def safe(error) -> str:
    text = f"{type(error).__name__}: {error}"
    password = urlsplit(config.DATABASE_URL).password
    if password:
        text = text.replace(password, "<password>")
    return re.sub(r"postgres(ql)?://\S+", "<connection string>", text)


def step(label: str, work) -> bool:
    start = time.perf_counter()
    try:
        result = work()
    except Exception as error:
        print(f"FAILED {label} ({time.perf_counter() - start:.1f}s)\n  {safe(error)}")
        return False
    print(f"OK     {label} ({time.perf_counter() - start:.1f}s): {result}")
    return True


def connect():
    with db.transaction() as conn:
        return str(conn.one("SELECT version() AS v" if conn.postgres else "SELECT sqlite_version() AS v")["v"])[:40]


def load():
    db.init()
    restaurants, dishes = db.catalog()
    return f"{len(restaurants)} restaurants, {len(dishes)} dishes"


def new_user():
    token = users.create_eval_user({"diet": "veg", "allergens": ["peanut"], "city": "Pune", "budget": 500})
    return users.user_for_token(token)["diet"]


if __name__ == "__main__":
    print("Using", "Postgres" if config.DATABASE_URL else "SQLite, because DATABASE_URL is empty")
    all(step(*s) for s in (("connect", connect), ("create tables and load data", load), ("create a user", new_user)))

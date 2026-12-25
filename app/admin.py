"""The admin's view: every order, from which restaurant to which address, and what happened when.

This is the one place that reads across users, so it has its own key (ADMIN_KEY). A customer's token
never opens it, and it is switched off if no key is set.
"""
import hmac
import json

from . import config, orders
from .catalog import get_restaurant
from .db import transaction
from .errors import TwiggyError

LATEST = 200
MIN_KEY_LENGTH = 16


def check_key(key: str) -> None:
    if len(config.ADMIN_KEY) < MIN_KEY_LENGTH:
        raise TwiggyError("ADMIN_OFF", "The admin page is switched off. Set ADMIN_KEY to a secret of at least "
                                       f"{MIN_KEY_LENGTH} characters.", 404)
    if not hmac.compare_digest(key.encode(), config.ADMIN_KEY.encode()):
        raise TwiggyError("UNAUTHORIZED", "Wrong admin key", 401)


def order_log() -> dict:
    """The latest orders, newest first. Emails are left out: the page does not need them."""
    with transaction() as db:
        rows = db.all(
            "SELECT o.*, r.received_at, u.name AS customer, "
            "CASE WHEN u.email IS NULL THEN 0 ELSE 1 END AS has_account "
            "FROM orders o JOIN users u ON u.id = o.user_id LEFT JOIN receipts r ON r.order_id = o.id "
            "ORDER BY o.placed_at DESC LIMIT ?", (LATEST,))
    return {"limit": LATEST, "orders": [_entry(row) for row in rows]}


def _entry(row: dict) -> dict:
    restaurant = get_restaurant(row["restaurant_id"])
    return {"order_id": row["id"], "placed_at": row["placed_at"], "status": orders.status_of(row),
            "customer": row["customer"], "has_account": bool(row["has_account"]),
            "from": {"id": restaurant["id"], "name": restaurant["name"], "city": restaurant["city"]},
            "to": {"address": row["address"], "city": restaurant["city"]},  # orders never cross cities
            "items": [{"name": i["name"], "quantity": i["quantity"]} for i in json.loads(row["items"])],
            "total": row["total"], "eta_minutes": row["eta_minutes"],
            "received_at": row["received_at"], "log": orders.timeline(row)}

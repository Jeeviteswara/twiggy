"""Cart, two-step confirmation, orders and the delivery simulator."""
import hashlib
import json
import secrets
import time

from . import config, rules
from .catalog import get_dish, get_restaurant, order_problem
from .db import transaction
from .errors import TwiggyError

STAGES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
CANCELLABLE = ("PLACED", "ACCEPTED")


# ---------- cart ----------

def _check_can_order(user: dict, dish: dict) -> None:
    if problem := order_problem(user, dish, get_restaurant(dish["restaurant_id"])):
        raise problem


def _read_cart(db, user: dict) -> dict:
    rows = db.all("SELECT dish_id, quantity FROM cart_items WHERE user_id = ? ORDER BY dish_id", (user["id"],))
    items, restaurant = [], None
    for row in rows:
        dish = get_dish(row["dish_id"])
        restaurant = get_restaurant(dish["restaurant_id"])
        items.append({"dish_id": dish["id"], "name": dish["name"], "price": dish["price"],
                      "quantity": row["quantity"], "line_total": dish["price"] * row["quantity"],
                      "spice_level": dish["spice_level"], "allergens": dish["allergens"]})
    eta = (rules.eta_minutes(user, restaurant, max(get_dish(i["dish_id"])["prep_minutes"] for i in items))
           if items else None)
    return {"restaurant_id": restaurant["id"] if restaurant else None,
            "restaurant_name": restaurant["name"] if restaurant else None,
            "items": items, "total": sum(i["line_total"] for i in items),
            "eta_minutes": eta, "budget": user["budget"]}


def view_cart(user: dict) -> dict:
    with transaction() as db:
        return _read_cart(db, user)


def add_to_cart(user: dict, dish_id: str, quantity: int = 1, mode: str = "add",
                replace_cart: bool = False) -> dict:
    """mode='add' increases the quantity, mode='set' makes it exact (0 removes the dish)."""
    if mode not in ("add", "set"):
        raise TwiggyError("INVALID_MODE", "mode must be 'add' or 'set'")
    if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity < (0 if mode == "set" else 1):
        raise TwiggyError("INVALID_QUANTITY", "quantity must be a whole number, at least 1 (or 0 with mode 'set')")
    dish = get_dish(dish_id)
    removing = quantity == 0
    if not removing:
        _check_can_order(user, dish)
    with transaction() as db:
        db.lock_user(user["id"])
        cart = _read_cart(db, user)
        if not removing and cart["items"] and cart["restaurant_id"] != dish["restaurant_id"]:
            if not replace_cart:
                raise TwiggyError("DIFFERENT_RESTAURANT", f"Your cart is from {cart['restaurant_name']}. An order "
                                  "can only be from one restaurant. Replace the cart to switch.", 409)
            db.run("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
            cart["items"] = []
        current = next((i["quantity"] for i in cart["items"] if i["dish_id"] == dish["id"]), 0)
        new_quantity = quantity if mode == "set" else current + quantity
        if new_quantity > config.MAX_QUANTITY:
            raise TwiggyError("INVALID_QUANTITY", f"At most {config.MAX_QUANTITY} of one dish per order")
        if new_quantity == 0:
            db.run("DELETE FROM cart_items WHERE user_id = ? AND dish_id = ?", (user["id"], dish["id"]))
        else:
            db.run("INSERT INTO cart_items (user_id, dish_id, quantity) VALUES (?, ?, ?) "
                   "ON CONFLICT (user_id, dish_id) DO UPDATE SET quantity = excluded.quantity",
                   (user["id"], dish["id"], new_quantity))
        return _read_cart(db, user)


def clear_cart(user: dict) -> dict:
    with transaction() as db:
        db.lock_user(user["id"])
        db.run("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
        return _read_cart(db, user)


# ---------- confirmation ----------

def _checked_cart(db, user: dict) -> dict:
    """The cart, with every rule run again: the profile may have changed since adding."""
    cart = _read_cart(db, user)
    if not cart["items"]:
        raise TwiggyError("EMPTY_CART", "Your cart is empty.", 409)
    for item in cart["items"]:
        _check_can_order(user, get_dish(item["dish_id"]))
    return cart


def _fingerprint(user: dict, cart: dict) -> str:
    """Changes if the dishes, quantities, prices or delivery address change."""
    content = [[i["dish_id"], i["quantity"], i["price"]] for i in cart["items"]]
    return hashlib.sha256(json.dumps([content, user["address"], user["lat"], user["lng"]]).encode()).hexdigest()


def _second_confirmation_reasons(user: dict, total: int) -> list[str]:
    reasons = []
    if total > config.HIGH_VALUE_LIMIT:
        reasons.append(f"The total ₹{total} is above ₹{config.HIGH_VALUE_LIMIT}.")
    if user["budget"] is not None and total > user["budget"]:
        reasons.append(f"The total ₹{total} is above your budget of ₹{user['budget']}.")
    return reasons


def _new_confirmation(db, user: dict, fingerprint: str, step: int) -> dict:
    """Issue an id and cancel older ones, so only the latest preview can be confirmed."""
    db.run("UPDATE confirmations SET used = 1 WHERE user_id = ? AND used = 0", (user["id"],))
    confirmation_id = "CNF_" + secrets.token_urlsafe(16)
    expires_at = time.time() + config.CONFIRMATION_TTL_SECONDS
    db.run("INSERT INTO confirmations (id, user_id, fingerprint, step, expires_at) VALUES (?, ?, ?, ?, ?)",
           (confirmation_id, user["id"], fingerprint, step, expires_at))
    return {"confirmation_id": confirmation_id, "expires_in_seconds": int(config.CONFIRMATION_TTL_SECONDS)}


def preview_order(user: dict) -> dict:
    with transaction() as db:
        db.lock_user(user["id"])
        cart = _checked_cart(db, user)
        reasons = _second_confirmation_reasons(user, cart["total"])
        return {**cart, "address": user["address"], **_new_confirmation(db, user, _fingerprint(user, cart), 1),
                "needs_second_confirmation": bool(reasons),
                "warnings": reasons + rules.allergen_warnings(user)}


def place_order(user: dict, confirmation_id: str) -> dict:
    """Turn a confirmed preview into an order.

    For an expensive cart the first call places nothing: it returns a second id,
    so the user really is asked twice.
    """
    with transaction() as db:
        db.lock_user(user["id"])
        # Claiming the id and checking it are one statement, so two calls at once can't both win.
        claimed = db.run("UPDATE confirmations SET used = 1 WHERE id = ? AND user_id = ? AND used = 0 "
                         "AND expires_at > ?", (str(confirmation_id), user["id"], time.time())).rowcount
        if claimed != 1:
            raise TwiggyError("INVALID_CONFIRMATION", "This confirmation id is missing, expired or already used. "
                              "Preview the order again.", 409)
        confirmation = db.one("SELECT fingerprint, step FROM confirmations WHERE id = ?", (str(confirmation_id),))
        cart = _checked_cart(db, user)
        fingerprint = _fingerprint(user, cart)
        if fingerprint != confirmation["fingerprint"]:
            raise TwiggyError("CART_CHANGED", "The cart or address changed after the preview. "
                              "Preview the order again.", 409)
        reasons = _second_confirmation_reasons(user, cart["total"])
        if reasons and confirmation["step"] == 1:
            return {"status": "NEEDS_SECOND_CONFIRMATION", "order": None, "reasons": reasons,
                    "message": "No order was placed. Ask the user to confirm this amount again, then call "
                               "place_order with the new confirmation id.",
                    **_new_confirmation(db, user, fingerprint, 2)}
        order_id = "ORD_" + secrets.token_hex(6)
        db.run("INSERT INTO orders (id, user_id, restaurant_id, items, total, eta_minutes, address, placed_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
               (order_id, user["id"], cart["restaurant_id"], json.dumps(cart["items"]), cart["total"],
                cart["eta_minutes"], user["address"], time.time()))
        db.run("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
        return {"status": "PLACED", "order": _order_view(_find_order(db, user, order_id)), "reasons": [],
                "message": "Order placed.", "confirmation_id": None, "expires_in_seconds": None}


# ---------- orders and simulator ----------

def status_of(order: dict, now: float | None = None) -> str:
    """The simulator: status is worked out from the clock.

    With no background job there is nothing to crash or restart, and it keeps
    working on hosts that put the app to sleep.
    """
    if order["cancelled_at"]:
        return "CANCELLED"
    elapsed = (now or time.time()) - order["placed_at"]
    return STAGES[min(int(elapsed // config.ORDER_STAGE_SECONDS), len(STAGES) - 1)]


def timeline(order: dict) -> list[dict]:
    """When the order reached each stage, worked out from the clock like the status itself."""
    end = order["cancelled_at"] or time.time()
    log = [{"event": stage, "at": order["placed_at"] + i * config.ORDER_STAGE_SECONDS} for i, stage in enumerate(STAGES)]
    log = [entry for entry in log if entry["at"] <= end]
    if order["cancelled_at"]:
        log.append({"event": "CANCELLED", "at": order["cancelled_at"]})
    if order.get("received_at"):
        log.append({"event": "RECEIVED", "at": order["received_at"]})
    return log


_ORDERS = "SELECT o.*, r.received_at FROM orders o LEFT JOIN receipts r ON r.order_id = o.id WHERE o.user_id = ?"


def _find_order(db, user: dict, order_id: str | None) -> dict:
    if order_id:
        order = db.one(f"{_ORDERS} AND o.id = ?", (user["id"], str(order_id)))
    else:
        order = db.one(f"{_ORDERS} ORDER BY o.placed_at DESC LIMIT 1", (user["id"],))
    if not order:
        # Same answer for "does not exist" and "belongs to someone else".
        raise TwiggyError("ORDER_NOT_FOUND", "No such order.", 404)
    return order


def _order_view(order: dict) -> dict:
    status = status_of(order)
    return {"order_id": order["id"], "status": status, "can_cancel": status in CANCELLABLE,
            "restaurant_id": order["restaurant_id"],
            "restaurant_name": get_restaurant(order["restaurant_id"])["name"],
            "items": json.loads(order["items"]), "total": order["total"],
            "eta_minutes": order["eta_minutes"], "address": order["address"], "placed_at": order["placed_at"],
            "received": order["received_at"] is not None}


def track_order(user: dict, order_id: str | None = None) -> dict:
    """Without an id, the user's latest order."""
    with transaction() as db:
        return _order_view(_find_order(db, user, order_id))


def list_orders(user: dict) -> list[dict]:
    with transaction() as db:
        return [_order_view(o) for o in db.all(
            f"{_ORDERS} ORDER BY o.placed_at DESC LIMIT 20", (user["id"],))]


def confirm_received(user: dict, order_id: str) -> dict:
    """The customer says the food arrived. Pressing it twice changes nothing.

    DELIVERED stays the last status, as the brief defines it: that is what the restaurant's side
    says, and this is what the customer says.
    """
    with transaction() as db:
        order = _find_order(db, user, order_id)
        status = status_of(order)
        if status != "DELIVERED":
            raise TwiggyError("NOT_DELIVERED", f"The order is {status}, so it can't be confirmed as received.", 409)
        db.run("INSERT INTO receipts (order_id, received_at) VALUES (?, ?) ON CONFLICT (order_id) DO NOTHING",
               (order["id"], time.time()))
        return _order_view(_find_order(db, user, order["id"]))


def usual(user: dict) -> list[dict]:
    """What the user orders most, per restaurant, best first. Cancelled orders do not count.

    Dishes that no longer fit the user's diet, allergies or city are left out.
    """
    with transaction() as db:
        past = db.all("SELECT restaurant_id, items FROM orders WHERE user_id = ? AND cancelled_at IS NULL "
                      "ORDER BY placed_at DESC LIMIT 50", (user["id"],))
    times: dict[tuple, int] = {}  # keeps the newest first, which decides ties
    for order in past:
        basket = tuple(sorted((i["dish_id"], i["quantity"]) for i in json.loads(order["items"])))
        times[basket] = times.get(basket, 0) + 1
    result, seen = [], set()
    for basket, count in sorted(times.items(), key=lambda item: -item[1]):
        dishes = [(get_dish(dish_id), quantity) for dish_id, quantity in basket]
        restaurant = get_restaurant(dishes[0][0]["restaurant_id"])
        if restaurant["id"] in seen or any(order_problem(user, d, restaurant) for d, _ in dishes):
            continue
        seen.add(restaurant["id"])
        result.append({"restaurant_name": restaurant["name"], "times": count,
                       "items": [{"dish_id": d["id"], "name": d["name"], "quantity": q} for d, q in dishes]})
    return result[:5]


def cancel_order(user: dict, order_id: str) -> dict:
    if not order_id:
        raise TwiggyError("ORDER_NOT_FOUND", "An order id is needed to cancel.", 404)
    with transaction() as db:
        db.lock_user(user["id"])
        order = _find_order(db, user, order_id)
        status = status_of(order)
        if status not in CANCELLABLE:
            raise TwiggyError("CANNOT_CANCEL", f"The order is {status} and can no longer be cancelled.", 409)
        db.run("UPDATE orders SET cancelled_at = ? WHERE id = ?", (time.time(), order["id"]))
        return _order_view(_find_order(db, user, order["id"]))

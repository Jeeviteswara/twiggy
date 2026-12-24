"""Accounts, passwords and bearer tokens."""
import hashlib
import hmac
import json
import re
import secrets
import time

from . import config, rules
from .db import transaction
from .errors import TwiggyError

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def _hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    return f"{salt.hex()}${hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT).hex()}"


def _password_matches(password: str, stored: str) -> bool:
    salt = bytes.fromhex(stored.split("$")[0])
    return hmac.compare_digest(_hash_password(password, salt), stored)


# Checked when the email is unknown, so response time does not reveal who has an account.
_DUMMY_HASH = _hash_password(secrets.token_hex(8))


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _clean_profile(data: dict) -> dict:
    budget = data.get("budget")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float)) or budget <= 0):
        raise TwiggyError("INVALID_BUDGET", "budget must be a positive number of rupees")
    city = rules.normalise_city(data.get("city"))
    lat, lng = data.get("lat"), data.get("lng")
    if lat is None or lng is None:
        lat, lng = rules.CITY_CENTRES[city]
    elif not all(isinstance(v, (int, float)) for v in (lat, lng)) or \
            rules.distance_km(lat, lng, *rules.CITY_CENTRES[city]) > 60:
        raise TwiggyError("INVALID_LOCATION", f"That location is not in {city}. Choose the right city, or remove the location.")
    address = str(data.get("address") or "").strip()
    if not address or address.startswith("City centre, "):  # our own placeholder follows the city
        address = f"City centre, {city}"
    return {
        "name": str(data.get("name") or "Guest")[:80],
        "diet": rules.normalise_diet(data.get("diet")),
        "allergens": rules.normalise_allergens(data.get("allergens")),
        "budget": int(budget) if budget is not None else None,
        "address": address[:300],
        "city": city, "lat": lat, "lng": lng,
    }


def _insert_user(db, profile: dict, email=None, password_hash=None) -> str:
    user_id = "U" + secrets.token_hex(8)
    row = {**profile, "allergens": json.dumps(profile["allergens"]), "id": user_id,
           "email": email, "password_hash": password_hash, "created_at": time.time()}
    db.run(f"INSERT INTO users ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    return user_id


def _issue_token(db, user_id: str) -> str:
    """Only the hash is stored, so a leaked database does not leak working tokens."""
    token = "twg_" + secrets.token_urlsafe(32)
    db.run("INSERT INTO tokens (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
           (_token_hash(token), user_id, time.time() + config.TOKEN_TTL_SECONDS))
    return token


def sign_up(data: dict) -> str:
    email, password = str(data.get("email") or "").strip().lower(), str(data.get("password") or "")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise TwiggyError("INVALID_EMAIL", "Enter a valid email address")
    if not 8 <= len(password) <= 200:
        raise TwiggyError("WEAK_PASSWORD", "Password must be 8 to 200 characters")
    profile = _clean_profile(data)
    password_hash = _hash_password(password)
    with transaction() as db:
        if db.one("SELECT id FROM users WHERE email = ?", (email,)):
            raise TwiggyError("EMAIL_TAKEN", "An account with this email already exists", 409)
        return _issue_token(db, _insert_user(db, profile, email, password_hash))


def log_in(data: dict) -> str:
    email, password = str(data.get("email") or "").strip().lower(), str(data.get("password") or "")[:200]
    with transaction() as db:
        user = db.one("SELECT id, password_hash FROM users WHERE email = ?", (email,))
        matches = _password_matches(password, user["password_hash"] if user else _DUMMY_HASH)
        if not user or not matches:
            raise TwiggyError("BAD_LOGIN", "Wrong email or password", 401)
        return _issue_token(db, user["id"])


def create_eval_user(data: dict) -> str:
    """Contract endpoint: a fresh user with the given profile, and a token for it."""
    profile = _clean_profile(data)
    with transaction() as db:
        return _issue_token(db, _insert_user(db, profile))


def user_for_token(token: str) -> dict:
    with transaction() as db:
        user = db.one("SELECT u.* FROM users u JOIN tokens t ON t.user_id = u.id "
                      "WHERE t.token_hash = ? AND t.expires_at > ?", (_token_hash(token), time.time()))
    if not user:
        raise TwiggyError("UNAUTHORIZED", "Missing, invalid or expired token", 401)
    user.pop("password_hash")
    user["allergens"] = json.loads(user["allergens"])
    return user


def profile_view(user: dict) -> dict:
    """`exact_location` is false while delivery times are measured from the city centre."""
    return {**user, "exact_location": (user["lat"], user["lng"]) != rules.CITY_CENTRES[user["city"]]}


def update_profile(user: dict, changes: dict) -> dict:
    allowed = {"name", "diet", "allergens", "budget", "address", "city", "lat", "lng"}
    merged = {k: user[k] for k in allowed} | {k: v for k, v in changes.items() if k in allowed}
    if changes.get("city", user["city"]) != user["city"] and not {"lat", "lng"} <= changes.keys():
        merged["lat"] = merged["lng"] = None  # old coordinates belong to the old city
    profile = _clean_profile(merged)
    row = {**profile, "allergens": json.dumps(profile["allergens"])}
    with transaction() as db:
        db.run(f"UPDATE users SET {', '.join(f'{k} = ?' for k in row)} WHERE id = ?",
               (*row.values(), user["id"]))
    return {**user, **profile}

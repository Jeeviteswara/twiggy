import json

import pytest

from app import config
from app.admin import check_key
from app.errors import TwiggyError
from tests.test_commerce import dish_where

KEY = "a-long-secret-for-tests"


@pytest.fixture
def admin(http, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_KEY", KEY)
    return lambda key=KEY: http.get("/api/admin/orders", headers={"Authorization": f"Bearer {key}"})


def order(call, **profile):
    call("PATCH", "/api/profile", profile)
    call("POST", "/api/cart/items", {"dish_id": dish_where()["id"], "quantity": 2})
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    return call("POST", "/api/orders", {"confirmation_id": cid}).json()["order"]["order_id"]


def test_only_the_admin_key_opens_it(http, admin):
    customer = http.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Pune"}).json()["token"]
    for wrong in ("", "nope", KEY[:-1], KEY + "x", customer):
        assert admin(wrong).status_code == 401, wrong
    with pytest.raises(TwiggyError):
        check_key("ключ")  # letters outside ASCII must be refused, not crash
    assert http.get("/api/admin/orders").status_code == 401
    assert admin().status_code == 200


@pytest.mark.parametrize("key", ["", "short"])
def test_off_without_a_proper_key(admin, monkeypatch, key):
    monkeypatch.setattr(config, "ADMIN_KEY", key)
    assert admin(key).status_code == 404


def test_log_shows_every_customer(login, admin, monkeypatch):
    asha, ravi = login(), login()
    first, second = order(asha, name="Asha", address="12 MG Road"), order(ravi, name="Ravi", address="Indiranagar")
    ravi("POST", f"/api/orders/{second}/cancel")
    entries = {o["order_id"]: o for o in admin().json()["orders"]}
    a, r = entries[first], entries[second]
    assert (a["customer"], a["to"]["address"], a["from"]["name"]) == ("Asha", "12 MG Road", "Chaat Hub 1")
    assert a["items"][0]["quantity"] == 2 and a["status"] == "PLACED" and a["received_at"] is None
    assert [e["event"] for e in r["log"]] == ["PLACED", "CANCELLED"] and not r["has_account"]

    monkeypatch.setattr(config, "ORDER_STAGE_SECONDS", 0.0001)
    asha("POST", f"/api/orders/{first}/received")
    done = next(o for o in admin().json()["orders"] if o["order_id"] == first)
    assert [e["event"] for e in done["log"]] == [
        "PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED", "RECEIVED"]
    assert done["received_at"] and [e["at"] for e in done["log"]] == sorted(e["at"] for e in done["log"])


def test_no_private_account_data(http, admin):
    text = json.dumps(admin().json())
    assert not any(word in text for word in ("email", "password", "token", "allergens"))
    page = http.get("/admin")
    assert page.status_code == 200 and page.headers["x-robots-tag"] == "noindex" and KEY not in page.text

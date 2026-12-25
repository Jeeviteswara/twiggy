import secrets

from app import config, orders, rules
from app.db import catalog


def dish_where(city="Bengaluru", is_open=True, **want):
    restaurants, dishes = catalog()
    for d in dishes.values():
        r = restaurants[d["restaurant_id"]]
        if r["city"] == city and r["is_open"] == is_open and all(
                (v in d[k] if k == "allergens" else d[k] == v) for k, v in want.items()):
            return d
    raise AssertionError(f"no dish for {want}")


def add(call, dish, **extra):
    return call("POST", "/api/cart/items", {"dish_id": dish["id"], **extra})


def code(response):
    return response.json()["error"]["code"]


# ---------- auth ----------

def test_signup_login_and_profile(http):
    name = secrets.token_hex(6)
    body = {"email": f"{name.upper()}@x.in", "password": "longenough", "diet": "jain", "city": "Pune", "allergens": ["nuts"]}
    assert http.post("/api/signup", json=body).status_code == 201
    assert http.post("/api/signup", json=body).status_code == 409
    assert http.post("/api/login", json={"email": f"{name}@x.in", "password": "wrong"}).status_code == 401
    token = http.post("/api/login", json={"email": f"{name}@x.in", "password": "longenough"}).json()["token"]
    profile = http.get("/api/profile", headers={"Authorization": f"Bearer {token}"}).json()
    assert profile["allergens"] == ["peanut", "tree_nut"]
    assert "password_hash" not in profile


def test_no_token_no_entry(http):
    assert http.get("/api/cart").status_code == 401
    assert http.get("/api/cart", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_users_cannot_see_each_other(login):
    a, b = login(), login()
    add(a, dish_where())
    assert b("GET", "/api/cart").json()["items"] == []
    cid = a("POST", "/api/orders/preview").json()["confirmation_id"]
    add(b, dish_where())
    assert code(b("POST", "/api/orders", {"confirmation_id": cid})) == "INVALID_CONFIRMATION"
    order_id = a("POST", "/api/orders", {"confirmation_id": cid}).json()["order"]["order_id"]
    assert b("GET", f"/api/orders/{order_id}").status_code == 404
    assert b("POST", f"/api/orders/{order_id}/cancel").status_code == 404


# ---------- diet and allergens ----------

def test_every_dish_against_every_diet():
    _, dishes = catalog()
    for d in dishes.values():
        ok = {diet: rules.dish_problem({"diet": diet, "allergens": []}, d) is None for diet in rules.DIETS}
        assert ok["nonveg"]
        assert ok["veg"] == (d["veg_type"] == "veg")
        assert ok["eggetarian"] == (d["veg_type"] in ("veg", "egg"))
        assert ok["jain"] == (d["veg_type"] == "veg" and d["jain_friendly"])


def test_cart_blocks_allergens_and_diet(login):
    assert code(add(login(allergens=["Peanuts"]), dish_where(allergens="peanut"))) == "ALLERGEN_BLOCKED"
    assert code(add(login(diet="veg"), dish_where(veg_type="nonveg"))) == "DIET_BLOCKED"
    assert code(add(login(diet="jain"), dish_where(veg_type="veg", jain_friendly=False))) == "DIET_BLOCKED"
    assert add(login(diet="eggetarian"), dish_where(veg_type="egg")).status_code == 200


def test_allergen_the_dataset_does_not_label(login):
    fish = next(d for d in catalog()[1].values() if d["name"] == "Fish Fry")
    assert rules.dish_problem({"diet": "nonveg", "allergens": ["fish"]}, fish).code == "ALLERGEN_BLOCKED"
    call = login(allergens=["sesame"])
    add(call, dish_where())
    assert "sesame" in " ".join(call("POST", "/api/orders/preview").json()["warnings"])


def test_new_allergy_blocks_a_dish_already_in_the_cart(login):
    call = login()
    add(call, dish_where(allergens="dairy"))
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    call("PATCH", "/api/profile", {"allergens": ["dairy"]})
    assert code(call("POST", "/api/orders", {"confirmation_id": cid})) == "ALLERGEN_BLOCKED"


# ---------- search ----------

def test_search_filters(login):
    call = login(diet="veg", allergens=["peanut"])
    data = call("GET", "/api/restaurants?max_price=300&max_eta=30&min_spice=3&min_rating=3.5&limit=20").json()
    assert data["total"] > 0
    for r in data["restaurants"]:
        assert r["city"] == "Bengaluru" and r["is_open"] and r["rating"] >= 3.5
        assert "description" not in r
        for d in r["dishes"]:
            assert d["price"] <= 300 and d["eta_minutes"] <= 30 and d["spice_level"] >= 3
            assert d["veg_type"] == "veg" and "peanut" not in d["allergens"]


def test_search_explains_what_it_hid(login):
    data = login(city="Chennai", allergens=["shellfish"])("GET", "/api/restaurants?q=prawn curry").json()
    assert data["total"] == 0 and data["hidden_for_allergy"] > 0


def test_query_does_not_mix_dish_and_restaurant_words(login):
    for city in rules.CITY_CENTRES:
        data = login(city=city)("GET", "/api/restaurants?q=chicken biryani&limit=20").json()
        for r in data["restaurants"]:
            assert all("Chicken Biryani" in d["name"] for d in r["dishes"])


def test_describing_words_in_a_query_become_filters(login):
    call = login(city="Pune")
    dishes = lambda q: [d for r in call("GET", f"/api/restaurants?limit=20&q={q}").json()["restaurants"] for d in r["dishes"]]
    for query in ("jain", "jain food", "Jain meal"):
        assert dishes(query) and all(d["jain_friendly"] for d in dishes(query))
    assert dishes("gluten free") and all("gluten" not in d["allergens"] for d in dishes("gluten free"))
    assert dishes("vegetarian dinner without dairy")
    assert all(d["veg_type"] == "veg" and "dairy" not in d["allergens"] for d in dishes("vegetarian dinner without dairy"))
    assert dishes("spicy food") and all(d["spice_level"] >= 3 for d in dishes("spicy food"))
    assert dishes("veg manchurian") and all("Manchurian" in d["name"] for d in dishes("veg manchurian"))
    assert dishes("sushi") == [], "an unknown dish must stay not found"


def test_excluded_words(login):
    from app import catalog as menus
    user = {"diet": "veg", "allergens": [], "city": "Pune", "lat": 18.5116, "lng": 73.8745}
    found = menus.search(user, max_spice=2, exclude_words=["paneer"], limit=20)["restaurants"]
    assert found and not any("Paneer" in d["name"] for r in found for d in r["dishes"])


def test_empty_cuisine_is_not_reported_as_empty_city(login):
    call = login(diet="jain", allergens=["gluten"])  # in Bengaluru, which has no Healthy restaurant
    for path, reason in (("cuisine=Healthy", "no open Healthy restaurant"),
                         ("cuisine=Chinese&q=dosa", "Other cuisines were not searched")):
        data = call("GET", f"/api/restaurants?{path}").json()
        assert data["total"] == 0 and data["alternatives"]
        assert reason in data["note"] and "without the cuisine" in data["note"]


def test_eta_is_prep_plus_travel():
    here = {"lat": 12.9, "lng": 77.5}
    assert rules.eta_minutes(here, here, 15) == 15
    assert rules.eta_minutes(here, {"lat": 13.0, "lng": 77.5}, 15) == 42  # 11.1 km at 25 km/h


# ---------- cart ----------

def test_add_set_remove_and_switch(login):
    call = login()
    first = dish_where()
    other = next(d for d in catalog()[1].values() if d["restaurant_id"] != first["restaurant_id"]
                 and catalog()[0][d["restaurant_id"]]["city"] == "Bengaluru"
                 and catalog()[0][d["restaurant_id"]]["is_open"])
    add(call, first)
    assert add(call, first).json()["items"][0]["quantity"] == 2
    assert add(call, first, quantity=5, mode="set").json()["total"] == 5 * first["price"]
    assert code(add(call, other)) == "DIFFERENT_RESTAURANT"
    assert [i["dish_id"] for i in add(call, other, replace_cart=True).json()["items"]] == [other["id"]]
    assert add(call, other, quantity=0, mode="set").json()["items"] == []
    for bad in (0, -1, 1.5, "2", True, 51):
        assert code(add(call, first, quantity=bad)) == "INVALID_QUANTITY"


def test_closed_and_far_restaurants(login):
    assert code(add(login(), dish_where(is_open=False))) == "RESTAURANT_CLOSED"
    assert code(add(login(city="Mumbai"), dish_where())) == "OUT_OF_AREA"


# ---------- confirmation ----------

def test_order_needs_a_fresh_matching_confirmation(login, monkeypatch):
    call, dish = login(), dish_where()
    place = lambda cid: call("POST", "/api/orders", {"confirmation_id": cid})
    preview = lambda: call("POST", "/api/orders/preview").json()["confirmation_id"]
    assert code(call("POST", "/api/orders/preview")) == "EMPTY_CART"
    add(call, dish)
    assert code(place("CNF_made_up")) == "INVALID_CONFIRMATION"
    assert code(place(None)) == "INVALID_CONFIRMATION"

    cid = preview()
    add(call, dish)
    assert code(place(cid)) == "CART_CHANGED"

    old, new = preview(), preview()
    assert code(place(old)) == "INVALID_CONFIRMATION"

    call("PATCH", "/api/profile", {"address": "221B Baker Street"})
    assert code(place(new)) == "CART_CHANGED"

    monkeypatch.setattr(config, "CONFIRMATION_TTL_SECONDS", -1)
    assert code(place(preview())) == "INVALID_CONFIRMATION"
    monkeypatch.undo()

    cid = preview()
    assert place(cid).json()["status"] == "PLACED"
    assert code(place(cid)) == "INVALID_CONFIRMATION"
    assert call("GET", "/api/cart").json()["items"] == []


def test_above_2000_asks_twice(login):
    call, dish = login(), dish_where()
    add(call, dish, quantity=2000 // dish["price"] + 1)
    preview = call("POST", "/api/orders/preview").json()
    assert preview["needs_second_confirmation"]
    first = call("POST", "/api/orders", {"confirmation_id": preview["confirmation_id"]}).json()
    assert first["status"] == "NEEDS_SECOND_CONFIRMATION"
    assert call("GET", "/api/orders").json() == []
    second = call("POST", "/api/orders", {"confirmation_id": first["confirmation_id"]}).json()
    assert second["status"] == "PLACED"


def test_over_budget_asks_twice(login):
    dish = dish_where()
    call = login(budget=dish["price"] - 1)
    add(call, dish)
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    assert call("POST", "/api/orders", {"confirmation_id": cid}).json()["status"] == "NEEDS_SECOND_CONFIRMATION"


# ---------- lifecycle ----------

def test_simulator_and_cancel(login):
    order = {"placed_at": 1000.0, "cancelled_at": None}
    step = config.ORDER_STAGE_SECONDS
    seen = [orders.status_of(order, 1000 + step * n + 1) for n in range(6)]
    assert seen == [*orders.STAGES, "DELIVERED"]

    call = login()
    add(call, dish_where())
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    order_id = call("POST", "/api/orders", {"confirmation_id": cid}).json()["order"]["order_id"]
    assert call("POST", f"/api/orders/{order_id}/cancel").json()["status"] == "CANCELLED"
    assert code(call("POST", f"/api/orders/{order_id}/cancel")) == "CANNOT_CANCEL"


def test_customer_confirms_the_delivery(login, monkeypatch):
    call, stranger = login(), login()
    add(call, dish_where())
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    path = f"/api/orders/{call('POST', '/api/orders', {'confirmation_id': cid}).json()['order']['order_id']}"
    assert code(call("POST", f"{path}/received")) == "NOT_DELIVERED"
    monkeypatch.setattr(config, "ORDER_STAGE_SECONDS", 0.0001)
    assert call("GET", path).json()["received"] is False
    assert stranger("POST", f"{path}/received").status_code == 404
    for _press in range(2):
        order = call("POST", f"{path}/received").json()
        assert order["received"] is True and order["status"] == "DELIVERED"
    assert call("GET", "/api/orders").json()[0]["received"] is True


def test_cancelled_order_cannot_be_received(login):
    call = login()
    add(call, dish_where())
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    path = f"/api/orders/{call('POST', '/api/orders', {'confirmation_id': cid}).json()['order']['order_id']}"
    call("POST", f"{path}/cancel")
    assert code(call("POST", f"{path}/received")) == "NOT_DELIVERED"


def test_cannot_cancel_once_cooking(login, monkeypatch):
    call = login()
    add(call, dish_where())
    cid = call("POST", "/api/orders/preview").json()["confirmation_id"]
    order_id = call("POST", "/api/orders", {"confirmation_id": cid}).json()["order"]["order_id"]
    monkeypatch.setattr(orders, "status_of", lambda *_: "PREPARING")
    assert code(call("POST", f"/api/orders/{order_id}/cancel")) == "CANNOT_CANCEL"

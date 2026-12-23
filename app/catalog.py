"""Restaurant search and menus, always seen through one user's profile."""
import re

from . import rules
from .db import catalog
from .errors import TwiggyError


def get_restaurant(restaurant_id: str) -> dict:
    restaurant = catalog()[0].get(str(restaurant_id).strip().upper())
    if not restaurant:
        raise TwiggyError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}", 404)
    return restaurant


def get_dish(dish_id: str) -> dict:
    dish = catalog()[1].get(str(dish_id).strip().upper())
    if not dish:
        raise TwiggyError("DISH_NOT_FOUND", f"No dish with id {dish_id}", 404)
    return dish


def dish_view(user: dict, dish: dict, restaurant: dict) -> dict:
    problem = rules.dish_problem(user, dish)
    return {**{k: dish[k] for k in ("id", "name", "price", "veg_type", "jain_friendly", "spice_level",
                                    "allergens", "prep_minutes", "rating")},
            "eta_minutes": rules.eta_minutes(user, restaurant, dish["prep_minutes"]),
            "can_order": problem is None,
            "blocked_reason": problem.message if problem else None}


def restaurant_view(restaurant: dict) -> dict:
    """No `description`: it is untrusted text and some of it is prompt injection."""
    return {k: restaurant[k] for k in ("id", "name", "city", "cuisine", "rating", "open_hours",
                                       "is_open", "price_band")}


def _words(text: str) -> list[str]:
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", text.lower())]


def _matches(query: list[str], text: str) -> bool:
    """Every query word must start some word in the text; numbers must match exactly."""
    words = _words(text)
    return all(any(w == q if q.isdigit() else w.startswith(q) for w in words) for q in query)


# Words people put in a search that describe the meal and never appear in a dish or restaurant name.
_FILLER = {"food", "dish", "dishe", "meal", "thing", "something", "anything", "some", "good", "nice", "best", "cheap",
           "tasty", "breakfast", "lunch", "dinner", "snack", "with", "without", "for", "and", "the", "a", "an", "in",
           "of", "option", "item", "pure"}


def _read_query(query: str) -> dict:
    """Split a search like "spicy jain food, gluten free" into a name to look for and real filters.

    Without this, "jain" is looked up as a dish name, and nothing is called that.
    """
    text = query.lower()
    found = {"exclude_allergens": rules.avoided_allergens(text), "diet": None, "min_spice": None, "max_spice": None}
    text = re.sub(r"\bnon[\s-]*veg(etarian)?\b", " ", rules.AVOID.sub(" ", text))
    words = [w for w in _words(text) if w not in _FILLER]
    if "jain" in words:
        found["diet"] = "jain"
    elif "vegetarian" in words or words == ["veg"]:  # "veg biryani" stays a name: there is a Veg Dum Biryani
        found["diet"] = "veg"
    if "spicy" in words:
        found["min_spice"] = 3
    elif {"mild", "light"} & set(words):
        found["max_spice"] = 1
    described = {"jain", "vegetarian", "spicy", "mild", "light"} | ({"veg"} if words == ["veg"] else set())
    return {**found, "words": [w for w in words if w not in described]}


def search(user: dict, query: str = "", cuisine: str | None = None, veg_only: bool = False,
           min_price: int | None = None, max_price: int | None = None, min_rating: float | None = None,
           max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
           include_closed: bool = False, limit: int = 10, diet: str | None = None,
           exclude_allergens: list[str] | None = None, exclude_words: list[str] | None = None,
           dishes_per_restaurant: int = 5) -> dict:
    """Restaurants in the user's city with the dishes that match and are safe for them."""
    asked = _read_query(query or "")
    user = rules.tighten(rules.tighten(user, diet, exclude_allergens), asked["diet"], asked["exclude_allergens"])
    min_spice = asked["min_spice"] if min_spice is None else min_spice
    max_spice = asked["max_spice"] if max_spice is None else max_spice
    restaurants, dishes = catalog()
    query_words, cuisine_words = asked["words"], _words(cuisine or "")
    unwanted = [words for w in exclude_words or [] if (words := _words(w))]
    found: dict[str, list[dict]] = {}
    hidden: dict[str, int] = {}
    for dish in dishes.values():
        r = restaurants[dish["restaurant_id"]]
        if (r["city"] != user["city"]
                or (not r["is_open"] and not include_closed)
                or (min_rating is not None and r["rating"] < min_rating)
                or (cuisine_words and not _matches(cuisine_words, r["cuisine"]))
                or (veg_only and dish["veg_type"] != "veg")
                or (min_price is not None and dish["price"] < min_price)
                or (max_price is not None and dish["price"] > max_price)
                or (min_spice is not None and dish["spice_level"] < min_spice)
                or (max_spice is not None and dish["spice_level"] > max_spice)
                # The whole query must fit the dish, or the restaurant. Mixing the two would let
                # "chicken biryani" match a chicken roll sold at "Biryani Hub".
                or any(_matches(words, dish["name"]) for words in unwanted)
                or not (_matches(query_words, dish["name"])
                        or _matches(query_words, f"{r['name']} {r['cuisine']}"))):
            continue
        view = dish_view(user, dish, r)
        if max_eta_minutes is not None and view["eta_minutes"] > max_eta_minutes:
            continue
        if not view["can_order"]:
            code = rules.dish_problem(user, dish).code
            hidden[code] = hidden.get(code, 0) + 1
            continue
        found.setdefault(r["id"], []).append(view)

    results = []
    for restaurant_id, matches in found.items():
        matches.sort(key=lambda d: (-d["rating"], d["price"]))
        results.append({**restaurant_view(restaurants[restaurant_id]),
                        "matching_dishes": len(matches), "dishes": matches[:dishes_per_restaurant]})
    results.sort(key=lambda r: (-r["dishes"][0]["rating"], -r["rating"], r["id"]))
    return {"total": len(results), "restaurants": results[:max(1, min(limit, 20))],
            # Lets the agent say "there is prawn curry, but you are allergic" honestly.
            "hidden_for_allergy": hidden.get("ALLERGEN_BLOCKED", 0),
            "hidden_for_diet": hidden.get("DIET_BLOCKED", 0),
            "note": None if results else _nothing_found(user["city"], query, cuisine, hidden),
            # Real dishes to offer instead, so an assistant has no reason to make one up.
            "alternatives": [] if results else _alternatives(user, max_price, max_eta_minutes, cuisine, veg_only, unwanted)}


def _alternatives(user: dict, max_price: int | None, max_eta_minutes: int | None, cuisine: str | None,
                  veg_only: bool, unwanted: list[list[str]]) -> list[dict]:
    """The best safe dishes within the same price and time, from the same cuisine if there are any."""
    for wanted_cuisine in ([cuisine, None] if cuisine else [None]):
        options = {}
        for r in catalog()[0].values():
            if r["city"] != user["city"] or not r["is_open"] or (
                    wanted_cuisine and not _matches(_words(wanted_cuisine), r["cuisine"])):
                continue
            for dish in menu(user, r["id"])["dishes"]:
                if (dish["can_order"] and not any(_matches(words, dish["name"]) for words in unwanted) and (max_price is None or dish["price"] <= max_price)
                        and (max_eta_minutes is None or dish["eta_minutes"] <= max_eta_minutes)
                        and (not veg_only or dish["veg_type"] == "veg")):
                    kind = dish["name"].split(" (")[0]  # one suggestion per dish, not three sizes of it
                    if kind not in options or dish["rating"] > options[kind]["rating"]:
                        options[kind] = {**dish, "restaurant_id": r["id"], "restaurant_name": r["name"]}
        if options:
            return sorted(options.values(), key=lambda d: -d["rating"])[:3]
    return []


def _nothing_found(city: str, query: str, cuisine: str | None, hidden: dict) -> str:
    what = f"'{query}'" if query else "these filters"
    if cuisine and not any(r["city"] == city and r["is_open"] and _matches(_words(cuisine), r["cuisine"])
                           for r in catalog()[0].values()):
        return (f"There is no open {cuisine} restaurant in {city}. If the user did not ask for {cuisine}, search again "
                "without the cuisine. If they did, say so and offer one of the alternatives.")
    if cuisine:  # say exactly what was searched, or it gets reported as "nothing in the whole city"
        return (f"No {cuisine} restaurant in {city} has a match for {what}. Other cuisines were not searched: "
                "search again without the cuisine, or offer one of the alternatives.")
    if hidden:
        return f"Everything matching {what} in {city} breaks the user's allergies or diet. Say so and offer one of the alternatives."
    return f"Nothing in {city} matches {what}. Say so and offer one of the alternatives. Do not make up a result."


def menu(user: dict, restaurant_id: str) -> dict:
    restaurant = get_restaurant(restaurant_id)
    return {**restaurant_view(restaurant),
            "dishes": [dish_view(user, d, restaurant) for d in catalog()[1].values()
                       if d["restaurant_id"] == restaurant["id"]]}

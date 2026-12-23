"""Restaurant search and menus, always seen through one user's profile."""
import re
from difflib import get_close_matches
from functools import lru_cache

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


# Words that describe the request and never appear in a dish or restaurant name (a test checks this).
_FILLER = set("""food dish dishe meal thing something anything some good nice best cheap tasty yummy breakfast lunch dinner
snack with without for and or the a an in of to is are am i m we my me you please pls want need get give find show order
buy have eat like would could can that which arrive deliver delivery delivered option item pure any all only near nearby by
from around just hungry craving very really quick fast rs rupee inr minute min people person plate portion style""".split())
_SAME_WORD = {"idly": "idli", "biriyani": "biryani", "phulka": "paratha"}
_SWEET = {"sweet", "dessert", "mithai", "meetha", "pudding"}
_MONEY = r"(?:\u20b9|rs\.?|inr|rupees?)?\s*"
_PRICE = re.compile(rf"\b(?:under|below|less than|within|max(?:imum)?|up ?to|at most|budget(?: of)?)\s+{_MONEY}(\d+)\b"
                    r"(?!\s*(?:min|m\b|km|people|person))")
_TIME = re.compile(r"\b(?:in|within|under|less than|by)\s+(\d+)\s*(?:min\w*|m)\b")


def _read_query(query: str) -> dict:
    """Split "spicy jain food under 300, no nuts" into a name to look for and real filters.

    Without this, "jain" or "under 300" is looked up as a dish name, and nothing is called that.
    """
    text = query.lower().replace("\u2019", "'")
    found = {"diet": None, "exclude_allergens": rules.avoided_allergens(text), "max_price": None,
             "max_eta_minutes": None, "min_spice": None, "max_spice": None, "cuisine": None, "veg_type": None}
    text = rules.AVOID.sub(" ", text)
    for name, pattern in (("max_eta_minutes", _TIME), ("max_price", _PRICE)):
        if match := pattern.search(text):
            found[name] = int(match[1])
            text = pattern.sub(" ", text)
    if re.search(r"\b(?:no|without) (?:any )?(?:onion|garlic)", text) or re.search(r"\bjain\b", text):
        found["diet"] = "jain"
    elif re.search(r"\bnon[\s-]*veg", text):
        found["veg_type"] = "nonveg"
    elif re.search(r"\b(?:vegetarian|vegan)\b", text):
        found["diet"] = "veg"
    if re.search(r"\b(?:not|non|no|less|without)[\s-]+(?:too |very |so )?spic(?:y|e|ey)\b|\b(?:mild|light|bland)\b", text):
        found["max_spice"] = 1
    elif re.search(r"\b(?:spicy|teekha|tikha)\b", text):
        found["min_spice"] = 3
    text = re.sub(r"\b(?:non[\s-]*veg\w*|vegetarian|vegan|jain|onions?|garlic|not|non|no|less|too|so|spicy|spicey|mild|light|"
                  r"bland|teekha|tikha)\b", " ", text)
    text = re.sub(r"\bfor (?:\d+|one|two|three|four|five|six)\b", " ", text)
    text = re.sub(r"^\W*\d+\s*x?\s+", " ", text)  # "2 masala dosa" is a quantity, "Dosa Junction 7" is a name
    words = [_known_word(w) for w in _words(text) if w not in _FILLER]
    if words == ["veg"]:  # "veg biryani" stays a name: there is a Veg Dum Biryani
        found["diet"], words = found["diet"] or "veg", []
    if words and set(words) <= _SWEET:
        found["cuisine"], words = "Desserts", []
    return {**found, "words": words}


@lru_cache(maxsize=1)
def _vocabulary() -> frozenset[str]:
    restaurants, dishes = catalog()
    names = [d["name"] for d in dishes.values()] + [f"{r['name']} {r['cuisine']}" for r in restaurants.values()]
    return frozenset(w for name in names for w in _words(name) if not w.isdigit())


@lru_cache(maxsize=1)
def _dish_words() -> frozenset[str]:
    return frozenset(w for d in catalog()[1].values() for w in _words(d["name"]))


def _known_word(word: str) -> str:
    """Forgive a small spelling mistake: "panner" is paneer. Unknown foods such as "sushi" stay unknown."""
    word = _SAME_WORD.get(word, word)
    if len(word) < 5 or word.isdigit() or any(v.startswith(word) for v in _vocabulary()):
        return word
    same_letter = [v for v in _vocabulary() if v[0] == word[0]]
    return next(iter(get_close_matches(word, same_letter, n=1, cutoff=0.8)), word)


def _read_cuisine(cuisine: str | None) -> str | None:
    """ "chinese food" and "sweets" as people say them."""
    words = [_known_word(w) for w in _words(cuisine or "") if w not in _FILLER]
    return "Desserts" if words and set(words) <= _SWEET else " ".join(words).title() or None


def _lowest(*limits):
    return min((x for x in limits if x is not None), default=None)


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
    max_price = _lowest(max_price, asked["max_price"])
    max_eta_minutes = _lowest(max_eta_minutes, asked["max_eta_minutes"])
    cuisine = _read_cuisine(cuisine) or asked["cuisine"]
    query_words, cuisine_words = asked["words"], _words(cuisine or "")
    # "biryani" must not find a dessert shop called "Biryani Hub". A search is for a restaurant only if it
    # has a word that no dish uses, such as "Junction" or a number.
    names_a_place = any(w not in _dish_words() for w in query_words)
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
                or (asked["veg_type"] and dish["veg_type"] != asked["veg_type"])
                or (min_price is not None and dish["price"] < min_price)
                or (max_price is not None and dish["price"] > max_price)
                or (min_spice is not None and dish["spice_level"] < min_spice)
                or (max_spice is not None and dish["spice_level"] > max_spice)
                # The whole query must fit the dish, or the restaurant. Mixing the two would let
                # "chicken biryani" match a chicken roll sold at "Biryani Hub".
                or any(_matches(words, dish["name"]) for words in unwanted)
                or not (_matches(query_words, dish["name"]) or _matches(query_words, r["cuisine"])
                        or (names_a_place and _matches(query_words, f"{r['name']} {r['cuisine']}")))):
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
    return {"total": len(results), "restaurants": results[:max(1, min(limit or 10, 20))],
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

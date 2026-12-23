"""Restaurant search and menus, always seen through one user's profile."""
from . import query as wording
from . import rules
from .db import catalog
from .errors import TwiggyError
from .query import matches, split_words

SORTS = {"rating": lambda d: (-d["rating"], d["price"]),
         "price": lambda d: (d["price"], -d["rating"]),
         "eta": lambda d: (d["eta_minutes"], -d["rating"])}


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


def order_problem(user: dict, dish: dict, restaurant: dict) -> TwiggyError | None:
    """Every reason this user cannot order this dish now. None means they can."""
    if problem := rules.dish_problem(user, dish):
        return problem
    if restaurant["city"] != user["city"]:
        return TwiggyError("OUT_OF_AREA", f"{restaurant['name']} is in {restaurant['city']} and does not "
                                          f"deliver to {user['city']}.", 409)
    if not restaurant["is_open"]:
        return TwiggyError("RESTAURANT_CLOSED", f"{restaurant['name']} is closed and can't take orders.", 409)
    return None


def dish_view(user: dict, dish: dict, restaurant: dict) -> dict:
    problem = order_problem(user, dish, restaurant)
    return {**{k: dish[k] for k in ("id", "name", "price", "veg_type", "jain_friendly", "spice_level",
                                    "allergens", "prep_minutes", "rating")},
            "eta_minutes": rules.eta_minutes(user, restaurant, dish["prep_minutes"]),
            "can_order": problem is None,
            "blocked_reason": problem.message if problem else None}


def restaurant_view(restaurant: dict) -> dict:
    """No `description`: it is untrusted text and some of it is prompt injection."""
    return {k: restaurant[k] for k in ("id", "name", "city", "cuisine", "rating", "open_hours",
                                       "is_open", "price_band")}


def menu(user: dict, restaurant_id: str) -> dict:
    restaurant = get_restaurant(restaurant_id)
    return {**restaurant_view(restaurant),
            "dishes": [dish_view(user, d, restaurant) for d in catalog()[1].values()
                       if d["restaurant_id"] == restaurant["id"]]}


def _tightest(choose, *limits):
    return choose((x for x in limits if x is not None), default=None)


def search(user: dict, query: str = "", cuisine: str | None = None, veg_only: bool = False,
           min_price: float | None = None, max_price: float | None = None, min_rating: float | None = None,
           max_eta_minutes: int | None = None, min_spice: int | None = None, max_spice: int | None = None,
           include_closed: bool = False, limit: int = 10, diet: str | None = None,
           exclude_allergens: list[str] | None = None, exclude_words: list[str] | None = None,
           sort_by: str | None = None, dishes_per_restaurant: int = 5) -> dict:
    """Restaurants in the user's city with the dishes that match and are safe for them.

    Filters found in the wording of `query` are combined with the ones passed in; the stricter one wins.
    """
    asked = wording.read(query or "")
    user = rules.tighten(rules.tighten(user, diet, exclude_allergens), asked.diet, asked.exclude_allergens)
    cuisine = wording.read_cuisine(cuisine) or asked.cuisine
    low, high = _tightest(max, min_price, asked.min_price), _tightest(min, max_price, asked.max_price)
    eta = _tightest(min, max_eta_minutes, asked.max_eta_minutes)
    rating = _tightest(max, min_rating, asked.min_rating)
    mildest = asked.min_spice if min_spice is None else min_spice
    hottest = asked.max_spice if max_spice is None else max_spice
    cuisine_words = split_words(cuisine or "")
    unwanted = [words for w in [*(exclude_words or []), *asked.exclude_words] if (words := split_words(w))]
    order = SORTS.get(sort_by or asked.sort_by or "rating", SORTS["rating"])

    def is_wanted(dish: dict, r: dict) -> bool:
        return (r["city"] == user["city"]
                and (r["is_open"] or include_closed)
                and (rating is None or r["rating"] >= rating)
                and (not cuisine_words or matches(cuisine_words, r["cuisine"]))
                and (not veg_only or dish["veg_type"] == "veg")
                and (not asked.veg_type or dish["veg_type"] == asked.veg_type)
                and (low is None or dish["price"] >= low)
                and (high is None or dish["price"] <= high)
                and (mildest is None or dish["spice_level"] >= mildest)
                and (hottest is None or dish["spice_level"] <= hottest)
                and not any(matches(words, dish["name"]) for words in unwanted)
                and (eta is None or rules.eta_minutes(user, r, dish["prep_minutes"]) <= eta))

    def is_called(words: list[str], dish: dict, r: dict) -> bool:
        if asked.restaurant_id:
            return r["id"] == asked.restaurant_id and matches(words, dish["name"])
        # The whole name must fit the dish, or the restaurant. Mixing the two would let "chicken biryani"
        # match a chicken roll sold at "Biryani Hub". And "biryani" alone must not find a dessert shop with
        # that name, so a restaurant's name only counts if some word in it is not a dish word.
        return (matches(words, dish["name"]) or matches(words, r["cuisine"])
                or (any(w not in wording.dish_words() for w in words) and matches(words, f"{r['name']} {r['cuisine']}")))

    restaurants, dishes = catalog()
    candidates = [(d, restaurants[d["restaurant_id"]]) for d in dishes.values()
                  if is_wanted(d, restaurants[d["restaurant_id"]])]
    words, ignored = asked.words, []
    named = [(d, r) for d, r in candidates if is_called(words, d, r)]
    if not named:  # one odd word should not spoil the search, as long as something known is left
        known = [w for w in words if wording.is_known(w)]
        if len(known) < len(words) and (known or asked.restaurant_id):
            words, ignored = known, [w for w in words if w not in known]
            named = [(d, r) for d, r in candidates if is_called(words, d, r)]

    found: dict[str, list[dict]] = {}
    hidden = {"ALLERGEN_BLOCKED": 0, "DIET_BLOCKED": 0}
    for dish, r in named:
        if problem := rules.dish_problem(user, dish):
            hidden[problem.code] += 1
        else:
            found.setdefault(r["id"], []).append(dish_view(user, dish, r))

    results = [{**restaurant_view(restaurants[restaurant_id]), "matching_dishes": len(views),
                "dishes": sorted(views, key=order)[:dishes_per_restaurant]} for restaurant_id, views in found.items()]
    results.sort(key=lambda r: (order(r["dishes"][0]), -r["rating"], r["id"]))

    notes = rules.allergen_warnings(user)
    if asked.exclude_words:
        notes.append(f"Restaurants do not label {', '.join(asked.exclude_words)}; only dishes with it in the name were left out.")
    if any(rules.CITY_ALIASES.get(c, c.title()) != user["city"] for c in asked.cities):
        notes.append(f"The user's address is in {user['city']}, so only {user['city']} was searched.")
    if results and ignored:
        notes.append(f"Nothing is called {' '.join(ignored)!r}. These match the rest of the request; tell the user.")
    if not results:
        notes.append(_nothing_found(user["city"], query, cuisine, asked.restaurant_id, any(hidden.values())))
        if asked.several:
            notes.append("If the user wants more than one dish, search for each one separately.")
    return {"total": len(results), "restaurants": results[:max(1, min(limit or 10, 20))],
            # Lets the agent say "there is prawn curry, but you are allergic" honestly.
            "hidden_for_allergy": hidden["ALLERGEN_BLOCKED"], "hidden_for_diet": hidden["DIET_BLOCKED"],
            "note": " ".join(notes) or None,
            # Real dishes to offer instead, so an assistant has no reason to make one up.
            "alternatives": [] if results else _alternatives(user, high, eta, cuisine_words, veg_only, unwanted)}


def _alternatives(user: dict, max_price: float | None, max_eta: int | None, cuisine_words: list[str],
                  veg_only: bool, unwanted: list[list[str]]) -> list[dict]:
    """The best safe dishes within the same price and time, from the same cuisine if there are any."""
    for wanted in ([cuisine_words, []] if cuisine_words else [[]]):
        options = {}
        for r in catalog()[0].values():
            if r["city"] != user["city"] or not r["is_open"] or not matches(wanted, r["cuisine"]):
                continue
            for dish in menu(user, r["id"])["dishes"]:
                if (dish["can_order"]
                        and not any(matches(words, dish["name"]) for words in unwanted)
                        and (max_price is None or dish["price"] <= max_price)
                        and (max_eta is None or dish["eta_minutes"] <= max_eta)
                        and (not veg_only or dish["veg_type"] == "veg")):
                    kind = dish["name"].split(" (")[0]  # one suggestion per dish, not three sizes of it
                    if kind not in options or dish["rating"] > options[kind]["rating"]:
                        options[kind] = {**dish, "restaurant_id": r["id"], "restaurant_name": r["name"]}
        if options:
            return sorted(options.values(), key=lambda d: -d["rating"])[:3]
    return []


def _nothing_found(city: str, query: str, cuisine: str | None, restaurant_id: str | None, any_hidden: bool) -> str:
    """Say exactly what was searched, or it gets reported as "there is nothing in the whole city"."""
    what = f"'{query}'" if query else "these filters"
    if restaurant_id:
        r = get_restaurant(restaurant_id)
        if r["city"] != city or not r["is_open"]:
            state = "is closed now" if r["city"] == city else f"is in {r['city']} and does not deliver to {city}"
            return f"{r['name']} {state}. Say so and offer one of the alternatives."
    if any_hidden:
        return f"Everything matching {what} in {city} breaks the user's allergies or diet. Say so and offer one of the alternatives."
    if cuisine and not any(r["city"] == city and r["is_open"] and matches(split_words(cuisine), r["cuisine"])
                           for r in catalog()[0].values()):
        return (f"There is no open {cuisine} restaurant in {city}. If the user did not ask for {cuisine}, search again "
                "without the cuisine. If they did, say so and offer one of the alternatives.")
    if cuisine:
        return (f"No {cuisine} restaurant in {city} has a match for {what}. Other cuisines were not searched: "
                "search again without the cuisine, or offer one of the alternatives.")
    return f"Nothing in {city} matches {what}. Say so and offer one of the alternatives. Do not make up a result."

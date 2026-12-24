"""Safety rules as pure functions: no database, no network, no LLM.

Every path that can change a cart or place an order calls these, so a prompt
injection or a confused model cannot skip them.
"""
import math
import re

from .config import AVERAGE_SPEED_KMPH
from .errors import TwiggyError

DIETS = ("veg", "jain", "eggetarian", "nonveg")
KNOWN_ALLERGENS = {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}

# Everyday words, in English and Hindi, for the labels used in the dataset.
_EVERYDAY_WORDS = {
    "dairy": "milk lactose cheese paneer butter ghee cream curd yogurt yoghurt whey casein doodh dahi",
    "egg": "eggless anda ande",
    "gluten": "wheat flour maida atta bread celiac coeliac",
    "peanut": "groundnut nut moongphali peanut_butter",
    "tree_nut": "treenut nut almond cashew walnut pistachio hazelnut kaju badam pista akhrot",
    "soy": "soya soybean tofu",
    "shellfish": "shell_fish seafood prawn shrimp crab lobster crustacean jhinga",
    "fish": "seafood",  # not a label in the dataset, so it is matched against dish names
}
ALLERGEN_ALIASES: dict[str, list[str]] = {}
for _label, _aliases in _EVERYDAY_WORDS.items():
    for _alias in _aliases.split():
        ALLERGEN_ALIASES.setdefault(_alias, []).append(_label)
_NOT_AN_ALLERGY = {"none", "no", "nil", "na", "n/a", "nothing", "null"}

CITY_ALIASES = {"bangalore": "Bengaluru", "bombay": "Mumbai", "new delhi": "Delhi", "madras": "Chennai"}
# Used when an address has no coordinates: the middle of that city's restaurants.
CITY_CENTRES = {
    "Bengaluru": (12.9680, 77.5871), "Mumbai": (19.0590, 72.8782), "Delhi": (28.6225, 77.2146),
    "Hyderabad": (17.3892, 78.4804), "Chennai": (13.0689, 80.2747), "Pune": (18.5116, 73.8745),
}


def normalise_diet(value) -> str:
    key = re.sub(r"[^a-z]", "", str(value or "").lower())
    key = {"vegetarian": "veg", "nonvegetarian": "nonveg", "eggitarian": "eggetarian"}.get(key, key)
    if key not in DIETS:
        raise TwiggyError("INVALID_DIET", f"diet must be one of: {', '.join(DIETS)}")
    return key


def normalise_city(value) -> str:
    key = str(value or "").strip().lower()
    city = CITY_ALIASES.get(key, key.title())
    if city not in CITY_CENTRES:
        raise TwiggyError("INVALID_CITY", f"city must be one of: {', '.join(CITY_CENTRES)}")
    return city


def _singular(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _labels(key: str) -> list[str]:
    """Dataset labels for one word, or [] if it is not a word we know."""
    for form in (key, _singular(key)):
        if form in KNOWN_ALLERGENS:
            return [form]
        if form in ALLERGEN_ALIASES:
            return ALLERGEN_ALIASES[form]
    return []


def normalise_allergens(values) -> list[str]:
    """Map words to dataset labels. Unknown words are kept, never silently dropped."""
    if values is None:
        return []
    if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
        raise TwiggyError("INVALID_ALLERGENS", "allergens must be a list of words")
    result = set()
    # One entry may hold several: "tree nuts, peanuts" or "eggs and milk".
    for raw in (part for value in values for part in re.split(r"[,;/&+()|]|\b(?:and|or)\b", value)):
        key = re.sub(r"[\s-]+", "_", raw.strip().lower())
        if not key or key in _NOT_AN_ALLERGY:
            continue
        # "milk products" and "wheat flour" are not known as a whole, but their words are.
        labels = _labels(key) or [label for word in key.split("_") for label in _labels(word)]
        result.update(labels or [_singular(key)])
    return sorted(result)


# Speech recognition in Hindi writes Devanagari. Only words that the rules act on are listed.
_DEVANAGARI = {
    "मूंगफली": "moongphali", "मूँगफली": "moongphali", "दूध": "doodh", "दही": "dahi", "पनीर": "paneer", "घी": "ghee",
    "अंडे": "ande", "अंडा": "anda", "अण्डा": "anda", "गेहूं": "wheat", "गेहूँ": "wheat", "मैदा": "maida", "आटा": "atta",
    "झींगा": "jhinga", "झींगे": "jhinga", "काजू": "kaju", "बादाम": "badam", "सोया": "soya", "नट्स": "nuts",
    "ग्लूटेन": "gluten", "डेयरी": "dairy", "एलर्जी": "allergy", "बिना": "bina", "नहीं": "nahi", "नही": "nahi", "मत": "mat",
    "से": "se", "हाँ": "haan", "हां": "haan", "जी": "ji", "ठीक": "theek", "है": "hai", "यस": "yes", "ओके": "ok",
    "कर": "kar", "दो": "do", "दीजिए": "do", "ऑर्डर": "order", "रुको": "stop", "रद्द": "cancel", "लेकिन": "but", "और": "aur",
    "शाकाहारी": "vegetarian", "जैन": "jain", "तीखा": "teekha", "तीखी": "teekhi", "मीठा": "meetha", "प्याज": "pyaz",
    "प्याज़": "pyaz", "लहसुन": "lehsun", "डोसा": "dosa", "बिरयानी": "biryani", "इडली": "idli", "थाली": "thali", "मसाला": "masala",
    "के": "ke", "अंदर": "andar", "मुझे": "mujhe", "कुछ": "kuch", "चाहिए": "chahiye", "खाना": "khana", "बिल": "bill", "दिखाओ": "dikhao",
    "मैं": "main", "हूं": "hoon", "हूँ": "hoon",
}


def romanise(text: str) -> str:
    """ "बिना मूंगफली" becomes "bina moongphali", so one set of rules covers both scripts."""
    if not re.search(r"[\u0900-\u097f]", text):
        return text
    digits = str.maketrans("०१२३४५६७८९", "0123456789")
    return re.sub(r"[\u0900-\u097f]+", lambda m: _DEVANAGARI.get(m[0], m[0]), text.translate(digits)).replace("।", ".")


_ITEM = "(?:" + "|".join(sorted(
    {a.replace("_", "[ -]?") for a in KNOWN_ALLERGENS | set(ALLERGEN_ALIASES)}, key=len, reverse=True)) + ")(?:e?s)?"
# In "no peanuts, egg fried rice please" the egg is part of a dish. A later item in a list only counts
# if the list or the sentence goes on after it, not another food word.
_NEXT = rf"{_ITEM}(?=\s*(?:$|[,.;!?&/)]|(?:and|or|nor|please|for|in|under|but|at|with|items?|products?)\b))"
_JOIN = r"(?:\s*[,/&]\s*|\s+)(?:(?:and|or|nor|&)\s+)?(?:(?:no|any|without)\s+)?"
AVOID = re.compile(
    rf"\b(?:no|without|avoid|exclude|bina|hate|dislike|don'?t like|anything but|except|other than|hold the|allergic to|allergy to|can'?t (?:eat|have)|cannot (?:eat|have)|"
    rf"don'?t (?:eat|want))\s+(?:any\s+|all\s+)?(?P<after>{_ITEM}\b(?:{_JOIN}{_NEXT})*)"
    rf"|\b(?P<before>{_ITEM}(?:{_JOIN}{_ITEM})*)[\s-]*(?:free|allergy|allergies|allergic|(?:se|ki) allergy|nahin?|mat|intoleran(?:t|ce)|sensitive)\b"
    rf"|\b(?P<less>egg[\s-]?less|non[\s-]?dairy|co?eliac(?: disease)?)\b")
_ITEM_ONLY = re.compile(rf"\b{_ITEM}\b")
_VEGAN = re.compile(r"\bvegan\b")


def avoided_allergens(text: str) -> list[str]:
    """Allergens a text says to avoid: "no peanuts or dairy", "gluten and soy free", "vegan"."""
    text = romanise(text).lower().replace("\u2019", "'")
    words = [word for match in AVOID.finditer(text)
             for word in ([{"e": "egg", "n": "dairy", "c": "gluten"}[match["less"][0]]] if match["less"]
                          else _ITEM_ONLY.findall(match["after"] or match["before"]))]
    return normalise_allergens(words + (["dairy", "egg"] if _VEGAN.search(text) else []))


def dish_problem(profile: dict, dish: dict) -> TwiggyError | None:
    """The single answer to 'may this user eat this dish?'. None means yes."""
    name_words = re.findall(r"[a-z]+", dish["name"].lower())
    hits = [
        a for a in profile["allergens"]
        # The dataset has no label for e.g. fish, so untracked allergens check the name too.
        if a in dish["allergens"] or (a not in KNOWN_ALLERGENS and a in name_words)
    ]
    if hits:
        return TwiggyError(
            "ALLERGEN_BLOCKED",
            f"{dish['name']} contains {', '.join(h.replace('_', ' ') for h in hits)}, "
            "which is on your allergy list.", 409)

    diet, kind = profile["diet"], dish["veg_type"]
    allowed = {
        "nonveg": True,
        "eggetarian": kind in ("veg", "egg"),
        "veg": kind == "veg",
        "jain": kind == "veg" and dish["jain_friendly"],
    }[diet]
    if not allowed:
        return TwiggyError("DIET_BLOCKED", f"{dish['name']} does not fit your {diet} diet.", 409)
    return None


def tighten(profile: dict, diet: str | None = None, allergens: list[str] | None = None) -> dict:
    """The profile plus extra limits. It can only get stricter, never looser."""
    strictness = ("nonveg", "eggetarian", "veg", "jain")
    strictest = max(profile["diet"], normalise_diet(diet) if diet else "nonveg", key=strictness.index)
    return {**profile, "diet": strictest,
            "allergens": sorted({*profile["allergens"], *normalise_allergens(allergens)})}


def allergen_warnings(profile: dict) -> list[str]:
    unknown = [a for a in profile["allergens"] if a not in KNOWN_ALLERGENS]
    if not unknown:
        return []
    return [f"Restaurants do not label {', '.join(unknown)}, so please check with the restaurant."]


def distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Haversine (great-circle) distance."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * 6371 * math.asin(math.sqrt(h))


def eta_minutes(profile: dict, restaurant: dict, prep_minutes: int) -> int:
    """Preparation time plus travel time, rounded up so we never under-promise."""
    km = distance_km(profile["lat"], profile["lng"], restaurant["lat"], restaurant["lng"])
    return math.ceil(prep_minutes + km / AVERAGE_SPEED_KMPH * 60)

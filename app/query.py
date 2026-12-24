"""Turns what people type into filters: "spicy jain food under ₹300, no nuts, from Sweet Corner 85".

Assistants often pass the user's sentence on as it is. Without this, "jain" or "under 300" would be
looked up as the name of a dish, and nothing is called that.
"""
import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from functools import lru_cache

from . import rules
from .db import catalog

# Words that describe the request and never name a dish or restaurant (a test checks this).
FILLER = set("""food dish dishe meal thing something anything some good nice tasty yummy breakfast lunch dinner snack with
without for and or but also then the a an in of to is are am i m we me my you your please pls want need get give find show
order buy have eat like would could can that which arrive deliver delivery delivered option item pure any all only near
nearby by from around just hungry craving very really minute min mins place restaurant shop people person plate portion
style rs rupee inr come comes what today tonight now there have available hi hey hello love d ll half full kg piece pcs
one us town city medium extra
kid child children son daughter wife husband mother father mom dad family friend guest office party team
ek de bhej bhejo main hoon nahi
kuch kuchh mujhe muje chahiye khana khane ke ki ka ko se mein me andar aur ya bhi hai do dena mangwa mangwao mangao karo
kardo kar wala wali accha acha bhai""".split())
SAME_WORD = {"idly": "idli", "biriyani": "biryani"}
SWEET = {"sweet", "dessert", "mithai", "meetha", "pudding"}
CURRENCY = r"(?:\u20b9|rs\.?|inr|rupees?)?\s*"
NOT_TIME_OR_PEOPLE = r"(?![\d.]|\s*(?:min|m\b|km|people|person|star|\+))"

_RATING = re.compile(
    r"\b(?:rated|ratings?|stars?)\s*(?:is |of |above |over |at least |more than |minimum )*(\d(?:\.\d)?)\b(?:\s*(?:\+|stars?|and above))*"
    r"|\b(?:above|over|at least|minimum)\s+(\d(?:\.\d)?)\s*(?:stars?|ratings?)\b|\b(\d(?:\.\d)?)\s*(?:\+\s*)?(?:stars?|ratings?|rated)\b")
_TIME = re.compile(r"\b(?:in|within|under|less than|by)\s+(\d+)\s*(?:min\w*|m)\b"
                   r"|\b(\d+)\s*min\w*\s*(?:ke andar|se kam|mein|me|tak|or less|max)\b")
_RANGE = re.compile(rf"\b(?:between|from)?\s*{CURRENCY}(\d{{2,5}})\s*(?:-|to|and|se)\s*{CURRENCY}(\d{{2,5}})\b{NOT_TIME_OR_PEOPLE}")
_AT_MOST = re.compile(
    rf"\b(?:under|below|less than|within|max(?:imum)?|up ?to|at most|around|about|budget(?: of| is)?)\s+{CURRENCY}(\d+){NOT_TIME_OR_PEOPLE}"
    rf"|{CURRENCY}\b(\d{{2,5}})\s*(?:rs|rupees?)?\s*(?:ke andar|se kam|tak|or less|max)\b")
_AT_LEAST = re.compile(rf"\b(?:above|over|more than|at least|minimum)\s+{CURRENCY}(\d{{2,5}}){NOT_TIME_OR_PEOPLE}")
_NOT_SPICY = re.compile(r"\b(?:nothing|not|non|no|less|without|kam)[\s-]+(?:too |very |so )?(?:spic(?:y|e|ey)|teekha|tikha)\b"
                        r"|\b(?:mild|light|bland)\b")
_AVOID_OTHER = re.compile(r"\b(?:no|without|avoid|allergic to|bina|hate|dislike|don'?t like|anything but|except|other than)\s+(?:any\s+)?([a-z]{3,})\b")
_NOT_A_THING = {"preference", "problem", "idea", "issue", "rush", "hurry", "need", "more", "limit", "spicy", "spice", "too"}


@dataclass
class Request:
    words: list[str] = field(default_factory=list)  # what the dish or restaurant is called
    restaurant_id: str | None = None                # if the text contains a restaurant's full name
    diet: str | None = None
    veg_type: str | None = None
    exclude_allergens: list[str] = field(default_factory=list)
    exclude_words: list[str] = field(default_factory=list)
    cuisine: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    min_rating: float | None = None
    max_eta_minutes: int | None = None
    min_spice: int | None = None
    max_spice: int | None = None
    sort_by: str | None = None
    cities: list[str] = field(default_factory=list)  # cities mentioned in the text
    several: bool = False                            # it may ask for more than one dish


def split_words(text: str) -> list[str]:
    return [w[:-1] if len(w) > 3 and w.endswith("s") else w for w in re.findall(r"[a-z0-9]+", text.lower())]


def matches(wanted: list[str], text: str) -> bool:
    """Every wanted word must start some word in the text; numbers must match exactly."""
    words = split_words(text)
    return all(any(w == q if q.isdigit() else w.startswith(q) for w in words) for q in wanted)


@lru_cache(maxsize=1)
def dish_words() -> frozenset[str]:
    return frozenset(w for d in catalog()[1].values() for w in split_words(d["name"]))


@lru_cache(maxsize=1)
def vocabulary() -> frozenset[str]:
    names = [f"{r['name']} {r['cuisine']}" for r in catalog()[0].values()]
    return dish_words() | frozenset(w for name in names for w in split_words(name) if not w.isdigit())


def is_known(word: str) -> bool:
    return word.isdigit() or any(v.startswith(word) for v in vocabulary())


def known_word(word: str) -> str:
    """Forgive a small spelling mistake: "panner" is paneer. Unknown foods such as "sushi" stay unknown."""
    word = SAME_WORD.get(word, word)
    if len(word) < 5 or is_known(word):
        return word
    same_letter = [v for v in vocabulary() if v[0] == word[0]]
    return next(iter(get_close_matches(word, same_letter, n=1, cutoff=0.8)), word)


def read_cuisine(cuisine: str | None) -> str | None:
    """ "chinese food" and "sweets" as people say them."""
    words = [known_word(w) for w in split_words(cuisine or "") if w not in FILLER]
    return "Desserts" if words and set(words) <= SWEET else " ".join(words).title() or None


def _take(pattern: re.Pattern, text: str) -> tuple[list[str], str]:
    """The numbers of the first match, and the text without it."""
    match = pattern.search(text)
    if not match:
        return [], text
    return [g for g in match.groups() if g], f"{text[:match.start()]} {text[match.end():]}"


def _named_restaurant(words: list[str]) -> tuple[str | None, list[str]]:
    """Find a restaurant's full name inside the words, such as "sweet corner 85"."""
    for r in catalog()[0].values():
        name = split_words(r["name"])
        for i in range(len(words) - len(name) + 1):
            if words[i:i + len(name)] == name:
                return r["id"], words[:i] + words[i + len(name):]
    return None, words


def read(query: str) -> Request:
    text = re.sub(r"(?<=\d),(?=\d{2,3}\b)", "", rules.romanise(query).lower().replace("\u2019", "'"))  # ₹1,000 is one number
    request = Request(exclude_allergens=rules.avoided_allergens(text))
    text = rules.AVOID.sub(" ", text)

    # Ratings and times first, so that "above 4 stars" and "under 30 minutes" are not read as prices.
    numbers, text = _take(_RATING, text)
    request.min_rating = float(numbers[0]) if numbers else None
    numbers, text = _take(_TIME, text)
    request.max_eta_minutes = int(numbers[0]) if numbers else None
    numbers, text = _take(_RANGE, text)
    if numbers:
        request.min_price, request.max_price = sorted(map(int, numbers))
    numbers, text = _take(_AT_MOST, text)
    request.max_price = int(numbers[0]) if numbers else request.max_price
    numbers, text = _take(_AT_LEAST, text)
    request.min_price = int(numbers[0]) if numbers else request.min_price

    if re.search(r"\b(?:cheap|cheapest|lowest price|sasta|saste|sasti)\b", text):
        request.sort_by = "price"
    elif re.search(r"\b(?:fastest|quickest|quick|asap|jaldi|soonest)\b", text):
        request.sort_by = "eta"
    if re.search(r"\b(?:no|without|bina) (?:any )?(?:onion|garlic|pyaa?z|lehsun|lahsun)", text) or re.search(r"\bjain\b", text):
        request.diet = "jain"
    elif re.search(r"\b(?:non|not)(?: a)?[\s-]*veg", text):
        request.veg_type = "nonveg"
    elif re.search(r"\b(?:vegetarian|vegan|shakahari)\b", text):
        request.diet = "veg"
    if _NOT_SPICY.search(text):
        request.max_spice = 1
    elif re.search(r"\b(?:spicy|spicey|teekha|tikha|teekhi)\b", text):
        request.min_spice = 3

    text = re.sub(r"\b(?:no|without|bina)\s+(?:any\s+)?(?:onions?|garlic|pyaa?z|lehsun|lahsun)(?:\s*(?:,|and|or|aur|no)*\s*"
                  r"(?:onions?|garlic|pyaa?z|lehsun|lahsun))?\b(?:\s+ke\b)?", " ", text)
    for word in _AVOID_OTHER.findall(text):  # "no mushrooms": not one of the seven labels, so go by name
        if word not in _NOT_A_THING and word not in FILLER:
            request.exclude_words.append(word)
            text = re.sub(rf"\b{word}\b", " ", text)
    text = re.sub(r"\b(?:(?:non|not)(?: a)?[\s-]*veg\w*|vegetarian|vegan|shakahari|jain|not|non|no|less|kam|too|so|without|avoid|bina|allergic|hate|dislike|don'?t|except|other than|nothing|"
                  r"spicy|spicey|spice level|mild|light|bland|teekh[ai]|tikha|cheap|cheapest|lowest price|sast[aei]|fastest|quickest|"
                  r"quick|asap|jaldi|soonest|best|top|highest|rated|rating|stars?)\b", " ", text)
    text = re.sub(r"\bfor (?:\d+|one|two|three|four|five|six)\b", " ", text)
    text = re.sub(r"\b\d+\s*(?:x|plates?|portions?|pieces?|pcs|kg)\b", " ", text)
    text = re.sub(r"^\W*\d+\s*x?\s+", " ", text)  # "2 masala dosa" is a quantity, "Dosa Junction 7" is a name

    words = [known_word(w) for w in split_words(text) if w not in FILLER]
    request.restaurant_id, words = _named_restaurant(words)
    # In "1 idli and 1 vada" the numbers are quantities. In "Spice House 7" it is part of a name.
    words = [w for i, w in enumerate(words) if not (w.isdigit() and i + 1 < len(words) and words[i + 1] in dish_words())]
    cities = {w for name in [*rules.CITY_CENTRES, *rules.CITY_ALIASES] for w in split_words(name)}
    request.cities = [w for w in words if w in cities]
    words = [w for w in words if w not in cities]
    request.several = bool(re.search(r"\b(?:and|aur|plus)\b|[,&+]", text)) and len(words) > 1
    if words == ["veg"]:  # "veg biryani" stays a name: there is a Veg Dum Biryani
        request.diet, words = request.diet or "veg", []
    if words and set(words) <= SWEET:
        request.cuisine, words = "Desserts", []
    request.words = words
    return request

"""Genie with a scripted model: these test what the code allows, whatever the model tries."""
import asyncio
import json

import httpx2
import pytest

from app import config, genie, llm
from tests.test_commerce import dish_where


@pytest.fixture
def chat(http, monkeypatch):
    """chat(profile)(text, *script) -> events. Each script step is a reply or a list of (tool, args)."""
    def make(**profile):
        body = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", **profile}
        headers = {"Authorization": f"Bearer {http.post('/api/eval/token', json=body).json()['token']}"}

        def say(text, *script):
            steps = iter(script)

            async def fake_model(messages, tools, must_use_tool=False):
                say.forced.append(must_use_tool)
                say.offered.append({t["function"]["name"] for t in tools})
                step = next(steps)
                if isinstance(step, str):
                    yield "text", step
                    yield "done", {"role": "assistant", "content": step}, {}
                else:
                    yield "done", {"role": "assistant", "content": None, "tool_calls": [
                        {"id": f"c{i}", "type": "function", "function": {"name": n, "arguments": json.dumps(a)}}
                        for i, (n, a) in enumerate(step)]}, {}
            monkeypatch.setattr(llm, "stream_chat", fake_model)
            response = http.post("/api/chat", json={"message": text}, headers=headers)
            assert response.status_code == 200, response.text
            events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert not [e for e in events if e["type"] == "error"], events
            return events
        say.forced, say.offered = [], []
        say.get = lambda path: http.get(path, headers=headers).json()
        return say
    return make


def refusals(events):
    return [e["message"] for e in events if e["type"] == "tool" and e["state"] == "refused"]


def kinds(events):
    return {e["type"] for e in events}


def test_order_only_after_yes_in_a_later_message(chat):
    say, dish = chat(), dish_where()["id"]
    events = say("get me a dosa", [("add_to_cart", {"dish_id": dish}), ("preview_order", {})],
                 [("place_order", {})], "Shall I place it?")
    assert "not seen this preview" in refusals(events)[0] and "order" not in kinds(events)
    assert "CNF_" not in json.dumps(events)

    events = say("hmm what else is there?", [("place_order", {})], "Lots.")
    assert "not a plain yes" in refusals(events)[0]
    assert say.get("/api/orders") == []

    # That yes would answer "what else", not the preview, so it must be shown again first.
    assert refusals(say("yes please", [("place_order", {})], [("preview_order", {})], "This one?"))
    assert "order" in kinds(say("yes please", [("place_order", {})], "Placed!"))
    assert refusals(say("yes", [("place_order", {})], "Nothing to place."))
    assert len(say.get("/api/orders")) == 1


def test_editing_the_cart_cancels_the_pending_yes(chat):
    say, dish = chat(), dish_where()["id"]
    say("a dosa", [("add_to_cart", {"dish_id": dish}), ("preview_order", {})], "OK?")
    say("make it two", [("add_to_cart", {"dish_id": dish, "quantity": 2, "mode": "set"})], "Done.")
    assert refusals(say("yes", [("place_order", {})], "Let me show the bill first."))
    assert say.get("/api/orders") == []


def test_big_order_needs_yes_twice(chat):
    say, dish = chat(), dish_where()
    count = 2000 // dish["price"] + 1
    say("party", [("add_to_cart", {"dish_id": dish["id"], "quantity": count}), ("preview_order", {})], "OK?")
    events = say("yes", [("place_order", {})], [("place_order", {})], "Really?")
    assert "confirm_again" in kinds(events) and "order" not in kinds(events)
    assert "order" in kinds(say("yes", [("place_order", {})], "Placed."))


def test_limits_typed_in_chat_are_enforced(chat):
    say = chat()  # the profile itself has no limits
    peanut, chicken = dish_where(allergens="peanut")["id"], dish_where(name="Chettinad Chicken")["id"]
    events = say("dinner, no peanuts please", [("add_to_cart", {"dish_id": peanut})],
                 [("search_restaurants", {"query": "vada pav"})], "Sorry.")
    assert "peanut" in refusals(events)[0]
    events = say("I'm vegetarian by the way", [("add_to_cart", {"dish_id": chicken})],
                 [("add_to_cart", {"dish_id": peanut})], "Sorry.")
    assert len(refusals(events)) == 2, "the peanut limit must last for the whole chat"


@pytest.mark.parametrize("text, expected", [
    ("yes", True), ("Yes please!", True), ("ok place it", True), ("haan kar do", True), ("go ahead", True),
    ("yes but make it two", False), ("ok wait", False), ("yes?", False), ("no", False), ("don't", False),
    ("okay what else do you have?", False), ("order something spicy", False), ("nahi", False), ("", False)])
def test_said_yes(text, expected):
    assert genie.said_yes(text) is expected


@pytest.mark.parametrize("text, diet, avoid", [
    ("order something spicy, no peanuts, I am vegetarian", "vegetarian", ["peanut"]),
    ("chinese food, I am allergic to soy", None, ["soy"]),
    ("jain food, gluten free", None, ["gluten"]),
    ("a dinner without dairy", None, ["dairy"]), ("no nuts", None, ["peanut", "tree_nut"]),
    ("I'm not vegetarian", None, []), ("egg fried rice please", None, [])])
def test_stated_limits(text, diet, avoid):
    assert genie.stated_limits(text) == (diet, avoid)


def test_genie_must_act_on_a_successful_search(chat):
    found, nothing = ("search_restaurants", {"max_price": 300}), ("search_restaurants", {"query": "prawn curry"})
    dish = ("add_to_cart", {"dish_id": dish_where()["id"]})
    say = chat()
    say("jain food", [found], [dish], [("preview_order", {})], "OK?")
    assert say.forced == [False, True, False, False]
    say.forced.clear()
    say("what biryanis do you have?", [found], "A few.")
    say("I want prawn curry", [nothing], [found], "None here, but there is dosa.")
    assert not any(say.forced), "questions and refusals must stay free to answer in words"


def test_empty_search_never_ends_in_a_dead_end(chat):
    text = lambda events: "".join(e["text"] for e in events if e["type"] == "text")
    say, search = chat(diet="veg", allergens=["soy"], city="Hyderabad"), [("search_restaurants", {"cuisine": "Chinese"})]
    assert "Would you like" in text(say("chinese food", search, "No Chinese restaurants match."))
    assert text(say("chinese food", search, "None here. Dosa instead?")) == "None here. Dosa instead?"


def test_plain_yes_can_only_place_the_order(chat):
    say = chat()
    say("a dosa", [("add_to_cart", {"dish_id": dish_where()["id"]}), ("preview_order", {})], "OK?")
    say.offered.clear(), say.forced.clear()
    say("yes", [("place_order", {})], "Placed.")
    assert say.offered[0] == {"place_order"} and say.forced[0] is True and len(say.offered[1]) == 8


def test_cut_off_reply_is_written_again(chat):
    say, search = chat(diet="veg", city="Hyderabad"), [("search_restaurants", {"cuisine": "Chinese"})]
    events = say("chinese food", search, "There is no open", "No Chinese here. Dosa instead?")
    assert [e["type"] for e in events if e["type"] in ("text", "restart")] == ["text", "restart", "text"]
    assert say.get("/api/chat")[-1]["text"] == "No Chinese here. Dosa instead?"
    say("chinese food", search, "There is", "There is", "There is")
    assert say.get("/api/chat")[-1]["text"].startswith("I couldn't find a match for that. Would you like")


def test_reply_language():
    assert genie.reply_language("make it two", "English") == "English"
    assert genie.reply_language("mujhe kuch teekha chahiye", "English") == "Hinglish"
    assert genie.reply_language("yes", "Hinglish") == "Hinglish"
    assert genie.reply_language("Something spicy under ₹300 in 30 minutes", "Hinglish") == "English"


def test_model_stream_is_put_back_together(monkeypatch):
    monkeypatch.setattr(config, "LLM_API_KEY", "test")
    monkeypatch.setattr(asyncio, "sleep", lambda _s, _real=asyncio.sleep: _real(0))
    call = lambda **c: {"choices": [{"delta": {"tool_calls": [c]}}]}
    chunks = [
        {"choices": [{"delta": {"content": "Look"}}]}, {"choices": [{"delta": {"content": "ing"}}]},
        call(index=0, id="a", function={"name": "get_menu", "arguments": '{"restaurant'}, extra_content={"sig": 1}),
        call(index=0, function={"arguments": '_id": "R001"}'}),
        call(index=0, id="b", function={"name": "view_cart", "arguments": "{}"}),  # Gemini may repeat index 0
        {"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}]
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    monkeypatch.setattr(config, "LLM_MODELS", ["main", "backup"])
    asked = []

    def server(request):
        asked.append(json.loads(request.content)["model"])
        if len(asked) == 1:
            raise httpx2.ReadTimeout("silent")
        return httpx2.Response(503) if len(asked) == 2 else httpx2.Response(200, text=body)

    async def collect():
        return [e async for e in llm.stream_chat([], [], transport=httpx2.MockTransport(server))]
    events = asyncio.run(collect())
    assert events[:2] == [("retry",), ("retry",)] and asked == ["main", "backup", "main"]
    _, message, usage = events[-1]
    assert message["content"] == "Looking" and usage["prompt_tokens"] == 5
    first, second = message["tool_calls"]
    assert json.loads(first["function"]["arguments"]) == {"restaurant_id": "R001"} and first["extra_content"] == {"sig": 1}
    assert second["function"]["name"] == "view_cart"


# ---------- Hindi, bills and usual orders ----------

@pytest.mark.parametrize("text, expected", [
    ("हाँ ऑर्डर कर दो", True), ("जी", True), ("ठीक है", True), ("haan ji", True),
    ("नहीं", False), ("हाँ लेकिन रुको", False), ("मत करो", False)])
def test_yes_in_hindi_script(text, expected):
    assert genie.said_yes(text) is expected


@pytest.mark.parametrize("text, avoid", [
    ("मुझे मूंगफली से एलर्जी है", ["peanut"]), ("बिना दूध का खाना", ["dairy"]), ("paneer mat dalna", ["dairy"]),
    ("मुझे मूंगफली नहीं चाहिए", ["peanut"]), ("main shakahari hoon", [])])
def test_allergies_in_hindi(text, avoid):
    assert genie.stated_limits(text)[1] == avoid


def test_asking_for_the_bill_shows_it(chat):
    say = chat()
    say("a dosa", [("add_to_cart", {"dish_id": dish_where()["id"]})], "Added.")
    # "place the order" comes first: right after a bill it would be a yes, and rightly order.
    for text in ("place the order", "show my bill", "Review my order", "bill dikhao", "बिल दिखाओ"):
        say.offered.clear(), say.forced.clear()
        assert "preview" in kinds(say(text, [("preview_order", {})], "Here it is. OK?"))
        assert say.offered[0] == {"preview_order"} and say.forced[0]
    assert say.get("/api/orders") == []
    for text in ("don't place the order", "where is my order"):
        assert not genie.wants_bill(text)


def test_usual_order(chat, http):
    say, often, once = chat(), dish_where(name="Masala Dosa")["id"], dish_where(name="Butter Chicken")["id"]
    assert say.get("/api/orders/usual") == []
    for dish in (often, once, often):
        say("food", [("add_to_cart", {"dish_id": dish, "quantity": 2, "mode": "set"}), ("preview_order", {})], "OK?")
        say("yes", [("place_order", {})], "Placed.")
    first, second = say.get("/api/orders/usual")
    assert (first["times"], first["items"][0]["dish_id"], first["items"][0]["quantity"]) == (2, often, 2)
    assert second["items"][0]["dish_id"] == once


def test_usual_order_respects_a_new_allergy(login):
    call, dish = login(), dish_where(allergens="dairy")
    call("POST", "/api/cart/items", {"dish_id": dish["id"]})
    call("POST", "/api/orders", {"confirmation_id": call("POST", "/api/orders/preview").json()["confirmation_id"]})
    assert call("GET", "/api/orders/usual").json()
    call("PATCH", "/api/profile", {"allergens": ["dairy"]})
    assert call("GET", "/api/orders/usual").json() == []


def test_location_changes_the_delivery_time(login):
    call, dish = login(city="Chennai"), dish_where(city="Chennai")
    call("POST", "/api/cart/items", {"dish_id": dish["id"]})
    before = call("GET", "/api/cart").json()["eta_minutes"]
    assert call("GET", "/api/profile").json()["exact_location"] is False
    assert call("PATCH", "/api/profile", {"lat": 13.35, "lng": 80.1}).json()["exact_location"] is True
    assert call("GET", "/api/cart").json()["eta_minutes"] > before
    assert call("PATCH", "/api/profile", {"address": "Kolathur", "city": "Chennai"}).json()["lat"] == 13.35, "kept"
    assert call("PATCH", "/api/profile", {"lat": 19.07, "lng": 72.87}).status_code == 400, "that is Mumbai"
    assert call("PATCH", "/api/profile", {"city": "Pune"}).json()["exact_location"] is False

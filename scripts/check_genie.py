"""Finds out why Genie is not answering. Run: python -m scripts.check_genie

Checks the model on its own, then one full Genie message, with timings. Never prints the key.
"""
import asyncio
import os
import tempfile
import time

os.environ["DATABASE_URL"] = ""  # use a throwaway database, not the real one
os.environ["SQLITE_PATH"] = os.path.join(tempfile.mkdtemp(), "check.db")

import httpx2

from app import config, genie, llm, users
from app.main import create_app


def safe(text) -> str:
    text = str(text)
    return text.replace(config.LLM_API_KEY, "<key>") if config.LLM_API_KEY else text


async def timed(label: str, work) -> bool:
    print(f"\n{label} ...", flush=True)
    start = time.perf_counter()
    try:
        async with asyncio.timeout(90) if hasattr(asyncio, "timeout") else _no_limit():
            result = await work()
        print(f"  OK in {time.perf_counter() - start:.1f}s: {safe(result)}")
        return True
    except BaseException as error:
        while getattr(error, "exceptions", None):
            error = error.exceptions[0]
        print(f"  FAILED after {time.perf_counter() - start:.1f}s: {type(error).__name__}: {safe(error)}")
        return False


class _no_limit:
    async def __aenter__(self): ...
    async def __aexit__(self, *_): ...


async def list_models():
    async with httpx2.AsyncClient(timeout=20) as http:
        response = await http.get(f"{config.LLM_BASE_URL}/models",
                                  headers={"Authorization": f"Bearer {config.LLM_API_KEY}"})
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:300]}")
    names = [m["id"].removeprefix("models/") for m in response.json()["data"]]
    missing = [m for m in config.LLM_MODELS if m not in names]
    return f"not offered: {missing}. Flash models: {[n for n in names if 'flash' in n]}" if missing else "all models offered"


async def short_answer():
    async for kind, *data in llm.stream_chat([{"role": "user", "content": "Reply with the word hello."}], []):
        if kind == "done":
            return data[0]["content"]


async def full_message():
    app = create_app()
    async with app.router.lifespan_context(app):
        token = users.create_eval_user({"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500})
        start = time.perf_counter()

        def show(event):
            if event["type"] != "text":
                print(f"  {time.perf_counter() - start:5.1f}s {event['type']} {event.get('name', '')} "
                      f"{event.get('state', '')} {event.get('summary') or event.get('message') or ''}", flush=True)
        return await genie.run_turn(app, token, users.user_for_token(token),
                                    "something spicy under 300 in 30 minutes", show)


async def main():
    print(f"Provider {config.LLM_PROVIDER}, models {config.LLM_MODELS}, key {'set' if config.LLM_API_KEY else 'MISSING'}")
    await timed("1. Reaching the provider", list_models)
    if await timed("2. A one-word answer", short_answer):
        await timed("3. A full Genie message", full_message)


if __name__ == "__main__":
    asyncio.run(main())

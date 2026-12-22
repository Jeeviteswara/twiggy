"""One streaming call to a chat model, for any provider with an OpenAI-style API."""
import asyncio
import json

import httpx2

from . import config
from .errors import TwiggyError

RETRY_STATUSES = {429, 500, 502, 503, 504}


async def stream_chat(messages: list[dict], tools: list[dict], transport=None):
    """Yields ("text", piece) while the model writes, then ("done", message, usage)."""
    if not (config.LLM_API_KEY and config.LLM_BASE_URL and config.LLM_MODEL):
        raise TwiggyError("LLM_NOT_CONFIGURED", "Genie has no model key yet. Set LLM_API_KEY in .env.", 503)
    body = {"model": config.LLM_MODEL, "messages": messages, "tools": tools, "stream": True,
            "stream_options": {"include_usage": True}, "temperature": 0.2}
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"}
    async with httpx2.AsyncClient(timeout=60, transport=transport) as http:
        for attempt in range(4):
            async with http.stream("POST", f"{config.LLM_BASE_URL}/chat/completions",
                                   json=body, headers=headers) as response:
                if response.status_code == 200:
                    async for event in _read(response):
                        yield event
                    return
                detail = (await response.aread()).decode(errors="replace")[:500]
                if response.status_code not in RETRY_STATUSES or attempt == 3:
                    print(f"LLM error {response.status_code}: {detail}")
                    busy = response.status_code == 429
                    raise TwiggyError("LLM_BUSY" if busy else "LLM_FAILED",
                                      "Genie is getting too many requests. Try again in a minute." if busy
                                      else "Genie's model could not answer. Try again.", 503)
                wait = _seconds(response.headers.get("retry-after")) or 2 ** (attempt + 1)
            await asyncio.sleep(min(wait, 30))


def _seconds(value: str | None) -> float:
    try:
        return max(0.0, float(value or 0))
    except ValueError:
        return 0.0


async def _read(response):
    text, calls, usage = "", [], {}
    async for line in response.aiter_lines():
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        chunk = json.loads(line[5:])
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            delta = choice.get("delta") or {}
            if delta.get("content"):
                text += delta["content"]
                yield "text", delta["content"]
            for piece in delta.get("tool_calls") or []:
                _merge(calls, piece)
    message = {"role": "assistant", "content": text or None}
    if calls:
        for call in calls:
            call.pop("index", None)
        message["tool_calls"] = calls
    yield "done", message, usage


def _merge(calls: list[dict], piece: dict) -> None:
    """Tool calls arrive in fragments: a new id starts a call, the rest extends it."""
    function = piece.get("function") or {}
    same = next((c for c in reversed(calls) if (c["id"] == piece["id"] if piece.get("id")
                                                else c.get("index") == piece.get("index"))), None)
    if same is None:
        # Extra fields are kept: Gemini sends a signature that it needs to get back.
        calls.append({**piece, "id": piece.get("id") or f"call_{len(calls)}", "type": "function",
                      "function": {"name": function.get("name") or "", "arguments": function.get("arguments") or ""}})
    else:
        same["function"]["arguments"] += function.get("arguments") or ""

"""One streaming call to a chat model, for any provider with an OpenAI-style API."""
import asyncio
import json

import httpx2

from . import config
from .errors import TwiggyError

RETRY_STATUSES = {429, 500, 502, 503, 504}
ATTEMPTS = 4


class _Interrupted(Exception):
    """The provider reported an error inside a stream that had started with status 200."""


async def stream_chat(messages: list[dict], tools: list[dict], must_use_tool: bool = False, transport=None):
    """Yields ("text", piece) while the model writes, then ("done", message, usage).

    If the provider is busy or silent, yields ("retry",) and tries again, moving to
    the next backup model each time.
    """
    if not (config.LLM_API_KEY and config.LLM_BASE_URL and config.LLM_MODELS):
        raise TwiggyError("LLM_NOT_CONFIGURED", "Genie has no model key yet. Set LLM_API_KEY in .env.", 503)
    body = {"messages": messages, "stream": True, "stream_options": {"include_usage": True}, "temperature": 0.2}
    if tools:
        body["tools"] = tools
        if must_use_tool:
            body["tool_choice"] = "required"
    if config.LLM_REASONING_EFFORT != "default":
        body["reasoning_effort"] = config.LLM_REASONING_EFFORT
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}"}

    async with httpx2.AsyncClient(timeout=config.LLM_TIMEOUT_SECONDS, transport=transport) as http:
        for attempt in range(ATTEMPTS):
            model = config.LLM_MODELS[attempt % len(config.LLM_MODELS)]
            started, wait = False, 1
            try:
                async with http.stream("POST", f"{config.LLM_BASE_URL}/chat/completions",
                                       json={"model": model, **body}, headers=headers) as response:
                    if response.status_code == 200:
                        async for event in _read(response):
                            started = True
                            yield event
                        return
                    problem = f"{response.status_code} {(await response.aread()).decode(errors='replace')[:500]}"
                    can_retry = response.status_code in RETRY_STATUSES
                    wait = _seconds(response.headers.get("retry-after")) or 2 ** attempt
            except (httpx2.TransportError, _Interrupted) as error:  # includes timeouts
                problem = f"{type(error).__name__} {error}"
                can_retry = not started  # half an answer is already on the screen, so don't start another
            print(f"LLM problem with {model}: {problem}")
            if not can_retry:
                raise TwiggyError("LLM_FAILED", "Genie's AI model could not answer. Try again.", 503)
            if attempt < ATTEMPTS - 1:
                yield ("retry",)
                await asyncio.sleep(min(wait, 30))
    raise TwiggyError("LLM_BUSY", "The AI model is busy right now. Try again in a minute.", 503)


def _seconds(value: str | None) -> float:
    try:
        return max(0.0, float(value or 0))
    except ValueError:
        return 0.0


async def _read(response):
    text, calls, usage, finish = "", [], {}, None
    async for line in response.aiter_lines():
        if not line.startswith("data:") or line[5:].strip() == "[DONE]":
            continue
        chunk = json.loads(line[5:])
        if isinstance(chunk, list):
            chunk = chunk[0] if chunk else {}
        if chunk.get("error"):
            if not text and not calls:
                raise _Interrupted(str(chunk["error"])[:300])
            finish = f"error: {str(chunk['error'])[:300]}"
            break
        usage = chunk.get("usage") or usage
        for choice in chunk.get("choices") or []:
            finish = choice.get("finish_reason") or finish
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
    yield "done", message, {**usage, "finish_reason": finish}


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

# Twiggy Genie

Food ordering for AI assistants: a commerce API, an MCP server and Genie, a web agent, sharing one set of safety rules.

## Status

| Part | State |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API | Done |
| M3 MCP server | Done, tested with MCP Inspector and the official Python client |
| M4 Genie agent | Done, running on Gemini |
| M5 Guardrails in code | Done in the shared rules layer, plus Genie's confirmation gate |
| M6 Evals | Script done, results pending |
| G1 Streaming and tool trace | Done |
| G3 Live order tracking | Done (server-sent events) |

## Run locally

Needs Python 3.10 or newer.

```
python -m venv .venv
.venv\Scripts\activate        # Windows. On macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
python -m uvicorn app.main:app --reload
```

Copy `.env.example` to `.env` and set `LLM_PROVIDER` and `LLM_API_KEY` for Genie. Then open http://127.0.0.1:8000.

The first start creates a local SQLite file and loads the dataset. Set `DATABASE_URL` (see `.env.example`) to use Postgres.

## Get a test token

```
curl -X POST http://127.0.0.1:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Send it as `Authorization: Bearer <token>`.

## Connect an MCP client

The server is at `/mcp` (Streamable HTTP). Every request needs the bearer token from above.

**MCP Inspector:** run `npx @modelcontextprotocol/inspector`, choose *Streamable HTTP*, enter
`http://127.0.0.1:8000/mcp`, and add the header `Authorization: Bearer <token>`.

A vegetarian user trying to add a chicken dish in Inspector:

![add_to_cart refused with DIET_BLOCKED](docs/inspector-diet-blocked.png)

**Cursor** (`.cursor/mcp.json`):

```json
{"mcpServers": {"twiggy": {"url": "http://127.0.0.1:8000/mcp", "headers": {"Authorization": "Bearer <token>"}}}}
```

| Tool | What it does |
|---|---|
| `search_restaurants` | Filtered search in the user's city; unsafe dishes are left out and counted |
| `get_menu` | Full menu, each dish marked with `can_order` |
| `add_to_cart` | Add, set an exact quantity, or remove (set 0) |
| `view_cart` | Current cart |
| `preview_order` | Checks every rule and returns a `confirmation_id` |
| `place_order` | Needs that id. Above ₹2,000 or the user's budget it returns a second id instead of ordering |
| `track_order` | Order status, latest order by default |
| `cancel_order` | Until the restaurant starts preparing |

## Evals

```
python -m evals.run
```

Runs all 40 sample intents plus 5 of our own (`evals/extra_cases.json`) end to end with the real model. Scoring checks
facts such as the cart, the orders and the tools called; no second model judges the answers. If a city does not have
the dish asked for, saying so counts as correct. Use `--resume` to continue after a rate limit.

## AI usage log

| Date | Tool | Used for |
|---|---|---|
| 23 Dec | Claude | Read the brief and dataset, proposed the design, wrote the first version of the commerce API, rules and tests |
| 23 Dec | Claude | Wrote the MCP server and its tests |
| 23 Dec | Claude | Wrote Genie, its web page and tests with a scripted model |
| 23 Dec | Claude | Diagnosed the hanging model, fixed two bugs found by hand (wrong language, invented dish), wrote the eval script |

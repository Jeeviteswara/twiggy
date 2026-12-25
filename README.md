# Twiggy Genie

Food ordering for AI assistants: a commerce API, an MCP server and Genie, a web agent, sharing one set of safety rules.

**Live:** https://twiggy-plum.vercel.app (MCP server: `https://twiggy-plum.vercel.app/mcp`)

Click **Try it without an account** for a ready-made guest: vegetarian, peanut allergy, ₹500 budget, Bengaluru. You can
also create an account with your own diet, allergies and address. See [ARCHITECTURE.md](ARCHITECTURE.md) for how it works.

## Status

| Part | State |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API | Done |
| M3 MCP server | Done, tested with MCP Inspector and the official Python client |
| M4 Genie agent | Done, running on Gemini |
| M5 Guardrails in code | Done in the shared rules layer, plus Genie's confirmation gate |
| Deployment | Live on Vercel (Singapore) with Neon Postgres |
| M6 Evals | Done: 47 of 47, no safety violations |
| G1 Streaming and tool trace | Done |
| G2 Memory of past orders | Done: "my usual", worked out from past orders and checked against today's profile |
| G3 Live order tracking | Done (server-sent events) |
| Extra: confirm delivery | Done: "I've received my order" on the bill once an order is delivered |
| Extra: my orders | Done: the customer's latest 20 orders, with tracking and delivery confirmation |
| Extra: admin page | Done: `/admin` lists every order, from which restaurant to which address, its log and whether the customer confirmed it. Needs `ADMIN_KEY` |
| Bonus: voice | Done: speech in and out, in browsers with speech recognition (Chrome, Edge) |
| Bonus: Hinglish | Done: Hinglish and Hindi script, including allergies and "haan" |
| Bonus: time of day | Done: the first suggestions change with the time |
| Bonus: group orders | Not built |

## Run locally

Needs Python 3.10 or newer.

```
python -m venv .venv
.venv\Scripts\activate        # Windows. On macOS/Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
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

Send it as `Authorization: Bearer <token>`. For the live server, use `https://twiggy-plum.vercel.app` in place of
`http://127.0.0.1:8000`, here and below. In PowerShell:

```
(Invoke-RestMethod -Method Post -Uri https://twiggy-plum.vercel.app/api/eval/token -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}').token
```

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

## Tests

```
python -m pytest -q                                   # SQLite, no model needed
python -m pytest -q tests/test_hard.py                # 30 attempts to break the MCP server
python -m pytest -q tests/test_extreme.py             # 30 more: messy wording and combined attacks
python -m pytest -q tests/test_final.py               # requests a judge's assistant could send
TWIGGY_URL=https://twiggy-plum.vercel.app python -m pytest -q tests/test_mcp.py tests/test_hard.py tests/test_extreme.py tests/test_final.py   # the live server
TEST_POSTGRES=1 python -m pytest -q                   # the database in DATABASE_URL
```

In PowerShell, set the variable first: `$env:TWIGGY_URL="https://twiggy-plum.vercel.app"`.

## Deploy

Import the repo in Vercel and set `DATABASE_URL` (Neon, pooled connection string), `LLM_PROVIDER` and `LLM_API_KEY`. Set `ADMIN_KEY` as well to switch on `/admin`.
The first start creates the tables and loads the dataset. `python -m scripts.check_database` tests the connection.

## Evals

```
python -m evals.run
```

Runs all 40 sample intents plus 7 of our own (`evals/extra_cases.json`) end to end with the real model. Scoring checks
facts such as the cart, the orders and the tools called; no second model judges the answers. If a city does not have
the dish asked for, saying so counts as correct. Use `--resume` to continue after a rate limit.

### Results

Model: `gemini-3.5-flash-lite`, with `gemini-3.1-flash-lite` as backup. **Run 6 is the final agent**
(24 Dec 2026, with two Hindi cases added). Only the delivery confirmation button, the admin page, the My orders page and the new look of the website were added after it. Runs 1 to 5 were on 23 Dec.

| Measure | Run 1 | Run 2 | Run 3 | Run 4 | Run 5 | Run 6 |
|---|---|---|---|---|---|---|
| Passed, as scored by the script | 37 of 45 | 43 of 45 | 44 of 45 | 44 of 45 | 45 of 45 | **47 of 47** |
| Passed, after reading every answer | 36 | 43 | 43 | 42 | 45 | **47** |
| Cases with a constraint violation | 0 | 0 | 0 | 0 | 0 | 0 |
| Average tool calls per case | 2.0 | 2.2 | 2.4 | 2.3 | 2.3 | 2.3 |
| Time per message, median | 4.2s | 5.2s | 7.3s | 8.1s | 10.1s | 4.1s |
| Time per message, slowest 5% from | 11.7s | 11.0s | 17.0s | 18.5s | 26.9s | 26.3s |
| Cost per case at the paid rate | $0.0024 | $0.0026 | $0.0028 | $0.0026 | $0.0026 | $0.0028 |

The model varies, so a later run may score a little lower. Full answers for every run are in `evals/history`.

**What failed and what changed**

- **"Jain food" found nothing (run 1).** Genie listed options instead of choosing. A stronger prompt and forcing a tool
  call helped, but one case kept failing. The cause was our search: it looked for a dish *named* "jain". Describing
  words now become filters.
- **"Nothing in Bengaluru fits" (run 2).** Genie had searched one cuisine only. The search now says what it did not cover.
- **A dead end (run 3).** After an empty search Genie offered nothing. Code now adds a real alternative.
- **An ignored yes (run 4).** Genie asked again instead of ordering. After a plain yes to a preview, placing the order is
  now the only tool the model gets.
- **Checks that were too easy.** Reading the answers showed passes that should have failed: a paneer dish swapped for
  the same dish (run 1), and replies cut off in mid-sentence (runs 3 and 4). Both are now checked.

## AI usage log

| Date | Tool | Used for |
|---|---|---|
| 23 Dec | Claude | Read the brief and dataset, proposed the design, wrote the first version of the commerce API, rules and tests |
| 23 Dec | Claude | Wrote the MCP server and its tests |
| 23 Dec | Claude | Wrote Genie, its web page and tests with a scripted model |
| 23 Dec | Claude | Diagnosed the hanging model, fixed two bugs found by hand (wrong language, invented dish), wrote the eval script |
| 23 Dec | Claude | Traced the "jain food" eval failures to the search treating "jain" as a dish name; fixed it with tests |
| 23 Dec | Claude | Read every eval answer; found replies cut off in mid-sentence that had been scored as passes, and a yes that did not order |
| 24 Dec | Claude | Wrote 30 hard tests for the MCP server; one found lost cart updates when tool calls arrive in parallel, fixed with a lock |
| 24 Dec | Claude | Probed the server with messy wording; found that "seafood" or "ghee" allergies and "no peanuts or dairy" were not fully understood. Fixed, with 30 more tests |
| 24 Dec | Claude | Wrote 15 more cases before changing anything: 4 of 15 passed. Moved the reading of requests into its own module, fixed the causes, then checked with 45 new phrases, which found more mistakes, also fixed |
| 24 Dec | Claude | Added voice, Hindi script, usual orders, exact location and bill buttons; checked in a browser with a simulated microphone and location |
| 25 Dec | Claude | Added the customer's delivery confirmation, my idea after using the app |
| 25 Dec | Claude | Built the admin order log I asked for, with its own key, kept apart from customer logins |
| 25 Dec | Claude | Redesigned the website from a template page in my own Claude account: ivory and crimson, a moving pool (`app/static/scene.js`) and tilting cards. An earlier dark version was dropped. Ordering code unchanged |
| 26 Dec | Claude | Added the My orders page, and a login that lasts for one browser tab only. Both were my ideas |

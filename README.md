# Twiggy Genie

Food ordering for AI assistants: a commerce API, an MCP server and Genie, a web agent, sharing one set of safety rules.

## Status

| Part | State |
|---|---|
| M1 Auth and profile | API done |
| M2 Commerce API | Done |
| M3 MCP server | Not started |
| M4 Genie agent | Not started |
| M5 Guardrails in code | Done in the shared rules layer |
| M6 Evals | Not started |

## Run locally

Needs Python 3.10 or newer.

```
python -m venv .venv
.venv\Scripts\activate        # Windows. On macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q
python -m uvicorn app.main:app --reload
```

The first start creates a local SQLite file and loads the dataset. Set `DATABASE_URL` (see `.env.example`) to use Postgres.

## Get a test token

```
curl -X POST http://127.0.0.1:8000/api/eval/token -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Send it as `Authorization: Bearer <token>`.

## AI usage log

| Date | Tool | Used for |
|---|---|---|
| 23 Dec | Claude | Read the brief and dataset, proposed the design, wrote the first version of the commerce API, rules and tests |

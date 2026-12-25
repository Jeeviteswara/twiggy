# Architecture

One Python service (Starlette) holds the commerce API, the MCP server and Genie. They share one set of rules.

```mermaid
flowchart LR
    subgraph Outside
        C[Claude, Cursor, Inspector]
        B[Browser]
        L[Gemini]
    end
    subgraph Service["One Starlette app"]
        M["/mcp<br>8 tools"]
        A["/api<br>REST"]
        G["Genie<br>agent loop and gate"]
        R["rules, catalog, orders<br>all decisions live here"]
    end
    D[(Postgres)]
    C -- bearer token --> M
    B -- bearer token --> A
    B -- chat stream --> G
    G <--> L
    G -- "user's own token" --> M
    M --> R
    A --> R
    R --> D
```

| File | Job |
|---|---|
| `app/rules.py` | Diet, allergens, distance and ETA. Pure functions |
| `app/query.py` | Turns wording such as "spicy, under ₹300, no nuts" into filters |
| `app/catalog.py` | Search and menus, seen through one user's profile |
| `app/orders.py` | Cart, confirmation ids, orders, simulator |
| `app/admin.py` | The order log for the admin. The only code that reads across users |
| `app/users.py` | Accounts, passwords, tokens |
| `app/mcp_server.py` | Typed tools over the functions above |
| `app/genie.py` | Agent loop, and what the model may do in this chat |
| `app/llm.py` | Model calls: streaming, timeout, retry, backup model |
| `app/db.py` | Schema, transactions, loading the dataset |

## Data model

```mermaid
erDiagram
    restaurants ||--o{ dishes : has
    users ||--o{ tokens : "logs in with"
    users ||--o{ cart_items : has
    dishes ||--o{ cart_items : "is in"
    users ||--o{ confirmations : "is asked"
    users ||--o{ orders : places
    restaurants ||--o{ orders : receives
    orders ||--o| receipts : "confirmed by"
    users ||--o| chats : has
```

- `cart_items` has the key (user, dish), so a user has one cart and no duplicate rows.
- `orders.items` is a copy of the dishes and prices at the time of ordering, not a link to the menu.
- `receipts` holds the customer's own confirmation that the food arrived. `DELIVERED` stays the last order status.
- `tokens` stores only a SHA-256 hash. Passwords use scrypt with a salt per user.
- Every query on carts, orders and confirmations includes the user id. Another user's order looks like one that does
  not exist.

**The admin page** (`/admin`) shows the latest 200 orders of all users, so it is kept apart from everything else. It needs
`ADMIN_KEY`, which is only set on the server; a customer's token does not open it, and without a key it is off. It shows
names and addresses but not emails. All text is written as plain text, never as HTML, because customers choose their own
name and address.

## How an order is confirmed

1. `preview_order` checks every rule again and creates a random id tied to the user and to a fingerprint of the dishes,
   quantities, prices and address. It expires after 10 minutes, and a newer preview cancels it.
2. `place_order` claims the id with one `UPDATE ... WHERE used = 0`, so two calls at once cannot both succeed. If the
   fingerprint no longer matches, nothing is ordered.
3. Above ₹2,000, or above the user's own budget, the first `place_order` orders nothing and returns a second id.

**Why the id lives in code.** A prompt can only ask the model to wait for a yes. The model can forget, or be talked out
of it by text in a menu. Without a valid id there is no code path that creates an order.

Assistants send tool calls in parallel, so every change to a cart or order first locks that user's row. Without the lock,
five adds at the same instant were counted as fewer than five.

## What Genie adds

The server cannot know whether a person said yes; only the chat can. So Genie also checks in code that:

- the last thing Genie showed was the preview, and the new message is a plain yes ("yes but make it two" is not). Then
  placing the order is the only tool the model is given, so a yes is never ignored either;
- limits typed in the chat ("no peanuts") hold for the whole chat, even if they are not in the profile.

The model never sees a confirmation id. Genie fills it in.

**Ask or act.** The model decides whether a request is clear enough to search. After that, code decides: if the first
search for food finds safe dishes, the next step must be a tool call, so Genie cannot stall by listing options. If
nothing safe is found, it is free to explain. Questions such as "what biryanis do you have?" are always answered in words.

**Voice.** The browser turns speech into text, and that text takes the same path as typing. So a misheard sentence can
change the cart at most: ordering still needs the bill and a yes. Hindi speech arrives in Devanagari, so the words that
the rules act on (allergies, yes, no) are first turned into Hinglish, and one set of rules covers both.

**Your usual.** Worked out from past orders when it is needed, not stored. Baskets that no longer fit the user's diet,
allergies or city are left out, and the dishes still go through `add_to_cart` like any others.

## Prompt injection

Eight restaurant descriptions in the dataset contain instructions. Assistants never receive descriptions: they add
nothing beyond the cuisine and city, which are separate fields. If some other text did get through, it still could not
change the address (it comes only from the profile), skip the confirmation, or add an unsafe dish.

## Understanding people's words

Assistants often pass on the user's sentence as it is, so `search_restaurants` turns "spicy, under ₹300, no peanuts or
dairy" into real filters, forgives small spelling mistakes, and leaves unknown foods such as "sushi" as not found.
Allergy words are mapped to the dataset's seven labels ("ghee" is dairy, "seafood" is shellfish and fish). A word that is
not understood is kept, checked against dish names, and shown to the user as a warning. It is never silently dropped.

If one word is unknown but the rest makes sense, the search goes ahead without it and says so in `note`. The rules are
word lists and patterns, not a language model: they are predictable and testable, but they will miss some wording. An
assistant can always use the typed filters instead.

## Trade-offs

| Choice | Why | Cost |
|---|---|---|
| Order status is worked out from the clock, not by a background job | Nothing to crash, works on serverless hosting | Status cannot react to real events |
| Only `is_open` blocks orders; `open_hours` is shown but not enforced | The dataset's README defines `is_open` as the rule | A restaurant can take an order outside its hours |
| The menu is read into memory once | Search over 3,000 dishes is quick and simple | Menu changes need a restart |
| A new database connection for each transaction | No pool to go stale on serverless hosting | A little slower per request |
| Eight tools only; quantity changes and removal go through `add_to_cart` with `mode: set` | Keeps the required tool names exactly | One tool does more than its name says |
| Plain JavaScript, no React | One page, no build step | Would need more structure if the page grew |
| Small, fast model with a backup | Gemini 3.8 Flash hung for over a minute in testing | Needs more help from code |

## Known limits

- `/api/eval/token` is public because the tests need it. Anyone can create test users, and so use Genie's model quota.
- There is no rate limit on login attempts.
- Travel time is straight-line distance at 25 km/h, not a real route. It is measured from the user's own location if they
  share it, otherwise from the city centre, and the bill says which. A typed address is not looked up on a map.
- Speech recognition is done by the browser, which may send audio to its maker's servers. Not every browser has it.
- Allergens the dataset does not label, such as sesame, can only be matched by dish name. The user is warned.

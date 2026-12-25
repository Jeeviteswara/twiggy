"""HTTP layer: turns requests into calls to the modules above, and errors into JSON."""
import asyncio
import json
import os
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.middleware import Middleware
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import admin, catalog, config, db, genie, mcp_server, orders, users
from .errors import TwiggyError


async def _body(request: Request) -> dict:
    raw = await request.body()
    try:
        data = json.loads(raw) if raw else {}
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise TwiggyError("INVALID_JSON", "The body must be a JSON object")
    return data


def _bearer(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


def public(action, status: int = 200):
    """Route without login: action(body)."""
    async def endpoint(request: Request):
        return JSONResponse(await run_in_threadpool(action, await _body(request)), status)
    return endpoint


def private(action):
    """Route that needs a token: action(user, body, request)."""
    async def endpoint(request: Request):
        user = await run_in_threadpool(users.user_for_token, _bearer(request))
        return JSONResponse(await run_in_threadpool(action, user, await _body(request), request))
    return endpoint


def admin_only(action):
    """Route that needs the admin key. Customer tokens do not work here."""
    async def endpoint(request: Request):
        admin.check_key(_bearer(request))
        return JSONResponse(await run_in_threadpool(action), headers={"Cache-Control": "no-store"})
    return endpoint


def _number(params, name: str, kind=int):
    if not params.get(name):
        return None
    try:
        return kind(params[name])
    except ValueError:
        raise TwiggyError("INVALID_FILTER", f"{name} must be a number")


def _flag(params, name: str) -> bool:
    return params.get(name, "").lower() in ("1", "true", "yes")


def _search(user, _body, request):
    p = request.query_params
    return catalog.search(
        user, query=p.get("q", ""), cuisine=p.get("cuisine"), veg_only=_flag(p, "veg"),
        min_price=_number(p, "min_price"), max_price=_number(p, "max_price"),
        min_rating=_number(p, "min_rating", float), max_eta_minutes=_number(p, "max_eta"),
        min_spice=_number(p, "min_spice"), max_spice=_number(p, "max_spice"),
        include_closed=_flag(p, "include_closed"), limit=_number(p, "limit") or 10)


def _add(user, body, _request):
    return orders.add_to_cart(user, body.get("dish_id", ""), body.get("quantity", 1),
                              body.get("mode", "add"), body.get("replace_cart") is True)


def _event_stream(events) -> StreamingResponse:
    """Send dicts to the browser as server-sent events."""
    async def lines():
        async for event in events:
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    return StreamingResponse(lines(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


async def _chat(request: Request):
    token = _bearer(request)
    user = await run_in_threadpool(users.user_for_token, token)
    text = str((await _body(request)).get("message") or "").strip()
    if not 1 <= len(text) <= 1000:
        raise TwiggyError("INVALID_MESSAGE", "Write a message of up to 1,000 characters")
    return _event_stream(genie.stream_turn(request.app, token, user, text))


async def _order_events(request: Request):
    """Pushes the order each time its status changes, until it is finished."""
    user = await run_in_threadpool(users.user_for_token, _bearer(request))
    order = await run_in_threadpool(orders.track_order, user, request.path_params["id"])

    async def changes():
        current, last = order, None
        while True:
            if current["status"] != last:
                last = current["status"]
                yield current
            if last in ("DELIVERED", "CANCELLED"):
                return
            await asyncio.sleep(2)
            current = await run_in_threadpool(orders.track_order, user, order["order_id"])
    return _event_stream(changes())


_PAGE_HEADERS = {"Content-Security-Policy": "default-src 'self'; style-src 'self' https://fonts.googleapis.com; "
                                            "font-src https://fonts.gstatic.com; frame-ancestors 'none'"}


async def _page(_request):
    return FileResponse(config.ROOT / "app" / "static" / "index.html", headers=_PAGE_HEADERS)


async def _admin_page(_request):
    return FileResponse(config.ROOT / "app" / "static" / "admin.html",
                        headers={**_PAGE_HEADERS, "X-Robots-Tag": "noindex"})


async def _on_error(_request, error: TwiggyError):
    return JSONResponse({"error": {"code": error.code, "message": error.message}}, error.status)


API_ROUTES = [
    Route("/", _page),
    Route("/admin", _admin_page),
    Route("/api/admin/orders", admin_only(admin.order_log)),
    Mount("/static", app=StaticFiles(directory=config.ROOT / "app" / "static")),
    Route("/api/chat", _chat, methods=["POST"]),
    Route("/api/chat", private(lambda u, b, r: genie.history(u))),
    Route("/api/chat", private(lambda u, b, r: genie.reset(u)), methods=["DELETE"]),
    Route("/api/orders/{id}/events", _order_events),
    Route("/api/health", public(lambda _: {"ok": True})),
    Route("/api/eval/token", public(lambda b: {"token": users.create_eval_user(b)}), methods=["POST"]),
    Route("/api/signup", public(lambda b: {"token": users.sign_up(b)}, 201), methods=["POST"]),
    Route("/api/login", public(lambda b: {"token": users.log_in(b)}), methods=["POST"]),
    Route("/api/profile", private(lambda u, b, r: users.profile_view(u))),
    Route("/api/profile", private(lambda u, b, r: users.profile_view(users.update_profile(u, b))), methods=["PATCH"]),
    Route("/api/restaurants", private(_search)),
    Route("/api/restaurants/{id}/menu", private(lambda u, b, r: catalog.menu(u, r.path_params["id"]))),
    Route("/api/cart", private(lambda u, b, r: orders.view_cart(u))),
    Route("/api/cart", private(lambda u, b, r: orders.clear_cart(u)), methods=["DELETE"]),
    Route("/api/cart/items", private(_add), methods=["POST"]),
    Route("/api/orders/usual", private(lambda u, b, r: orders.usual(u))),
    Route("/api/orders/preview", private(lambda u, b, r: orders.preview_order(u)), methods=["POST"]),
    Route("/api/orders", private(lambda u, b, r: orders.list_orders(u))),
    Route("/api/orders", private(lambda u, b, r: orders.place_order(u, b.get("confirmation_id", ""))),
          methods=["POST"]),
    Route("/api/orders/{id}", private(lambda u, b, r: orders.track_order(u, r.path_params["id"]))),
    Route("/api/orders/{id}/received", private(lambda u, b, r: orders.confirm_received(u, r.path_params["id"])),
          methods=["POST"]),
    Route("/api/orders/{id}/cancel", private(lambda u, b, r: orders.cancel_order(u, r.path_params["id"])),
          methods=["POST"]),
]


def create_app() -> Starlette:
    server = mcp_server.build()
    mcp_app = mcp_server.http_app(server)

    @asynccontextmanager
    async def lifespan(_app):
        if os.environ.get("VERCEL") and not config.DATABASE_URL:
            raise RuntimeError("Set DATABASE_URL in the Vercel project settings")
        await run_in_threadpool(db.init)
        async with server.session_manager.run():
            yield

    return Starlette(
        lifespan=lifespan,
        exception_handlers={TwiggyError: _on_error},
        # Any origin is fine: we use bearer tokens, never cookies, so another site can't act as the user.
        middleware=[Middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
                               expose_headers=["Mcp-Session-Id", "WWW-Authenticate"])],
        # The MCP app serves /mcp itself. It goes last because a mount at "/" matches everything.
        routes=[*API_ROUTES, Mount("/", app=mcp_app)],
    )


app = create_app()

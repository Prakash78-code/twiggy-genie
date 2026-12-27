import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel

from app import service
from app.agent import run_genie_turn
from app.auth_ctx import bind_user_id
from app.mcp_server import mcp

BASE = Path("data/twiggy_genie_v1")
RESTAURANTS = json.loads((BASE / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((BASE / "dishes.json").read_text(encoding="utf-8"))
INTENTS = json.loads((BASE / "intents.json").read_text(encoding="utf-8"))

service.init_service_db()


def _resolve_mcp_app() -> Any:
    builder = getattr(mcp, "streamable_http_app", None)
    if callable(builder):
        return builder()
    fallback_builder = getattr(mcp, "build_mcp_asgi_app", None)
    if callable(fallback_builder):
        return fallback_builder()
    raise RuntimeError("MCP server does not expose an ASGI app builder")


mcp_app = _resolve_mcp_app()


def _resolve_mcp_lifespan(target_app: Any) -> Any:
    router = getattr(target_app, "router", None)
    router_lifespan = getattr(router, "lifespan_context", None)
    if callable(router_lifespan):
        return router_lifespan

    app_lifespan = getattr(target_app, "lifespan", None)
    if callable(app_lifespan):
        return app_lifespan

    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    mcp_lifespan = _resolve_mcp_lifespan(mcp_app)
    if mcp_lifespan is not None:
        async with mcp_lifespan(mcp_app):
            yield
    else:
        yield


app = FastAPI(title="Twiggy Genie", lifespan=lifespan)


class AuthReq(BaseModel):
    name: str | None = None
    email: str
    password: str


class ProfileReq(BaseModel):
    address: str | None = None
    city: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    max_budget: float | None = None


class CartAddReq(BaseModel):
    dish_id: str
    qty: int = 1


class CartUpdateReq(BaseModel):
    dish_id: str
    qty: int


class ConfirmOrderReq(BaseModel):
    confirmation_token: str
    user_reply: str


class ChatReq(BaseModel):
    message: str
    confirmation_token: str | None = None
    user_reply: str | None = None


def require_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing_bearer_token")
    token = authorization.removeprefix("Bearer ").strip()
    user = service.get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=403, detail="invalid_token")
    return user


@app.middleware("http")
async def mcp_auth_middleware(request: Request, call_next):
    if request.url.path.startswith("/mcp"):
        auth_header = request.headers.get("authorization")
        if not auth_header or not auth_header.startswith("Bearer "):
            return JSONResponse(status_code=401, content={"detail": "missing_bearer_token"})
        user = service.get_user_by_token(auth_header.removeprefix("Bearer ").strip())
        if not user:
            return JSONResponse(status_code=403, content={"detail": "invalid_token"})
        with bind_user_id(user["user_id"]):
            return await call_next(request)
    return await call_next(request)


@app.get("/health")
def health():
    return {
        "status": "ok",
        "restaurants": len(RESTAURANTS),
        "dishes": len(DISHES),
        "intents": len(INTENTS),
        "restaurant_sample": RESTAURANTS[0] if RESTAURANTS else {},
        "dish_sample": DISHES[0] if DISHES else {},
        "intent_sample": INTENTS[0] if INTENTS else {},
    }


@app.post("/auth/signup")
def signup(req: AuthReq):
    try:
        return service.signup_user(req.name or req.email.split("@")[0], req.email, req.password)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/auth/login")
def login(req: AuthReq):
    user = service.login_user(req.email, req.password)
    if not user:
        raise HTTPException(status_code=401, detail="invalid_credentials")
    return user


@app.get("/profile")
def read_profile(user: dict = Depends(require_user)):
    return service.get_profile(user["user_id"])


@app.put("/profile")
def write_profile(req: ProfileReq, user: dict = Depends(require_user)):
    return service.update_profile(user["user_id"], req.model_dump(exclude_none=True))


@app.get("/cart")
def read_cart(user: dict = Depends(require_user)):
    return service.get_cart(user["user_id"])


@app.post("/cart/add")
def add_cart(req: CartAddReq, user: dict = Depends(require_user)):
    try:
        return service.add_to_cart(user["user_id"], req.dish_id, req.qty)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/cart/update")
def update_cart(req: CartUpdateReq, user: dict = Depends(require_user)):
    return service.update_cart_item(user["user_id"], req.dish_id, req.qty)


@app.post("/orders/prepare")
def prepare_order_route(user: dict = Depends(require_user)):
    try:
        return service.prepare_order(user["user_id"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/orders/confirm")
def confirm_order_route(req: ConfirmOrderReq, user: dict = Depends(require_user)):
    try:
        return service.confirm_order(user["user_id"], req.confirmation_token, req.user_reply)
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/orders")
def my_orders(user: dict = Depends(require_user)):
    return {"user_id": user["user_id"], "orders": service.list_orders(user["user_id"])}


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: dict = Depends(require_user)):
    try:
        return service.cancel_order(user["user_id"], order_id)
    except PermissionError as exc:
        raise HTTPException(status_code=404, detail="order_not_found_or_not_cancellable")


@app.post("/chat")
def chat_route(req: ChatReq, user: dict = Depends(require_user)):
    try:
        return run_genie_turn(
            user_id=user["user_id"],
            message=req.message,
            confirmation_token=req.confirmation_token,
            user_reply=req.user_reply,
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/", response_class=HTMLResponse)
def genie_ui():
    return """
<!doctype html>
<html>
<head>
  <meta charset="utf-8" />
  <title>Twiggy Genie</title>
  <style>
    body { font-family: Arial, sans-serif; max-width: 760px; margin: 32px auto; padding: 0 16px; background: #0f172a; color: #e2e8f0; }
    .card { background: #1e293b; border-radius: 10px; padding: 16px; margin-bottom: 14px; }
    .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    input, button { padding: 8px 12px; border-radius: 6px; border: 1px solid #334155; }
    input { flex: 1; min-width: 220px; background: #0f172a; color: #fff; }
    button { background: #f97316; color: #fff; border: none; cursor: pointer; font-weight: 600; }
    button.secondary { background: #334155; }
    pre { white-space: pre-wrap; background: #0f172a; padding: 12px; border-radius: 8px; font-size: 13px; }
  </style>
</head>
<body>
  <h2>Twiggy Genie — MCP Food Concierge</h2>
  <div class="card">
    <div class="row">
      <label>Bearer Token:</label>
      <input id="token" value="tok_user_1" style="max-width:240px" />
      <button onclick="loadOrders()">My Orders</button>
      <button class="secondary" onclick="checkHealth()">Health</button>
    </div>
    <pre id="ordersBox">Click "My Orders" to verify auth & per-user isolation.</pre>
  </div>
  <div class="card">
    <div class="row">
      <input id="query" placeholder="e.g. veg dishes under 250, no peanuts" />
      <button onclick="sendChat()">Ask Genie</button>
      <button class="secondary" onclick="confirmPendingOrder()">Confirm Order</button>
    </div>
    <pre id="outBox">Ready.</pre>
  </div>
  <script>
    let pendingToken = null;

    async function checkHealth() {
      const r = await fetch('/health');
      document.getElementById('outBox').textContent = JSON.stringify(await r.json(), null, 2);
    }

    async function loadOrders() {
      const tok = document.getElementById('token').value.trim();
      const r = await fetch('/orders', { headers: { Authorization: 'Bearer ' + tok } });
      document.getElementById('ordersBox').textContent = JSON.stringify(await r.json(), null, 2);
    }

    async function sendChat(overrideToken = null, overrideReply = null) {
      const tok = document.getElementById('token').value.trim();
      const msg = document.getElementById('query').value.trim() || 'veg dishes under 250, no peanuts';
      const body = { message: msg };
      if (overrideToken) {
        body.confirmation_token = overrideToken;
        body.user_reply = overrideReply || 'yes';
      }
      const r = await fetch('/chat', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: 'Bearer ' + tok,
        },
        body: JSON.stringify(body),
      });
      const data = await r.json();
      if (data && data.confirmation_token) {
        pendingToken = data.confirmation_token;
      }
      document.getElementById('outBox').textContent = JSON.stringify(data, null, 2);
    }

    async function confirmPendingOrder() {
      if (!pendingToken) {
        document.getElementById('outBox').textContent = 'No pending confirmation_token. Pehle "checkout" / "prepare order" bhejo.';
        return;
      }
      const tokToUse = pendingToken;
      pendingToken = null;
      await sendChat(tokToUse, 'yes');
    }
  </script>
</body>
</html>
"""


app.mount("/mcp", mcp_app)
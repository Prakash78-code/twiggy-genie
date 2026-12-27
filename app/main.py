import json
from pathlib import Path
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse
from app.db import cancel_user_order, get_user_by_token, init_db, list_user_orders

app = FastAPI(title="Twiggy Genie")
BASE = Path("data/twiggy_genie_v1")
RESTAURANTS = json.loads((BASE / "restaurants.json").read_text(encoding="utf-8"))
DISHES = json.loads((BASE / "dishes.json").read_text(encoding="utf-8"))
INTENTS = json.loads((BASE / "intents.json").read_text(encoding="utf-8"))

init_db()


def require_user(authorization: str | None = Header(default=None)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="missing_bearer_token")
    token = authorization.removeprefix("Bearer ").strip()
    user = get_user_by_token(token)
    if not user:
        raise HTTPException(status_code=403, detail="invalid_token")
    return user


@app.get("/health")
def health():
    return {
        "restaurants": len(RESTAURANTS),
        "dishes": len(DISHES),
        "intents": len(INTENTS),
        "restaurant_sample": RESTAURANTS[0] if RESTAURANTS else {},
        "dish_sample": DISHES[0] if DISHES else {},
        "intent_sample": INTENTS[0] if INTENTS else {},
    }


@app.get("/orders")
def my_orders(user: dict = Depends(require_user)):
    return {"user_id": user["user_id"], "orders": list_user_orders(user["user_id"])}


@app.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: dict = Depends(require_user)):
    ok = cancel_user_order(user["user_id"], order_id)
    if not ok:
        raise HTTPException(status_code=404, detail="order_not_found_or_not_cancellable")
    return {"order_id": order_id, "user_id": user["user_id"], "status": "cancelled"}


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
    input, button { padding: 8px 12px; border-radius: 6px; border: 1px solid #334155; }
    input { width: 68%; background: #0f172a; color: #fff; }
    button { background: #f97316; color: #fff; border: none; cursor: pointer; font-weight: 600; }
    pre { white-space: pre-wrap; background: #0f172a; padding: 12px; border-radius: 8px; font-size: 13px; }
  </style>
</head>
<body>
  <h2>Twiggy Genie — MCP Food Concierge</h2>
  <div class="card">
    <label>Bearer Token:</label>
    <input id="token" value="tok_user_1" style="width:220px" />
    <button onclick="loadOrders()">My Orders</button>
    <pre id="ordersBox">Click "My Orders" to verify auth & per-user isolation.</pre>
  </div>
  <div class="card">
    <input id="query" placeholder="e.g. veg dishes under 250, no peanuts" />
    <button onclick="checkHealth()">Health</button>
    <pre id="outBox">Ready.</pre>
  </div>
  <script>
    async function checkHealth() {
      const r = await fetch('/health');
      document.getElementById('outBox').textContent = JSON.stringify(await r.json(), null, 2);
    }
    async function loadOrders() {
      const tok = document.getElementById('token').value.trim();
      const r = await fetch('/orders', { headers: { Authorization: 'Bearer ' + tok } });
      document.getElementById('ordersBox').textContent = JSON.stringify(await r.json(), null, 2);
    }
  </script>
</body>
</html>
"""
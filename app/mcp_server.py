import uuid
from typing import Any
from mcp.server.fastmcp import FastMCP
from app.guardrails import check_dish_safety, sanitize_menu_text

mcp = FastMCP("twiggy-genie-mcp")

# Per-user isolated state (replace with SQLite-backed store in next step)
CARTS: dict[str, dict[str, list[dict[str, Any]]]] = {}
PENDING_CONFIRMATIONS: dict[str, dict[str, Any]] = {}
ORDERS: dict[str, list[dict[str, Any]]] = {}

def _load_data() -> tuple[list[dict], list[dict]]:
    from app.main import DISHES, RESTAURANTS
    return RESTAURANTS, DISHES

def _user_cart(user_id: str) -> list[dict[str, Any]]:
    CARTS.setdefault(user_id, {}).setdefault("default", [])
    return CARTS[user_id]["default"]

@mcp.tool()
def search_dishes(
    user_id: str,
    city: str | None = None,
    max_price: float | None = None,
    max_eta_mins: int | None = None,
    veg_only: bool = False,
    exclude_allergens: list[str] | None = None,
    open_only: bool = True,
) -> dict[str, Any]:
    """Search dishes with deterministic safety, budget, ETA, and allergen guardrails."""
    restaurants, dishes = _load_data()
    rest_by_id = {
        (r.get("id") or r.get("restaurant_id")): r for r in restaurants
    }
    req = {
        "veg_only": veg_only,
        "exclude_allergens": exclude_allergens or [],
        "max_price": max_price,
        "max_eta_mins": max_eta_mins,
    }
    safe_items = []
    for d in dishes:
        r_id = d.get("restaurant_id") or d.get("rest_id")
        r = rest_by_id.get(r_id, {})
        if open_only and r.get("is_open") is False:
            continue
        if city and str(r.get("city", "")).lower() != city.lower():
            continue
        ok, _ = check_dish_safety(d, r, req)
        if not ok:
            continue
        safe_items.append({
            "dish_id": d.get("id") or d.get("dish_id"),
            "name": sanitize_menu_text(d.get("name")),
            "price": d.get("price"),
            "is_veg": d.get("is_veg"),
            "restaurant_id": r_id,
            "restaurant_name": sanitize_menu_text(r.get("name")),
            "eta_mins": r.get("eta_mins") or r.get("delivery_time_mins"),
            "notes": sanitize_menu_text(d.get("description")),
        })
    return {"user_id": user_id, "count": len(safe_items), "items": safe_items[:15]}

@mcp.tool()
def add_to_cart(user_id: str, dish_id: str, qty: int = 1) -> dict[str, Any]:
    """Add a dish to the authenticated user's isolated cart."""
    if qty < 1:
        return {"error": "qty_must_be_positive"}
    restaurants, dishes = _load_data()
    rest_by_id = {(r.get("id") or r.get("restaurant_id")): r for r in restaurants}
    dish = next((d for d in dishes if (d.get("id") or d.get("dish_id")) == dish_id), None)
    if not dish:
        return {"error": "dish_not_found"}
    r_id = dish.get("restaurant_id") or dish.get("rest_id")
    rest = rest_by_id.get(r_id, {})
    if rest.get("is_open") is False:
        return {"error": "restaurant_closed"}

    cart = _user_cart(user_id)
    cart.append({
        "dish_id": dish_id,
        "name": sanitize_menu_text(dish.get("name")),
        "price": float(dish.get("price") or 0),
        "qty": qty,
        "restaurant_id": r_id,
    })
    return {"user_id": user_id, "cart_items": cart}

@mcp.tool()
def prepare_order(user_id: str) -> dict[str, Any]:
    """Step 1 of checkout: validate cart & return a confirmation_token (does NOT place order)."""
    cart = _user_cart(user_id)
    if not cart:
        return {"error": "cart_empty"}
    restaurants, _ = _load_data()
    rest_by_id = {(r.get("id") or r.get("restaurant_id")): r for r in restaurants}
    for item in cart:
        rest = rest_by_id.get(item["restaurant_id"], {})
        if rest.get("is_open") is False:
            return {"error": "restaurant_closed", "restaurant_id": item["restaurant_id"]}

    subtotal = sum(i["price"] * i["qty"] for i in cart)
    token = f"cnf_{uuid.uuid4().hex[:12]}"
    PENDING_CONFIRMATIONS[token] = {
        "user_id": user_id,
        "items": list(cart),
        "subtotal": subtotal,
    }
    return {
        "status": "pending_confirmation",
        "confirmation_token": token,
        "subtotal": subtotal,
        "items": cart,
        "next_step": "Call confirm_order with confirmation_token and user_confirmed=True",
    }

@mcp.tool()
def confirm_order(user_id: str, confirmation_token: str, user_confirmed: bool) -> dict[str, Any]:
    """Step 2 of checkout: place order only after explicit user confirmation."""
    if not user_confirmed:
        return {"status": "cancelled", "reason": "user_did_not_confirm"}
    pending = PENDING_CONFIRMATIONS.get(confirmation_token)
    if not pending or pending["user_id"] != user_id:
        return {"error": "invalid_or_unauthorized_confirmation_token"}

    order = {
        "order_id": f"ord_{uuid.uuid4().hex[:10]}",
        "user_id": user_id,
        "status": "confirmed",
        "items": pending["items"],
        "subtotal": pending["subtotal"],
    }
    ORDERS.setdefault(user_id, []).append(order)
    CARTS[user_id] = {"default": []}
    del PENDING_CONFIRMATIONS[confirmation_token]
    return {"status": "confirmed", "order": order}
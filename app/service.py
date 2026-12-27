import json
import math
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

from app.guardrails import (
    check_dish_safety,
    estimate_eta_mins,
    extract_allergens,
    sanitize_menu_text,
)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "twiggy_genie_v1"
DB_PATH = ROOT / "data" / "twiggy_genie.sqlite"

CONFIRM_WORDS = {"yes", "y", "haan", "ha", "confirm", "ok", "okay", "approve"}


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _load_json(name: str) -> list[dict[str, Any]]:
    path = DATA_DIR / name
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def compute_eta_mins(
    dish: dict[str, Any],
    restaurant: dict[str, Any],
    user_lat: float | None = None,
    user_lng: float | None = None,
) -> int:
    r_lat = restaurant.get("lat") or restaurant.get("latitude")
    r_lng = restaurant.get("lng") or restaurant.get("lon") or restaurant.get("longitude")
    if user_lat is not None and user_lng is not None and r_lat is not None and r_lng is not None:
        dist_km = haversine_km(float(user_lat), float(user_lng), float(r_lat), float(r_lng))
        prep = int(dish.get("prep_minutes") or restaurant.get("avg_prep_minutes") or 18)
        travel = max(5, round(dist_km * 4.5))
        return prep + travel
    return estimate_eta_mins(dish, restaurant)


def init_service_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                password_hash TEXT,
                token TEXT UNIQUE NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_profiles (
                user_id TEXT PRIMARY KEY,
                address TEXT DEFAULT 'Connaught Place, Delhi',
                city TEXT DEFAULT 'Delhi',
                lat REAL DEFAULT 28.6315,
                lng REAL DEFAULT 77.2167,
                diet TEXT DEFAULT 'any',
                allergens_json TEXT DEFAULT '[]',
                max_budget REAL
            );
            CREATE TABLE IF NOT EXISTS cart_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                dish_id TEXT NOT NULL,
                restaurant_id TEXT NOT NULL,
                name TEXT NOT NULL,
                price REAL NOT NULL,
                qty INTEGER NOT NULL DEFAULT 1,
                UNIQUE(user_id, dish_id)
            );
            CREATE TABLE IF NOT EXISTS pending_confirmations (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                items_json TEXT NOT NULL,
                restaurant_id TEXT NOT NULL,
                total_amount REAL NOT NULL,
                requires_double_confirm INTEGER NOT NULL DEFAULT 0,
                first_confirmed INTEGER NOT NULL DEFAULT 0,
                expires_at INTEGER NOT NULL,
                used INTEGER NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                restaurant_id TEXT NOT NULL,
                items_json TEXT NOT NULL,
                total_amount REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'CONFIRMED',
                created_at INTEGER NOT NULL
            );
            """
        )
        for uid, name, email, tok in [
            ("u_demo_1", "Demo User 1", "demo1@twiggy.local", "tok_user_1"),
            ("u_demo_2", "Demo User 2", "demo2@twiggy.local", "tok_user_2"),
        ]:
            conn.execute(
                "INSERT OR IGNORE INTO users (user_id, name, email, password_hash, token) VALUES (?, ?, ?, ?, ?)",
                (uid, name, email, "demo", tok),
            )
            conn.execute(
                "INSERT OR IGNORE INTO user_profiles (user_id) VALUES (?)",
                (uid,),
            )


def get_user_by_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    raw = token.removeprefix("Bearer ").strip()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, name, email, token FROM users WHERE token = ?", (raw,)
        ).fetchone()
    return dict(row) if row else None


def signup_user(name: str, email: str, password: str) -> dict[str, Any]:
    init_service_db()
    uid = f"u_{uuid.uuid4().hex[:10]}"
    tok = f"tok_{uuid.uuid4().hex[:16]}"
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO users (user_id, name, email, password_hash, token) VALUES (?, ?, ?, ?, ?)",
            (uid, name.strip(), email.strip().lower(), password, tok),
        )
        conn.execute("INSERT INTO user_profiles (user_id) VALUES (?)", (uid,))
    return {"user_id": uid, "name": name.strip(), "email": email.strip().lower(), "token": tok}


def login_user(email: str, password: str) -> dict[str, Any] | None:
    init_service_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, name, email, token FROM users WHERE email = ? AND password_hash = ?",
            (email.strip().lower(), password),
        ).fetchone()
    return dict(row) if row else None


def get_profile(user_id: str) -> dict[str, Any]:
    init_service_db()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM user_profiles WHERE user_id = ?", (user_id,)).fetchone()
    if not row:
        return {"user_id": user_id, "diet": "any", "allergens": [], "city": "Delhi", "address": "", "max_budget": None}
    d = dict(row)
    d["allergens"] = json.loads(d.pop("allergens_json") or "[]")
    return d


def update_profile(user_id: str, data: dict[str, Any]) -> dict[str, Any]:
    init_service_db()
    cur = get_profile(user_id)
    address = data.get("address", cur.get("address", ""))
    city = data.get("city", cur.get("city", "Delhi"))
    lat = data.get("lat", cur.get("lat", 28.6315))
    lng = data.get("lng", cur.get("lng", 77.2167))
    diet = data.get("diet", cur.get("diet", "any"))
    allergens = data.get("allergens", cur.get("allergens", []))
    max_budget = data.get("max_budget", cur.get("max_budget"))
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO user_profiles (user_id, address, city, lat, lng, diet, allergens_json, max_budget)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                address=excluded.address, city=excluded.city, lat=excluded.lat, lng=excluded.lng,
                diet=excluded.diet, allergens_json=excluded.allergens_json, max_budget=excluded.max_budget
            """,
            (user_id, address, city, lat, lng, diet, json.dumps(allergens), max_budget),
        )
    return get_profile(user_id)


def _catalog() -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    restaurants = _load_json("restaurants.json")
    dishes = _load_json("dishes.json")
    r_map = {str(r.get("id") or r.get("restaurant_id")): r for r in restaurants}
    return r_map, dishes


def get_menu(restaurant_id: str) -> dict[str, Any]:
    r_map, dishes = _catalog()
    rest = r_map.get(str(restaurant_id))
    if not rest:
        return {"error": "restaurant_not_found", "restaurant_id": restaurant_id}
    items = []
    for d in dishes:
        rid = str(d.get("restaurant_id") or d.get("rest_id") or "")
        if rid == str(restaurant_id):
            items.append({
                **d,
                "description": sanitize_menu_text(str(d.get("description") or "")),
                "allergens_normalized": sorted(extract_allergens(d)),
                "eta_mins": compute_eta_mins(d, rest),
            })
    return {"restaurant": rest, "dishes": items}


def search_dishes(
    user_id: str,
    query: str = "",
    veg_only: bool = False,
    vegan_only: bool = False,
    jain_only: bool = False,
    exclude_allergens: list[str] | None = None,
    max_price: float | None = None,
    max_eta_mins: int | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    profile = get_profile(user_id)
    diet = (profile.get("diet") or "any").lower()
    veg_only = veg_only or diet in {"veg", "vegetarian", "vegan"}
    vegan_only = vegan_only or diet == "vegan"
    jain_only = jain_only or diet == "jain"
    merged_allergens = list(dict.fromkeys((profile.get("allergens") or []) + (exclude_allergens or [])))
    budget = max_price if max_price is not None else profile.get("max_budget")

    r_map, dishes = _catalog()
    q = (query or "").strip().lower()
    results: list[dict[str, Any]] = []

    for d in dishes:
        rid = str(d.get("restaurant_id") or d.get("rest_id") or "")
        rest = r_map.get(rid, {})
        name = str(d.get("name") or "")
        desc = sanitize_menu_text(str(d.get("description") or ""))
        if q and q not in name.lower() and q not in desc.lower():
            continue

        eta = compute_eta_mins(d, rest, profile.get("lat"), profile.get("lng"))
        req = {
            "veg_only": veg_only,
            "vegan_only": vegan_only,
            "jain_only": jain_only,
            "exclude_allergens": merged_allergens,
            "max_price": budget,
            "max_eta_mins": max_eta_mins,
        }
        dish_with_eta = {**d, "eta_mins": eta}
        ok, reasons = check_dish_safety(dish_with_eta, rest, req)
        if not ok:
            continue

        results.append({
            "dish_id": d.get("id") or d.get("dish_id"),
            "restaurant_id": rid,
            "restaurant_name": rest.get("name", rid),
            "name": name,
            "description": desc,
            "price": d.get("price"),
            "veg_type": d.get("veg_type"),
            "jain_friendly": bool(d.get("jain_friendly")),
            "eta_mins": eta,
            "safety_reasons": reasons,
        })
        if len(results) >= limit:
            break
    return results


def add_to_cart(user_id: str, dish_id: str, qty: int = 1) -> dict[str, Any]:
    init_service_db()
    if qty < 1:
        raise ValueError("qty must be >= 1")
    r_map, dishes = _catalog()
    dish = next((d for d in dishes if str(d.get("id") or d.get("dish_id")) == str(dish_id)), None)
    if not dish:
        raise ValueError(f"Dish not found: {dish_id}")
    rid = str(dish.get("restaurant_id") or dish.get("rest_id") or "")
    rest = r_map.get(rid, {})
    profile = get_profile(user_id)
    diet = (profile.get("diet") or "any").lower()
    eta = compute_eta_mins(dish, rest, profile.get("lat"), profile.get("lng"))
    ok, reasons = check_dish_safety(
        {**dish, "eta_mins": eta},
        rest,
        {
            "veg_only": diet in {"veg", "vegetarian", "vegan"},
            "vegan_only": diet == "vegan",
            "jain_only": diet == "jain",
            "exclude_allergens": profile.get("allergens") or [],
            "max_price": profile.get("max_budget"),
        },
    )
    if not ok:
        raise ValueError(f"Blocked by guardrails: {', '.join(reasons)}")

    price = float(dish.get("price") or 0)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO cart_items (user_id, dish_id, restaurant_id, name, price, qty)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id, dish_id) DO UPDATE SET qty = cart_items.qty + excluded.qty
            """,
            (user_id, str(dish_id), rid, str(dish.get("name") or dish_id), price, int(qty)),
        )
    return get_cart(user_id)


def get_cart(user_id: str) -> dict[str, Any]:
    init_service_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT dish_id, restaurant_id, name, price, qty FROM cart_items WHERE user_id = ?",
            (user_id,),
        ).fetchall()
    items = [dict(r) for r in rows]
    total = round(sum(float(i["price"]) * int(i["qty"]) for i in items), 2)
    return {"items": items, "total_amount": total}


def update_cart_item(user_id: str, dish_id: str, qty: int) -> dict[str, Any]:
    init_service_db()
    with get_conn() as conn:
        if qty <= 0:
            conn.execute("DELETE FROM cart_items WHERE user_id = ? AND dish_id = ?", (user_id, str(dish_id)))
        else:
            conn.execute(
                "UPDATE cart_items SET qty = ? WHERE user_id = ? AND dish_id = ?",
                (int(qty), user_id, str(dish_id)),
            )
    return get_cart(user_id)


def prepare_order(user_id: str) -> dict[str, Any]:
    cart = get_cart(user_id)
    if not cart["items"]:
        raise ValueError("Cart is empty")
    r_map, _ = _catalog()
    rid = cart["items"][0]["restaurant_id"]
    rest = r_map.get(rid, {})
    if rest.get("is_open") is False:
        raise ValueError("Restaurant is currently closed")

    total = float(cart["total_amount"])
    requires_double = 1 if total >= 2000.0 else 0
    token = f"cnf_{uuid.uuid4().hex[:12]}"
    expires_at = int(time.time()) + 600
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO pending_confirmations
                (token, user_id, items_json, restaurant_id, total_amount, requires_double_confirm, first_confirmed, expires_at, used)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?, 0)
            """,
            (token, user_id, json.dumps(cart["items"]), rid, total, requires_double, expires_at),
        )
    return {
        "confirmation_token": token,
        "restaurant_id": rid,
        "items": cart["items"],
        "total_amount": total,
        "requires_double_confirm": bool(requires_double),
        "message": (
            "Order >= ₹2,000: reply 'yes' once to stage, then 'yes' again to confirm."
            if requires_double
            else "Reply 'yes' to confirm this order."
        ),
    }


def confirm_order(user_id: str, confirmation_token: str, user_reply: str) -> dict[str, Any]:
    init_service_db()
    reply = (user_reply or "").strip().lower()
    if reply not in CONFIRM_WORDS:
        raise ValueError("Explicit user 'yes' is required to confirm order")

    now = int(time.time())
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM pending_confirmations WHERE token = ? AND user_id = ?",
            (confirmation_token, user_id),
        ).fetchone()
        if not row:
            raise PermissionError("Invalid confirmation token for this user")
        rec = dict(row)
        if rec["used"]:
            raise ValueError("Confirmation token already used")
        if now > int(rec["expires_at"]):
            raise ValueError("Confirmation token expired")

        if rec["requires_double_confirm"] and not rec["first_confirmed"]:
            conn.execute(
                "UPDATE pending_confirmations SET first_confirmed = 1 WHERE token = ?",
                (confirmation_token,),
            )
            return {
                "status": "PENDING_SECOND_CONFIRMATION",
                "confirmation_token": confirmation_token,
                "total_amount": rec["total_amount"],
                "message": "High-value order (>= ₹2,000): please reply 'yes' a second time to place order.",
            }

        order_id = f"ord_{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO orders (order_id, user_id, restaurant_id, items_json, total_amount, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'CONFIRMED', ?)
            """,
            (order_id, user_id, rec["restaurant_id"], rec["items_json"], rec["total_amount"], now),
        )
        conn.execute("UPDATE pending_confirmations SET used = 1 WHERE token = ?", (confirmation_token,))
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
    return {"order_id": order_id, "status": "CONFIRMED", "total_amount": rec["total_amount"]}


def list_orders(user_id: str) -> list[dict[str, Any]]:
    init_service_db()
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT order_id, restaurant_id, items_json, total_amount, status, created_at FROM orders WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["items"] = json.loads(d.pop("items_json") or "[]")
        out.append(d)
    return out


def get_order_status(user_id: str, order_id: str) -> dict[str, Any]:
    orders = list_orders(user_id)
    match = next((o for o in orders if o["order_id"] == order_id), None)
    if not match:
        raise PermissionError("Order not found for this user")
    return match


def cancel_order(user_id: str, order_id: str) -> dict[str, Any]:
    init_service_db()
    with get_conn() as conn:
        row = conn.execute(
            "SELECT status FROM orders WHERE order_id = ? AND user_id = ?",
            (order_id, user_id),
        ).fetchone()
        if not row:
            raise PermissionError("Order not found for this user")
        if row["status"] == "CANCELLED":
            return {"order_id": order_id, "status": "CANCELLED"}
        conn.execute(
            "UPDATE orders SET status = 'CANCELLED' WHERE order_id = ? AND user_id = ?",
            (order_id, user_id),
        )
    return {"order_id": order_id, "status": "CANCELLED"}
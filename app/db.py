import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

DB_PATH = Path("data/twiggy_genie.sqlite")

def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                token TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS cart_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                dish_id TEXT NOT NULL,
                name TEXT NOT NULL,
                price REAL NOT NULL,
                qty INTEGER NOT NULL,
                restaurant_id TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS pending_confirmations (
                token TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                items_json TEXT NOT NULL,
                subtotal REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                order_id TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                status TEXT NOT NULL,
                items_json TEXT NOT NULL,
                subtotal REAL NOT NULL
            );
            """
        )
        # Seed two demo users for per-user isolation tests
        for uid, tok, name in [
            ("u_demo_1", "tok_user_1", "Demo User 1"),
            ("u_demo_2", "tok_user_2", "Demo User 2"),
        ]:
            conn.execute(
                "INSERT OR IGNORE INTO users (user_id, token, name) VALUES (?, ?, ?)",
                (uid, tok, name),
            )

def get_user_by_token(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    with get_conn() as conn:
        row = conn.execute(
            "SELECT user_id, token, name FROM users WHERE token = ?", (token,)
        ).fetchone()
        return dict(row) if row else None

def create_order_from_confirmation(user_id: str, confirmation_token: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT items_json, subtotal FROM pending_confirmations WHERE token = ? AND user_id = ?",
            (confirmation_token, user_id),
        ).fetchone()
        if not row:
            return None
        order_id = f"ord_{uuid.uuid4().hex[:10]}"
        conn.execute(
            "INSERT INTO orders (order_id, user_id, status, items_json, subtotal) VALUES (?, ?, ?, ?, ?)",
            (order_id, user_id, "confirmed", row["items_json"], row["subtotal"]),
        )
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM pending_confirmations WHERE token = ?", (confirmation_token,))
        return {
            "order_id": order_id,
            "user_id": user_id,
            "status": "confirmed",
            "items": json.loads(row["items_json"]),
            "subtotal": row["subtotal"],
        }

def list_user_orders(user_id: str) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT order_id, status, items_json, subtotal FROM orders WHERE user_id = ?",
            (user_id,),
        ).fetchall()
        return [
            {
                "order_id": r["order_id"],
                "status": r["status"],
                "items": json.loads(r["items_json"]),
                "subtotal": r["subtotal"],
            }
            for r in rows
        ]

def cancel_user_order(user_id: str, order_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            "UPDATE orders SET status = 'cancelled' WHERE order_id = ? AND user_id = ? AND status IN ('confirmed', 'preparing')",
            (order_id, user_id),
        )
        return cur.rowcount > 0
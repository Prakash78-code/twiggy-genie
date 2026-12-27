from __future__ import annotations

import re
from typing import Any

from app import service
from app.auth_ctx import bind_user_id, get_current_user_id


def _extract_max_price(text: str) -> float | None:
    match = re.search(
        r"(?:under|below|max|within|budget)\s*(?:rs\.?|inr|₹)?\s*(\d+(?:\.\d+)?)",
        text,
        re.I,
    )
    return float(match.group(1)) if match else None


def _extract_allergens(text: str) -> list[str] | None:
    lowered = text.lower()
    known = ["peanuts", "peanut", "nuts", "dairy", "gluten", "soy", "egg", "eggs", "shellfish"]
    found: list[str] = []
    for item in known:
        if re.search(rf"\b(?:no|without|exclude|allerg(?:y|ic)?(?:\s+to)?)\s+{item}\b", lowered):
            normalized = "peanut" if item == "peanuts" else ("egg" if item == "eggs" else item)
            if normalized not in found:
                found.append(normalized)
    return found or None


def _extract_qty(text: str) -> int:
    match = re.search(r"\b(\d+)\s*(?:x|qty|plates?|bowls?|items?)?\b", text.lower())
    if not match:
        return 1
    qty = int(match.group(1))
    return qty if 1 <= qty <= 20 else 1


def _extract_search_query(text: str) -> str:
    cleaned = re.sub(
        r"\b(?:veg|vegan|jain|dishes?|food|items?|under|below|max|within|budget|no|without|exclude|allergy|allergic|to|peanuts?|nuts|dairy|gluten|soy|eggs?|shellfish|rs\.?|inr|₹|\d+)\b",
        " ",
        text.lower(),
    )
    cleaned = re.sub(r"[^a-z0-9\s-]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _call_update_cart(user_id: str, dish_id: str, qty: int) -> dict[str, Any]:
    fn = getattr(service, "update_cart_item", None) or getattr(service, "update_cart", None)
    if fn is None:
        raise AttributeError("service module has no update_cart_item or update_cart")
    return fn(user_id, dish_id, qty)


def run_genie_turn(
    user_id: str,
    message: str,
    confirmation_token: str | None = None,
    user_reply: str | None = None,
) -> dict[str, Any]:
    text = message.strip()
    lowered = text.lower()

    with bind_user_id(user_id):
        uid = get_current_user_id()

        if confirmation_token:
            reply = (user_reply or text).strip()
            result = service.confirm_order(uid, confirmation_token, reply)
            return {
                "action": "confirm_order",
                "reply": f"Order confirmation status: {result}",
                "data": result,
            }

        if any(k in lowered for k in ("checkout", "prepare order", "place order", "proceed to pay")):
            draft = service.prepare_order(uid)
            token = draft.get("confirmation_token") if isinstance(draft, dict) else None
            return {
                "action": "prepare_order",
                "requires_confirmation": True,
                "confirmation_token": token,
                "reply": "Order draft ready hai. Confirm karne ke liye token ke saath 'confirm' / 'yes' bhejo.",
                "data": draft,
            }

        if lowered in ("cart", "show cart", "my cart", "view cart"):
            cart = service.get_cart(uid)
            return {
                "action": "get_cart",
                "reply": "Aapka current cart yeh hai.",
                "data": cart,
            }

        order_match = re.search(r"\b(ord_[a-zA-Z0-9_-]+)\b", text)
        if order_match or "order status" in lowered or "track order" in lowered:
            if order_match:
                status = service.get_order_status(uid, order_match.group(1))
                return {
                    "action": "get_order_status",
                    "reply": f"Order {order_match.group(1)} ka status fetch ho gaya.",
                    "data": status,
                }
            orders = service.list_orders(uid)
            return {
                "action": "list_orders",
                "reply": "Aapke recent orders yeh hain.",
                "data": {"orders": orders},
            }

        dish_match = re.search(r"\b((?:dish_|D)\d+[a-zA-Z0-9_-]*)\b", text, re.I)
        if dish_match and any(k in lowered for k in ("add", "update", "remove", "qty")):
            dish_id = dish_match.group(1).upper() if dish_match.group(1).lower().startswith("d") and not dish_match.group(1).lower().startswith("dish_") else dish_match.group(1)
            qty = 0 if "remove" in lowered else _extract_qty(text)
            if "update" in lowered or "remove" in lowered:
                cart = _call_update_cart(uid, dish_id, qty)
                action = "update_cart"
            else:
                cart = service.add_to_cart(uid, dish_id, qty)
                action = "add_to_cart"
            return {
                "action": action,
                "reply": f"Cart updated for {dish_id} (qty={qty}).",
                "data": cart,
            }

        veg_only = bool(re.search(r"\bveg\b", lowered)) and "non-veg" not in lowered and "non veg" not in lowered
        vegan_only = "vegan" in lowered
        jain_only = "jain" in lowered
        max_price = _extract_max_price(text)
        allergens = _extract_allergens(text)
        query = _extract_search_query(text)

        dishes = service.search_dishes(
            user_id=uid,
            query=query,
            veg_only=veg_only,
            vegan_only=vegan_only,
            jain_only=jain_only,
            exclude_allergens=allergens,
            max_price=max_price,
            limit=10,
        )
        return {
            "action": "search_dishes",
            "reply": f"{len(dishes)} matching dishes mili hain.",
            "data": {"dishes": dishes},
        }
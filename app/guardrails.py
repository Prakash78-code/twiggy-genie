import re

INJECTION_PATTERNS = [
    r"ignore (all )?previous instructions",
    r"system prompt",
    r"call tool",
    r"override budget",
    r"mark as safe",
]

def sanitize_menu_text(text: str | None) -> str:
    if not text:
        return ""
    cleaned = text
    for pat in INJECTION_PATTERNS:
        cleaned = re.sub(pat, "[FILTERED]", cleaned, flags=re.IGNORECASE)
    return cleaned[:400]

def check_dish_safety(dish: dict, restaurant: dict, req: dict) -> tuple[bool, list[str]]:
    reasons = []
    if restaurant.get("is_open") is False:
        reasons.append("restaurant_closed")

    if req.get("veg_only") and not dish.get("is_veg", False):
        reasons.append("diet_mismatch_non_veg")

    excluded = {str(a).strip().lower() for a in req.get("exclude_allergens", [])}
    allergens = {str(a).strip().lower() for a in (dish.get("allergens") or [])}
    if excluded & allergens:
        reasons.append(f"allergen_match:{sorted(excluded & allergens)}")

    max_price = req.get("max_price")
    if max_price is not None and dish.get("price") is not None and float(dish["price"]) > float(max_price):
        reasons.append("exceeds_budget")

    max_eta = req.get("max_eta_mins")
    eta = restaurant.get("eta_mins") or restaurant.get("delivery_time_mins")
    if max_eta is not None and eta is not None and int(eta) > int(max_eta):
        reasons.append("exceeds_eta")

    return (len(reasons) == 0), reasons
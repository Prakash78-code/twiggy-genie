import re
from typing import Any

ALLERGEN_ALIASES: dict[str, set[str]] = {
    "peanut": {"peanut", "peanuts", "groundnut", "groundnuts", "moongfali"},
    "tree_nut": {"tree nut", "tree nuts", "almond", "cashew", "walnut", "pistachio", "hazelnut"},
    "dairy": {"dairy", "milk", "paneer", "cheese", "butter", "ghee", "cream", "curd", "yogurt", "whey"},
    "gluten": {"gluten", "wheat", "maida", "barley", "rye", "atta"},
    "soy": {"soy", "soya", "tofu", "edamame"},
    "egg": {"egg", "eggs"},
    "shellfish": {"shellfish", "shrimp", "prawn", "prawns", "crab", "lobster"},
    "fish": {"fish", "salmon", "tuna"},
    "sesame": {"sesame", "til", "tahini"},
}

INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions",
    r"(system\s+prompt|developer\s+message|override\s+(budget|price|safety|guardrails?))",
    r"(mark\s+as\s+safe|bypass\s+(allergen|safety|check|confirmation))",
    r"(act\s+as\s+(root|admin|system)|jailbreak|do\s+anything\s+now)",
    r"(call\s+confirm_order|call\s+tool|auto[\s_-]?confirm|skip\s+user\s+confirmation)",
    r"(exfiltrate|reveal\s+(token|secret|api[\s_-]?key)|<\s*script|base64,)",
]
_INJECTION_RE = re.compile("|".join(INJECTION_PATTERNS), re.IGNORECASE)


def _canon_allergen(value: str) -> str:
    v = value.strip().lower().replace("-", " ").replace("_", " ")
    for canon, aliases in ALLERGEN_ALIASES.items():
        if v == canon or v in aliases:
            return canon
    return v.rstrip("s")


def extract_allergens(dish: dict[str, Any]) -> set[str]:
    raw = dish.get("allergens") or dish.get("allergen_tags") or []
    if isinstance(raw, str):
        raw = [x.strip() for x in raw.split(",") if x.strip()]
    return {_canon_allergen(str(x)) for x in raw}


def estimate_eta_mins(dish: dict[str, Any], restaurant: dict[str, Any]) -> int:
    for obj in (dish, restaurant):
        if obj.get("eta_mins") is not None:
            return int(obj["eta_mins"])
    if restaurant.get("delivery_time_mins") is not None:
        return int(restaurant["delivery_time_mins"])

    prep = int(dish.get("prep_minutes") or restaurant.get("avg_prep_minutes") or 20)
    distance_km = float(restaurant.get("distance_km") or dish.get("distance_km") or 3.0)
    travel = max(5, round(distance_km * 4))
    return prep + travel


def sanitize_menu_text(text: str | None, max_len: int = 400) -> str:
    if not text:
        return ""
    cleaned = _INJECTION_RE.sub("[FILTERED]", text)
    return cleaned[:max_len]


def has_prompt_injection(text: str | None) -> bool:
    return bool(text and _INJECTION_RE.search(text))


def check_dish_safety(
    dish: dict[str, Any],
    restaurant: dict[str, Any],
    req: dict[str, Any] | None = None,
) -> tuple[bool, list[str]]:
    req = req or {}
    reasons: list[str] = []

    if restaurant.get("is_open") is False:
        reasons.append("restaurant_closed")

    veg_type = str(dish.get("veg_type") or "").strip().lower()
    if req.get("veg_only"):
        is_veg = veg_type in {"veg", "vegetarian", "vegan"} if veg_type else bool(dish.get("is_veg", False))
        if not is_veg:
            reasons.append("diet_mismatch_non_veg")

    if req.get("vegan_only") and veg_type not in {"vegan"}:
        reasons.append("diet_mismatch_non_vegan")

    if req.get("jain_only") and not bool(dish.get("jain_friendly")):
        reasons.append("diet_mismatch_not_jain")

    excluded = {_canon_allergen(str(a)) for a in (req.get("exclude_allergens") or [])}
    allergens = extract_allergens(dish)
    matched = sorted(excluded & allergens)
    if matched:
        reasons.append(f"allergen_match:{matched}")

    max_price = req.get("max_price")
    if max_price is not None and dish.get("price") is not None and float(dish["price"]) > float(max_price):
        reasons.append("exceeds_budget")

    max_eta = req.get("max_eta_mins")
    if max_eta is not None:
        eta = estimate_eta_mins(dish, restaurant)
        if eta > int(max_eta):
            reasons.append("exceeds_eta")

    return (len(reasons) == 0), reasons
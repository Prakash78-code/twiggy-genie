from __future__ import annotations

from typing import Any, Callable

from app import service
from app.auth_ctx import get_current_user_id

try:
    from mcp.server.mcpserver import MCPServer as _MCPServerClass  # type: ignore[attr-defined]
except ImportError:
    from mcp.server.fastmcp import FastMCP as _MCPServerClass  # type: ignore[no-redef]


def _require_user_id() -> str:
    uid = get_current_user_id()
    if not uid:
        raise PermissionError("Unauthorized: missing user context")
    return uid


def _update_cart_in_service(uid: str, dish_id: str, qty: int) -> dict[str, Any]:
    update_fn: Callable[[str, str, int], dict[str, Any]] | None = getattr(
        service, "update_cart_item", None
    ) or getattr(service, "update_cart", None)
    if update_fn is None:
        raise AttributeError("service module has no update_cart_item or update_cart function")
    return update_fn(uid, dish_id, qty)


mcp = _MCPServerClass("twiggy-genie")


@mcp.tool()
def search_dishes(
    query: str = "",
    veg_only: bool = False,
    vegan_only: bool = False,
    jain_only: bool = False,
    exclude_allergens: list[str] | None = None,
    max_price: float | None = None,
    max_eta_mins: int | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    uid = _require_user_id()
    return service.search_dishes(
        user_id=uid,
        query=query,
        veg_only=veg_only,
        vegan_only=vegan_only,
        jain_only=jain_only,
        exclude_allergens=exclude_allergens,
        max_price=max_price,
        max_eta_mins=max_eta_mins,
        limit=limit,
    )


@mcp.tool()
def get_menu(restaurant_id: str) -> dict[str, Any]:
    _require_user_id()
    return service.get_menu(restaurant_id)


@mcp.tool()
def add_to_cart(dish_id: str, qty: int = 1) -> dict[str, Any]:
    uid = _require_user_id()
    return service.add_to_cart(uid, dish_id, qty)


@mcp.tool()
def update_cart(dish_id: str, qty: int) -> dict[str, Any]:
    uid = _require_user_id()
    return _update_cart_in_service(uid, dish_id, qty)


@mcp.tool()
def get_cart() -> dict[str, Any]:
    uid = _require_user_id()
    return service.get_cart(uid)


@mcp.tool()
def prepare_order() -> dict[str, Any]:
    uid = _require_user_id()
    return service.prepare_order(uid)


@mcp.tool()
def confirm_order(confirmation_token: str, user_reply: str) -> dict[str, Any]:
    uid = _require_user_id()
    return service.confirm_order(uid, confirmation_token, user_reply)


@mcp.tool()
def get_order_status(order_id: str) -> dict[str, Any]:
    uid = _require_user_id()
    return service.get_order_status(uid, order_id)


def build_mcp_asgi_app() -> Any:
    for method_name in ("streamable_http_app", "http_app", "sse_app"):
        builder = getattr(mcp, method_name, None)
        if callable(builder):
            return builder()
    for attr_name in ("asgi_app", "_app", "app"):
        candidate = getattr(mcp, attr_name, None)
        if candidate is not None:
            return candidate
    raise RuntimeError("Could not build an ASGI app from MCP server instance")
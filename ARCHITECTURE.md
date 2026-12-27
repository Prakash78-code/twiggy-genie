# Architecture
- app/main.py: FastAPI routes, Bearer auth, Genie Web UI
- app/db.py: SQLite persistence & users
- app/guardrails.py: injection filter & safety checks
- app/mcp_server.py: MCP tools (search_dishes, add_to_cart, prepare_order, confirm_order)
- evals/run_evals.py: evaluation runner

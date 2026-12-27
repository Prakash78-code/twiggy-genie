# Twiggy Genie

MCP-powered food concierge built with FastAPI and SQLite, featuring allergen and closed-restaurant guardrails, per-user auth scoping, and two-step order confirmation.

## Live Deployment
- **App UI:** https://twiggy-genieaz.onrender.com/
- **API Docs (Swagger):** https://twiggy-genieaz.onrender.com/docs
- **Health Check:** https://twiggy-genieaz.onrender.com/health

## Key Capabilities
- **Genie Chat Agent (`/chat`):** Search dishes, manage cart items, prepare orders, and inspect order history.
- **Safety & Guardrails:** Blocks unsafe/closed-restaurant actions and enforces explicit two-step confirmation before placing orders.
- **Auth Context:** Per-user token isolation (`tok_user_1`, `tok_user_2`).
- **MCP Concierge Layer:** Structured tool execution backed by SQLite persistence.

## Local Development
- **UI:** http://127.0.0.1:8000/
- **Docs:** http://127.0.0.1:8000/docs
- **Run Evals:** `.\.venv\Scripts\python.exe evals\run_evals.py`

## Repository Guide
- `app/main.py` — FastAPI routes and UI endpoints
- `app/agent.py` — Genie chat orchestration flow
- `app/service.py` — Core business logic and DB queries
- `app/auth_ctx.py` — User auth context helpers
- `ARCHITECTURE.md` — System design notes
- `evals/` — End-to-end evaluation suite
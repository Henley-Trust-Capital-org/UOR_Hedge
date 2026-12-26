---
name: preview-webapp
description: >-
  Run lint, test, and production build checks, then start the local FastAPI backend
  and Vite dev proxy server to preview UOR_Hedge before pushing or deploying.
  Use when the user asks to preview the webapp, run pre-push checks, or start a
  working local full-stack preview.
---

# Preview Webapp

Run pre-push validation checks and start both the FastAPI backend and Vite frontend
locally so the user can preview the full application before pushing or deploying.

## Prerequisites

- Root `.env` exists with `ALPACA_API_KEY` and `ALPACA_SECRET_KEY` (never print or commit `.env`).
- Python virtual environment has `requirements-dev.txt` installed (`alembic`, `uvicorn`, `pytest`, `ruff`, etc.).
- Node.js is installed and `frontend/node_modules` exists (`npm --prefix frontend install`).

## Steps

1. **Run backend lint and tests** (from the repo root):
   - Lint: `ruff check .`
   - Tests (PowerShell):
     ```powershell
     $env:ALPACA_API_KEY="dummy"; $env:ALPACA_SECRET_KEY="dummy"; $env:DATABASE_URL="sqlite:///./test.db"; python -m pytest
     ```
   - Confirm `test_migrations.py` passes alongside the rest of the suite.

2. **Run frontend lint and production build**:
   - `npm --prefix frontend run lint`
   - `npm --prefix frontend run build`
   - Verify 0 lint errors and a clean `dist/` build.

3. **Start the FastAPI backend** in the background (outside the sandbox on Windows so the browser can reach `localhost`):
   ```powershell
   uvicorn main:app --host 127.0.0.1 --port 8000
   ```
   - Inspect startup logs.
   - **Legacy SQLite database fix:** If logs report `no such table: corporate_actions_checkpoints` or `no such table: pending_dividends` against an older local `database.db` (stamped at `0001_baseline` by `database.upgrade_database()`), create missing tables non-destructively without deleting existing rows:
     ```powershell
     python -c "import database, models; database.Base.metadata.create_all(bind=database.engine)"
     ```

4. **Start the Vite dev server** in the background (outside the sandbox on Windows):
   ```powershell
   npm --prefix frontend run dev -- --host 127.0.0.1 --port 5173
   ```
   - Always use `vite dev` (`5173`) rather than `vite preview` (`4173`) for full-stack testing, because `frontend/vite.config.js` only proxies `/api` to `http://127.0.0.1:8000` under `server.proxy`.

5. **Verify both servers and the `/api` proxy**:
   - Confirm both `http://127.0.0.1:8000/` and `http://127.0.0.1:5173/api/` return HTTP `200` with the operational status JSON.

6. **Hand off to the user**:
   - Report the lint, test, and build results.
   - Share **http://127.0.0.1:5173/** (and backend docs at **http://127.0.0.1:8000/docs**) so the user can log in and verify Dashboard, Trade, Leaderboard, and Analytics before pushing to a feature branch/PR.

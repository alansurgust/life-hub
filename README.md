# Life Hub OS

Personal all-in-one Life Operating System built with **FastAPI + Uvicorn**, **SQLite / Turso Cloud (LibSQL)**, **Vanilla JS/CSS + Tailwind PWA**, and an integrated **AI Assistant (`Tiểu Cường`)** across Web Drawer and Telegram Bot.

## Core Modules
- **Finance & Budgets:** Bank statement parsers (`.xlsx`, `.xls`, `.pdf`, `.txt`), SePay real-time webhook & catch-up sync, 3-tier AI categorization, category budgets, debts, subscriptions, receipts, and ledger integrity audit.
- **Unified Calendar & Productivity:** Day/Week/Month/Year/Schedule calendar, Google Workspace bridge, Tasks + Subtasks, Focus/Pomodoro sessions, and 53-week Habits tracker.
- **Health, Routes, Academic & Learning:** Mi Fitness / Health Connect / Strava workout & sleep sync, GPS route & commute hotspot tracker, HUST GPA/CPA & exam countdown, English speaking + SM-2 vocabulary tracker, and Daily Journal.
- **PWA & Sync:** Offline mutation queue (`IndexedDB` + Service Worker SWR cache), WebSocket real-time sync (`/ws/sync`), PIN lock middleware, and encrypted Google Drive / GitHub Gist backups.

## Local Quickstart
```powershell
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```
Configure secrets in `.env` (never committed; excluded by `.gitignore`), e.g. `TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `APP_PIN`, `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `SEPAY_WEBHOOK_API_KEY`.

## Docker / Render Deployment
```bash
docker build -t life-hub-os .
docker run -p 8080:8080 -v lifehub_data:/data --env-file .env life-hub-os
```
The container runs as non-root `appuser` with read-only `/app`, writable `/data`, graceful `SIGTERM` shutdown, and built-in Python `/api/health` `HEALTHCHECK`.

## Quality & Pre-commit Gate
```powershell
pip install -r requirements.txt -r requirements-dev.txt
py scripts/check_assets.py
py -m compileall -q app tests
$env:SKIP_INITIAL_SEED="1"; $env:TURSO_DATABASE_URL=""; $env:TURSO_AUTH_TOKEN=""; py -m unittest discover -s tests -p "test_*.py" -v
$env:SKIP_INITIAL_SEED="1"; $env:TURSO_DATABASE_URL=""; $env:TURSO_AUTH_TOKEN=""; py -m tests.evals.golden_assistant_eval
```

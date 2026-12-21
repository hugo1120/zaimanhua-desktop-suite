# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

再漫画桌面套件 (Zaimanhua Desktop Suite) — a desktop distribution of the Zaimanhua manga downloader. It is a self-contained release snapshot: a FastAPI backend + React/Vite frontend wrapped in a PyWebView desktop shell, packaged as a Windows EXE with PyInstaller. Changes made here do NOT flow back to the upstream main repo; treat this as a frozen release environment (see README-DESKTOP.md). There are no WebUI start/stop helper scripts — use the manual commands below.

## Commands

```powershell
# Backend (dev)
python -m pip install -r "requirements-desktop.txt"
python -m uvicorn "zaimanhua.backend.api.app:create_app" --factory --host 127.0.0.1 --port 8001

# Frontend (dev) — proxies /api and /ws to backend on 8001
cd ui_web/frontend
npm install
npm run dev -- --host 127.0.0.1 --port 5173

# Desktop shell (auto-picks a free port, serves ui_web/frontend/dist)
python main_desktop.py

# Verification
python -m pytest -q                                              # backend tests
npm --prefix "ui_web/frontend" run test -- run                   # frontend vitest
npm --prefix "ui_web/frontend" run build                         # tsc + vite build

# Packaging (Windows) — deletes and recreates build/ and dist/
./build_exe.bat
# Output: dist/hugo-zaimanhua/
```

Port overrides: set `VITE_BACKEND_PORT` (Vite dev proxy target) or `VITE_BACKEND_ORIGIN` (direct HTTP/WS origin for `file:`/non-proxy setups) before `npm run dev`. Known quirk: if frontend vitest fails with `spawn EPERM` in a restricted terminal, rerun it in a normal local terminal.

## Architecture

Three layers, all launched through `main_desktop.py`:

1. **Desktop shell (PyWebView)** — `main_desktop.py` sets `ZAIMANHUA_ROOT`, `ZAIMANHUA_DOWNLOAD_DIR`, `ZAIMANHUA_CONFIG_PATH` env vars (overridable via `os.environ.setdefault`), boots a Uvicorn server on a random free port, mounts `ui_web/frontend/dist`, and opens a pywebview window pointing at it. Path resolution is frozen-aware: in PyInstaller runs `APP_ROOT` = exe dir, `BUNDLE_DIR` = `sys._MEIPASS`; in dev both = repo root. Post-show it stabilizes the window, injects the app icon, and runs a titlebar theme watcher thread (`zaimanhua/core/windows_titlebar.py`).

2. **Backend (FastAPI)** — entry is `zaimanhua.backend.api.app:create_app` (a factory, NOT a module-level `app`; tests pass a `config_path` and an injectable `api_client`). DI is centralized in `BackendContainer` (`zaimanhua/backend/api/dependencies.py`), constructed once in the app factory and stashed on `app.state.container`; routes get it via `Depends(get_container)` / `Depends(get_ws_container)`, auth guard via `get_current_user`. REST routes are prefixed `/api`; the only WebSocket is `WS /ws/events`, which fan-out events from `EventBus` (`zaimanhua/backend/events/bus.py`, thread-safe queue pub/sub) to the frontend. Full endpoint list is in AGENTS.md — keep it in sync when routes change.

3. **Frontend (React 19 + Mantine 8 + Vite)** — under `ui_web/frontend/src`. React Router guards routes via session state: `/login` (`LoginGate`) vs. protected pages under `RequireSession`/`WebShell`; logged-in users always land on `/search` (the `/recent-updates` route redirects there). Server state uses TanStack Query, client state uses Zustand (`stores/session-store.ts`, `stores/downloads-store.ts`). `lib/api/http.ts` (`apiFetch`) centralizes auth-error handling — a 401 clears the session store. `lib/ws/events.ts` is a self-reconnecting WebSocket wrapper. Backend origin resolution (`lib/backend-origin.ts`): in dev, relative URLs hit the Vite proxy; in the packaged shell, the `__ZAIMANHUA_BACKEND_ORIGIN__` compile-time define makes HTTP and WS point at the served backend.

## Key Conventions & Facts

- **Structured desktop logging**: use `desktop_log(component, event, **details)` (`zaimanhua/core/desktop_debug.py`) for anything desktop/runtime-related instead of ad-hoc prints; it appends one line to `desktop_debug.log`. The frontend mirrors it with `emitDesktopLog` (`lib/desktop-debug.ts`) and can call the shell's pywebview `js_api` (see `zaimanhua/core/desktop_api.py` — `set_theme`, `log_debug`), plus report boot errors to `POST /api/debug/frontend-error`.
- **Frozen-path handling**: `zaimanhua/core/crawler_runtime.py` and `zaimanhua/services/downloads.py` both resolve script dirs against `sys.frozen` / `sys.executable`; `manga_list.txt` lives alongside the exe in production but in the repo root in dev.
- **State files follow the config directory** (`config.json`): `library_cache.json` (versioned JSON, current `LIBRARY_CACHE_VERSION = 2`, cache-first with disk-validation — see `library_service.py`) and `manga_list.txt` (pipe-delimited `id|title|author` index rows maintained by the crawler).
- **Backend tests**: pytest (see `pytest.ini` — excludes `.test_tmp`, `build`, `dist`, `node_modules`, `venv`). Backend service tests typically fake the remote `ZaimanhuaAPI` (see `tests/test_library_service.py` FakeApi pattern) and write scratch data under `.test_tmp/`.
- **Theme**: Mantine color scheme manager persists to `zaimanhua-color-scheme` localStorage; `theme-bootstrap.js` (in `public/`) runs pre-mount to avoid a flash of the wrong theme; the shell syncs the native Windows titlebar dark/light via `windows_titlebar.py`.

## Key Interfaces

- `GET /api/auth/session` · `POST /api/auth/login` · `POST /api/auth/logout`
- `GET /api/search?q=...` · `GET /api/recent-updates?page=1&refresh=false` · `GET /api/manga/{manga_id}`
- `GET /api/library` · `POST /api/library/refresh|repair|smart-update|open-folder`
- `GET /api/downloads/queue` · `POST /api/downloads` · `POST /api/downloads/{task_id}/cancel` · `POST /api/downloads/stop-all`
- `GET /api/crawler/status` · `POST /api/crawler/start|stop`
- `GET /api/covers?path=...` · `WS /ws/events`

## Docs

- `README.md` — quick start, verification, packaging (first stop for newcomers).
- `README-DESKTOP.md` — desktop-only workflow and isolation rules.
- `ui_web/frontend/README.md` — frontend dev, backend port overrides, manual browser smoke checklist, and required verification record-keeping at task end.
- `AGENTS.md` — project facts and endpoint list for agents (this repo's agent-facing docs).
- `docs/superpowers/` — historical feature plans/designs; checkbox state in each doc is authoritative.
- `API参考/zaimanhua/` — upstream Kotlin API reference (how the real Zaimanhua API works).

import logging
import os
import sqlite3
import sys
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app.actions import refresh, themes, watchlist
from app.data import themes as themes_data
from app.db import close_read_pool, connect, init_db, optimize_db
from app.screens import (
    breadth,
    calendar,
    dossier,
    factor_lab,
    holdings,
    market,
    memo,
    momentum,
    news,
    options,
    pillars,
    quant_math_api,
    quick_fact,
    radar,
    risk_signals,
    rotation_pullbacks,
    sectors,
    status,
    strategies,
    valuation,
    volatility,
)
from app.screens import watchlist as watchlist_screen

logger = logging.getLogger(__name__)
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def _should_skip_startup_warm() -> bool:
    disable_raw = os.environ.get("TB_DISABLE_STARTUP_WARM", "").strip().lower()
    return (
        disable_raw in {"1", "true", "yes", "on"}
        or "PYTEST_CURRENT_TEST" in os.environ
        or "pytest" in sys.modules
    )


def _run_startup_snapshot_warm() -> int:
    """Preload persisted SQLite `screen_snapshots` into in-process `memo` RAM cache."""
    warm_conn: sqlite3.Connection | None = None
    try:
        warm_conn = connect(readonly=True)
        return memo.preload_persisted_snapshots(warm_conn)
    except Exception:
        logger.debug("startup snapshot warm skipped due to error", exc_info=True)
        return 0
    finally:
        if warm_conn is not None:
            warm_conn.close()
        else:
            pass


def _start_startup_warm_thread() -> threading.Thread | None:
    if _should_skip_startup_warm():
        return None
    else:
        thread = threading.Thread(
            target=_run_startup_snapshot_warm,
            name="tb-startup-snapshot-warm",
            daemon=True,
        )
        thread.start()
        return thread


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    conn = connect()
    try:
        now_utc = datetime.now(UTC)
        watchlist.ensure_fixed(conn, now_utc)
        themes_data.ensure_default_themes_seeded(conn, now_utc.isoformat(timespec="seconds"))
        conn.commit()
    finally:
        conn.close()
    _start_startup_warm_thread()
    try:
        yield
    finally:
        close_read_pool()
        optimize_db()


IMMUTABLE_ASSETS_CACHE_CONTROL = "public, max-age=31536000, immutable"


class ImmutableStaticFiles(StaticFiles):
    """Serve Vite content-hashed `/assets/*` files with long-term immutable browser caching."""

    async def get_response(self, path: str, scope) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = IMMUTABLE_ASSETS_CACHE_CONTROL
        else:
            pass
        return response


def mount_frontend(app: FastAPI, dist: Path) -> None:
    """Serve the built frontend; unknown non-API/AI paths return index.html for client routing."""
    root = dist.resolve()
    app.mount("/assets", ImmutableStaticFiles(directory=root / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def frontend(path: str) -> FileResponse:
        if path.startswith(("api/", "ai/")) or path in ("api", "ai"):
            raise HTTPException(404)
        else:
            pass
        file = (root / path).resolve()
        if file.is_file() and file.is_relative_to(root):
            return FileResponse(file)
        else:
            pass
        # Hashed assets may be cached; index.html must be revalidated so a rebuild shows up.
        return FileResponse(root / "index.html", headers={"Cache-Control": "no-cache"})


app = FastAPI(title="tradingboard", version="1.0.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
modules = (
    status,
    market,
    breadth,
    volatility,
    sectors,
    calendar,
    rotation_pullbacks,
    holdings,
    momentum,
    valuation,
    quick_fact,
    dossier,
    factor_lab,
    strategies,
    radar,
    news,
    options,
    pillars,
    quant_math_api,
    risk_signals,
    watchlist_screen,
    watchlist,
    themes,
    refresh,
)
for module in modules:
    app.include_router(module.router)
if (FRONTEND_DIST / "index.html").is_file():
    mount_frontend(app, FRONTEND_DIST)
else:
    pass

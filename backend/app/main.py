"""CareBridge AI backend: FastAPI application.

Run from backend/:  .venv\\Scripts\\python.exe -m uvicorn app.main:app --port 8000
Serves the REST API under /api and, when it has been built, the frontend from frontend/dist.
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response

from app.api import care, errors, intelligence, patients, system
from app.config import settings
from app.db import database
from app.services import agent_runs, ai_adapter, ml_adapter, seeding, util

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("carebridge")

_NO_FRONTEND = (
    "<!doctype html><html><head><meta charset='utf-8'><title>CareBridge AI</title></head>"
    "<body style='font-family:system-ui;max-width:42rem;margin:4rem auto;line-height:1.5'>"
    "<h1>CareBridge AI backend is running</h1>"
    "<p>The frontend has not been built yet. Run <code>npm install</code> and <code>npm run build</code> in "
    "<code>frontend/</code>, or start the dev server with <code>npm run dev</code> (port 5173).</p>"
    "<p>API: <a href='/api/health'>/api/health</a>, <a href='/api/system/status'>/api/system/status</a>, "
    "<a href='/api/docs'>/api/docs</a></p></body></html>"
)


def startup() -> None:
    """Start-up sequence (ARCHITECTURE section 2). Never raises: a missing model or AI layer
    degrades the app instead of preventing it from starting."""
    conn = database.connect()
    try:
        database.init_schema(conn)
        model_ready = ml_adapter.load()
        if not model_ready:
            logger.warning("Risk model not available: scoring endpoints return 503 until scripts/train_model.py is run")
        try:
            ai_adapter.warm_up()
            status = ai_adapter.llm_status()
            logger.info("AI layer ready, LLM mode: %s (%s)", status.get("mode"), status.get("reason"))
        except Exception as exc:  # noqa: BLE001
            logger.error("AI layer failed to warm up: %s", exc)
        stale = agent_runs.fail_stale_runs(conn)
        conn.commit()
        if stale:
            logger.info("Marked %d interrupted agent run(s) as failed", stale)
        seeding_day = util.loads(database.get_meta(conn, "seed_params"), {}).get("seeding_day")
        if seeding_day and util.days_between(seeding_day, util.today()) > 5:
            logger.warning("The demo data was seeded on %s: dates are relative to that day. "
                           "Run scripts/seed.py --reset for fresh dates.", seeding_day)
        if not database.is_seeded(conn):
            if model_ready and settings.holdout_csv.exists() and ai_adapter.is_available():
                logger.info("Database is empty: seeding (this takes about a minute, once)...")
                try:
                    seeding.seed(conn, log=logger.info)
                except Exception:  # noqa: BLE001
                    logger.exception("Automatic seeding failed; run scripts/seed.py --reset")
            else:
                logger.warning("Database is empty and cannot be seeded yet (model, holdout file or AI layer missing)")
    finally:
        conn.close()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    startup()
    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.app_name, version=settings.app_version, lifespan=lifespan,
        docs_url="/api/docs", openapi_url="/api/openapi.json", redoc_url=None,
        description="Clinical decision support on de-identified public data. Clinician review required.",
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=list(settings.cors_origins), allow_credentials=False,
        allow_methods=["*"], allow_headers=["*"], expose_headers=["Content-Disposition"],
    )
    errors.install(app)
    for router in (system.router, patients.router, care.router, intelligence.router):
        app.include_router(router, prefix="/api")

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
    def unknown_api(rest: str) -> Response:
        return errors.envelope(404, "not_found", f"No such endpoint: /api/{rest}")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa(full_path: str) -> Response:
        """Serve the built frontend; any path that is not a file falls back to index.html."""
        dist = settings.frontend_dist
        index = dist / "index.html"
        if not index.is_file():
            return HTMLResponse(_NO_FRONTEND)
        if full_path:
            candidate = (dist / full_path).resolve()
            if candidate.is_file() and _inside(candidate, dist.resolve()):
                return FileResponse(candidate)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app


def _inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


app = create_app()

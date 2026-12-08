from __future__ import annotations

import mimetypes
import os
from contextlib import asynccontextmanager
from pathlib import Path

# Fix Windows registry mapping .js -> text/plain, which blocks browser ES module execution
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.fs import router as fs_router
from app.api.history import router as history_router
from app.api.jobs import router as jobs_router
from app.api.settings import router as settings_router
from app.api.workspace import router as workspace_router
from app.config import ConfigManager
from app.core.migrator.job_manager import JobManager
from app.db.database import Database


def _resolve_static_dir() -> Path | None:
    env_static = os.environ.get("MEDIAARKER_STATIC_DIR")
    candidates = []
    if env_static:
        candidates.append(Path(env_static))
    repo_root = Path(__file__).resolve().parents[2]
    candidates.extend(
        [
            Path("/app/static"),
            repo_root / "frontend" / "dist",
        ]
    )
    for cand in candidates:
        if cand.is_dir() and (cand / "index.html").is_file():
            return cand
    return None


def create_app(
    config_dir: Path | None = None,
    static_dir: Path | None = None,
) -> FastAPI:
    config_manager = ConfigManager(config_dir=config_dir)
    db = Database(config_manager.config_dir / "mediaarker.db")
    job_manager = JobManager(config_manager=config_manager, db=db)

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        config_manager.load()
        await db.init()
        await job_manager.start()
        application.state.config_manager = config_manager
        application.state.db = db
        application.state.job_manager = job_manager
        try:
            yield
        finally:
            await job_manager.stop()

    app = FastAPI(
        title="MediaArker",
        version="0.1.0",
        description="Lightweight cross-platform media renamer and archiver",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.state.config_manager = config_manager
    app.state.db = db
    app.state.job_manager = job_manager

    @app.get("/api/v1/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.1.0"}

    app.include_router(settings_router)
    app.include_router(fs_router)
    app.include_router(workspace_router)
    app.include_router(jobs_router)
    app.include_router(history_router)

    # Mount prebuilt Vue 3 SPA static files when available (single-port 8787 delivery)
    resolved_static = static_dir if (static_dir and (static_dir / "index.html").is_file()) else _resolve_static_dir()
    if resolved_static is not None:
        assets_dir = resolved_static / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        index_html = resolved_static / "index.html"

        @app.get("/{full_path:path}", include_in_schema=False)
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (resolved_static / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and candidate.is_relative_to(resolved_static.resolve())
            ):
                return FileResponse(str(candidate))
            return FileResponse(
                str(index_html),
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )

    return app


app = create_app()

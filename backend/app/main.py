from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.fs import router as fs_router
from app.api.history import router as history_router
from app.api.jobs import router as jobs_router
from app.api.settings import router as settings_router
from app.api.workspace import router as workspace_router
from app.config import ConfigManager
from app.db.database import Database


def create_app(config_dir: Path | None = None) -> FastAPI:
    config_manager = ConfigManager(config_dir=config_dir)
    db = Database(config_manager.config_dir / "mediaarker.db")

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        config_manager.load()
        await db.init()
        application.state.config_manager = config_manager
        application.state.db = db
        yield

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

    # Also attach immediately so sync/unit usage before lifespan works
    app.state.config_manager = config_manager
    app.state.db = db

    @app.get("/api/v1/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.1.0"}

    app.include_router(settings_router)
    app.include_router(fs_router)
    app.include_router(workspace_router)
    app.include_router(jobs_router)
    app.include_router(history_router)

    return app


app = create_app()

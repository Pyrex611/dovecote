from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse

from app.api.routes import router
from app.core.config import Settings, get_settings
from app.db.repository import ClubRepository, create_repository
from app.services.club_service import ClubService

STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


def create_app(
    settings: Settings | None = None,
    repository: ClubRepository | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    repo = repository or create_repository(cfg.database_url)
    service = ClubService(repo=repo, settings=cfg)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        repo.initialize()
        try:
            yield
        finally:
            repo.close()

    application = FastAPI(
        title="Carrier Pigeon Club API",
        version="1.0.0",
        description="Race scoring, clock epoch reconstruction, and loft integrity analytics.",
        lifespan=lifespan,
    )
    application.state.settings = cfg
    application.state.repo = repo
    application.state.service = service
    application.include_router(router)

    @application.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC_INDEX)

    return application


app = create_app()
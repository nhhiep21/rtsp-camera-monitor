import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api import cameras, events, health, live, system
from app.config import Settings, get_settings
from app.metrics import ResourceMonitor
from app.streaming.ffmpeg import build_command
from app.streaming.supervisor import StreamSupervisor
from app.streaming.worker import CommandBuilder
from app.streaming.writer import StatusWriter

STATIC_DIR = Path(__file__).parent / "static"


class SkipHealthChecks(logging.Filter):
    """The Docker healthcheck calls /api/health every 10 s; keep it out of the access log."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "/api/health" not in record.getMessage()


def create_app(
    settings: Settings | None = None, *, command_builder: CommandBuilder = build_command
) -> FastAPI:
    """`command_builder` lets tests replace RTSP cameras with ffmpeg test patterns."""
    settings = settings or get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    logging.getLogger("uvicorn.access").addFilter(SkipHealthChecks())

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_async_engine(settings.database_url, pool_pre_ping=True)
        app.state.sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
        app.state.monitor = ResourceMonitor()
        app.state.supervisor = None
        writer = None
        if settings.streaming_enabled:
            writer = StatusWriter(engine)
            writer.start()
            app.state.supervisor = StreamSupervisor(
                settings, app.state.sessionmaker, writer, app.state.monitor, command_builder
            )
            await app.state.supervisor.start()
        sampler = asyncio.create_task(
            app.state.monitor.run(settings.metrics_interval_s), name="resource-monitor"
        )
        try:
            yield
        finally:
            sampler.cancel()
            if app.state.supervisor is not None:
                await app.state.supervisor.stop()  # kills every ffmpeg, records STOPPED
            if writer is not None:
                await writer.close()  # flushes the queued status changes first
            await asyncio.gather(sampler, return_exceptions=True)
            await engine.dispose()

    app = FastAPI(title="RTSP Camera Monitor", version="0.3.0", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(health.router)
    app.include_router(cameras.router)
    app.include_router(events.router)
    app.include_router(system.router)
    app.include_router(live.router)
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/", include_in_schema=False)
    async def index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()

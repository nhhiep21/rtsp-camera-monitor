"""StreamSupervisor against PostgreSQL, with ffmpeg test patterns instead of RTSP cameras."""

import os
import signal
from collections.abc import AsyncIterator

import psutil
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.metrics import ResourceMonitor
from app.models import Camera, CameraEvent, CameraStatus, StreamState
from app.streaming.supervisor import StreamSupervisor
from app.streaming.writer import StatusWriter
from tests.helpers import FAST, FFMPEG, lavfi_source, wait_until

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")]


@pytest.fixture
async def engine(test_settings) -> AsyncIterator[AsyncEngine]:
    engine = create_async_engine(test_settings.database_url)
    async with engine.begin() as conn:
        await conn.execute(
            text("TRUNCATE cameras, camera_status, camera_events RESTART IDENTITY CASCADE")
        )
    yield engine
    await engine.dispose()


async def update_camera(sessionmaker: async_sessionmaker, camera_id: int, **fields) -> None:
    async with sessionmaker() as session:
        camera = await session.get(Camera, camera_id)
        for name, value in fields.items():
            setattr(camera, name, value)
        await session.commit()


def camera(name: str, enabled: bool = True) -> Camera:
    return Camera(name=name, rtsp_url=f"rtsp://camera.test/{name}", width=320, height=180,
                  fps=10, enabled=enabled)


def ffmpeg_children() -> list[psutil.Process]:
    return [p for p in psutil.Process().children(recursive=True) if p.name() == "ffmpeg"]


async def start_supervisor(engine, test_settings) -> tuple[StreamSupervisor, StatusWriter]:
    writer = StatusWriter(engine)
    writer.start()
    settings = test_settings.model_copy(update={**FAST, "reconcile_interval_s": 60})
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    supervisor = StreamSupervisor(
        settings, sessionmaker, writer, ResourceMonitor(), command_builder=lavfi_source()
    )
    await supervisor.start()
    return supervisor, writer


async def test_workers_follow_the_cameras_table(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add_all([camera("a"), camera("b", enabled=False)])
        await session.commit()

    supervisor, writer = await start_supervisor(engine, test_settings)
    try:
        await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
        assert 2 not in supervisor.workers  # disabled: no ffmpeg at all
        first = supervisor.workers[1]

        await update_camera(sessionmaker, 1, fps=5)  # a stream setting: new ffmpeg process
        supervisor.request_reconcile()
        await wait_until(lambda: supervisor.workers.get(1) not in (None, first))
        assert supervisor.workers[1].config.fps == 5
        await wait_until(lambda: supervisor.status(1).state is StreamState.CONNECTED)

        await update_camera(sessionmaker, 1, enabled=False)
        supervisor.request_reconcile()
        await wait_until(lambda: 1 not in supervisor.workers)
    finally:
        await supervisor.stop()
        await writer.close()

    async with sessionmaker() as session:
        saved = await session.get(CameraStatus, 1)
        events = await session.scalars(
            select(CameraEvent.type).where(CameraEvent.camera_id == 1).order_by(CameraEvent.id)
        )
        assert list(events) == ["STREAM_UP", "STREAM_STOPPED", "STREAM_UP", "STREAM_STOPPED"]
        assert saved.state == StreamState.STOPPED
        assert await session.get(CameraStatus, 2) is None
    assert ffmpeg_children() == []


async def test_shutdown_during_a_pass_leaves_no_ffmpeg_behind(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add(camera("a"))
        await session.commit()
    supervisor, writer = await start_supervisor(engine, test_settings)
    await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
    worker = supervisor.workers[1]

    os.kill(worker.pid, signal.SIGSTOP)  # stopping it now takes kill_timeout_s (SIGTERM ignored)
    await update_camera(sessionmaker, 1, enabled=False)
    supervisor.request_reconcile()
    await wait_until(lambda: worker._task is None)  # the pass is now waiting for ffmpeg to die
    await supervisor.stop()  # cancels that pass midway
    await writer.close()

    assert worker.state is StreamState.STOPPED
    assert ffmpeg_children() == []

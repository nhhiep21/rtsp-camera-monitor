"""StreamSupervisor against PostgreSQL, with ffmpeg test patterns instead of RTSP cameras."""

import asyncio
import os
import signal
import time
from collections.abc import AsyncIterator
from itertools import pairwise

import psutil
import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from app.metrics import ResourceMonitor
from app.models import Camera, CameraEvent, CameraStatus, StreamState
from app.streaming.supervisor import StreamSupervisor
from app.streaming.viewer import Pace, send_frames
from app.streaming.writer import StatusWriter
from tests.helpers import FAST, FFMPEG, lavfi_source, silent_source, stubborn_source, wait_until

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


async def start_supervisor(
    engine, test_settings, command_builder=None, **overrides
) -> tuple[StreamSupervisor, StatusWriter]:
    writer = StatusWriter(engine)
    writer.start()
    settings = test_settings.model_copy(
        update={**FAST, "reconcile_interval_s": 60, **overrides}
    )
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    supervisor = StreamSupervisor(
        settings, sessionmaker, writer, ResourceMonitor(), command_builder or lavfi_source()
    )
    await supervisor.start()
    return supervisor, writer


def broken_at_7_fps(config, settings):
    """Works with any settings but fps=7, which never produces an image."""
    return silent_source(config, settings) if config.fps == 7 else lavfi_source()(config, settings)


async def camera_events(engine, camera_id: int) -> list[tuple[str, dict]]:
    sessionmaker = async_sessionmaker(engine)
    async with sessionmaker() as session:
        rows = await session.execute(
            select(CameraEvent.type, CameraEvent.data)
            .where(CameraEvent.camera_id == camera_id)
            .order_by(CameraEvent.id)
        )
        return [(row.type, row.data) for row in rows]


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
        # the new worker took over silently: one CONFIG_APPLIED instead of a stop and a start
        assert list(events) == ["STREAM_UP", "CONFIG_APPLIED", "STREAM_STOPPED"]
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


async def test_new_settings_take_over_without_interruption(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add(camera("a"))
        await session.commit()
    supervisor, writer = await start_supervisor(engine, test_settings)
    arrivals: list[float] = []

    async def record(message: bytes) -> None:
        arrivals.append(time.monotonic())

    viewer = asyncio.create_task(send_frames(record, lambda: supervisor.workers.get(1), Pace(30)))
    try:
        await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
        await asyncio.sleep(1.0)
        old, connected_since = supervisor.workers[1], supervisor.status(1).connected_since
        changed_at = time.monotonic()
        await update_camera(sessionmaker, 1, fps=5, width=640, height=360)
        supervisor.request_reconcile()
        await wait_until(lambda: supervisor.workers.get(1) is not old and old.stopped)
        await asyncio.sleep(1.0)
    finally:
        viewer.cancel()
        await asyncio.gather(viewer, return_exceptions=True)
        status = supervisor.status(1)
        children = ffmpeg_children()
        await supervisor.stop()
        await writer.close()

    gaps = [later - earlier for earlier, later in pairwise(arrivals) if later > changed_at]
    assert max(gaps) < 0.5  # 10 -> 5 images per second: never dark longer than that
    assert status.connected_since == connected_since  # same uptime: no interruption
    assert len(children) == 1  # the old ffmpeg is gone
    events = await camera_events(engine, 1)
    assert [type_ for type_, _ in events][:2] == ["STREAM_UP", "CONFIG_APPLIED"]
    applied = events[1][1]
    assert applied["seamless"] is True
    assert applied["changed"]["fps"] == {"old": 10, "new": 5}


def stubborn_at_10_fps(config, settings):
    """At fps=10 a process that ignores SIGTERM; a test pattern otherwise."""
    if config.fps == 10:
        return stubborn_source(config, settings)
    return lavfi_source()(config, settings)


async def test_viewers_do_not_wait_for_the_old_process_to_exit(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add(camera("a"))  # fps=10: stopping its process takes kill_timeout_s
        await session.commit()
    supervisor, writer = await start_supervisor(
        engine, test_settings, stubborn_at_10_fps, kill_timeout_s=1.0
    )
    arrivals: list[float] = []

    async def record(message: bytes) -> None:
        arrivals.append(time.monotonic())

    viewer = asyncio.create_task(send_frames(record, lambda: supervisor.workers.get(1), Pace(30)))
    try:
        await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
        await asyncio.sleep(0.5)
        old = supervisor.workers[1]
        changed_at = time.monotonic()
        await update_camera(sessionmaker, 1, fps=5)
        supervisor.request_reconcile()
        await wait_until(lambda: old.stopped)  # after SIGTERM, 1 s, SIGKILL
        await asyncio.sleep(0.5)
    finally:
        viewer.cancel()
        await asyncio.gather(viewer, return_exceptions=True)
        await supervisor.stop()
        await writer.close()
    gaps = [later - earlier for earlier, later in pairwise(arrivals) if later > changed_at]
    assert max(gaps) < 0.5  # the viewer moved on at the takeover, not 1 s later


async def test_settings_that_do_not_work_are_applied_with_a_warning(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add(camera("a"))
        await session.commit()
    supervisor, writer = await start_supervisor(engine, test_settings, broken_at_7_fps)
    try:
        await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
        await update_camera(sessionmaker, 1, fps=7)
        supervisor.request_reconcile()
        # the old stream keeps running until the first-frame timeout, then the new one shows
        await wait_until(lambda: supervisor.workers[1].config.fps == 7, timeout_s=10)
        await wait_until(lambda: supervisor.status(1).state != "connected")
    finally:
        await supervisor.stop()
        await writer.close()
    applied = [data for type_, data in await camera_events(engine, 1) if type_ == "CONFIG_APPLIED"]
    assert applied[0]["seamless"] is False
    assert ffmpeg_children() == []


async def test_new_settings_that_bring_the_stream_back_close_its_incident(engine, test_settings):
    """The new worker connects while it is pending, where its state changes are not
    reported, so the takeover itself must tell the alerts that the camera is back."""
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        broken = camera("a")
        broken.fps = 7  # never produces an image
        session.add(broken)
        await session.commit()
    supervisor, writer = await start_supervisor(
        engine, test_settings, broken_at_7_fps, alert_after_s=0.3
    )
    try:
        # failed_attempts stays set, unlike DISCONNECTED: its backoff may last only a few ms
        await wait_until(lambda: (s := supervisor.status(1)) is not None
                         and (s.failed_attempts or 0) >= 1)
        await asyncio.sleep(0.6)  # down for longer than alert_after_s: an incident is open
        await update_camera(sessionmaker, 1, fps=10)  # fixed with a PATCH
        supervisor.request_reconcile()
        await wait_until(lambda: supervisor.workers[1].config.fps == 10
                         and supervisor.status(1).state == "connected")
    finally:
        await supervisor.stop()
        await writer.close()
    types = [type_ for type_, _ in await camera_events(engine, 1)]
    assert "INCIDENT_OPENED" in types
    # closed by the takeover, not only later by the shutdown (STREAM_STOPPED)
    assert types.index("INCIDENT_RESOLVED") < types.index("STREAM_STOPPED")


async def test_shutdown_during_a_takeover_leaves_no_ffmpeg_behind(engine, test_settings):
    sessionmaker = async_sessionmaker(engine, expire_on_commit=False)
    async with sessionmaker() as session:
        session.add(camera("a"))
        await session.commit()
    supervisor, writer = await start_supervisor(engine, test_settings, broken_at_7_fps)
    await wait_until(lambda: (s := supervisor.status(1)) is not None and s.state == "connected")
    await update_camera(sessionmaker, 1, fps=7)  # never takes over: still pending at shutdown
    supervisor.request_reconcile()
    await wait_until(lambda: len(ffmpeg_children()) == 1 and 1 in supervisor._pending)
    await supervisor.stop()
    await writer.close()
    assert ffmpeg_children() == []

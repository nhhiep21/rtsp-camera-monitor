"""CameraWorker with real processes: ffmpeg test patterns instead of RTSP cameras."""

import asyncio
import os
import signal
import time

import pytest

from app.models import StreamState
from app.streaming.ffmpeg import StreamConfig
from app.streaming.worker import CameraWorker, CommandBuilder
from tests.helpers import FAST, FFMPEG, fast_settings, lavfi_source, silent_source, wait_until

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")]

CONFIG = StreamConfig("rtsp://camera.test/stream", width=320, height=180, fps=10)


class Recorder:
    """The on_change callback; keeps the event types."""

    def __init__(self) -> None:
        self.events: list[str] = []

    def __call__(self, worker: CameraWorker, event) -> None:
        if event is not None:
            self.events.append(event.type)


def make_worker(command_builder: CommandBuilder, **settings) -> tuple[CameraWorker, Recorder]:
    recorder = Recorder()
    worker = CameraWorker(
        1, CONFIG, fast_settings(**settings), recorder, command_builder=command_builder
    )
    return worker, recorder


async def test_publishes_jpeg_images():
    worker, recorder = make_worker(lavfi_source())
    worker.start()
    try:
        first = await asyncio.wait_for(worker.wait_frame(), 5)
        second = await asyncio.wait_for(worker.wait_frame(after_seq=first.seq), 5)
        assert first.jpeg[:2] == b"\xff\xd8" and first.jpeg[-2:] == b"\xff\xd9"
        assert second.seq > first.seq and second.ts >= first.ts
        assert worker.state is StreamState.CONNECTED
        await wait_until(lambda: worker.status().ingest_fps >= 5)
    finally:
        await worker.stop("test over")
    assert worker.state is StreamState.STOPPED and worker.pid is None
    assert recorder.events == ["STREAM_UP", "STREAM_STOPPED"]


async def test_reconnects_when_ffmpeg_exits():
    worker, recorder = make_worker(lavfi_source(duration_s=0.5))
    worker.start()
    try:
        await wait_until(lambda: worker.reconnect_count >= 2)
    finally:
        await worker.stop("test over")
    assert recorder.events[:4] == ["STREAM_UP", "STREAM_DOWN", "STREAM_UP", "STREAM_DOWN"]
    assert worker.last_error == "end of stream (ffmpeg exited normally)"


async def test_watchdog_replaces_a_frozen_ffmpeg():
    worker, _ = make_worker(lavfi_source())
    worker.start()
    try:
        await wait_until(lambda: worker.state is StreamState.CONNECTED)
        frozen = worker.pid
        os.kill(frozen, signal.SIGSTOP)  # alive, pipes open, but no output: a hung decoder
        frozen_at = time.monotonic()
        await wait_until(lambda: worker.state is not StreamState.CONNECTED)
        detected_after = time.monotonic() - frozen_at
        await wait_until(lambda: worker.state is StreamState.CONNECTED)
    finally:
        await worker.stop("test over")
    # The state changes when the deadline passes, not after the SIGTERM -> SIGKILL escalation.
    assert detected_after < FAST["stall_timeout_s"] + 0.3
    assert worker.last_error == "stalled: no image for 0.6 s"
    assert worker.reconnect_count == 1
    with pytest.raises(ProcessLookupError):  # killed and reaped although it ignored SIGTERM
        os.kill(frozen, 0)


async def test_no_image_is_a_failed_attempt_logged_once():
    worker, recorder = make_worker(silent_source, first_frame_timeout_s=0.3)
    worker.start()
    try:
        await wait_until(lambda: worker.failed_attempts >= 3)
    finally:
        await worker.stop("test over")
    assert worker.last_error == "no image within 0.3 s"
    assert recorder.events == ["CONNECT_FAILED", "STREAM_STOPPED"]  # repeats are not logged
    assert worker.reconnect_count == 0


async def test_ffmpeg_error_becomes_the_reason():
    worker, _ = make_worker(lambda config, settings: [FFMPEG, "-hide_banner", "-i", "nope.mp4"])
    worker.start()
    try:
        await wait_until(lambda: worker.failed_attempts >= 1)
    finally:
        await worker.stop("test over")
    assert worker.last_error.startswith("ffmpeg exited (code ")
    assert worker.last_error.endswith("No such file or directory")

"""send_frames: a rate per viewer, the newest image for slow viewers, worker replacement."""

import asyncio
import time
from collections.abc import Awaitable, Callable
from itertools import pairwise

import pytest

from app.streaming.ffmpeg import StreamConfig
from app.streaming.viewer import FRAME_HEADER, Pace, send_frames
from app.streaming.worker import CameraWorker
from tests.helpers import fast_settings

pytestmark = pytest.mark.anyio

JPEG = b"\xff\xd8 image \xff\xd9"


def idle_worker() -> CameraWorker:
    """Never started: the test publishes the images itself."""
    config = StreamConfig("rtsp://camera.test/x", 320, 180, 30)
    return CameraWorker(1, config, fast_settings(), lambda worker, event: None)


async def produce(worker: CameraWorker, fps: float) -> None:
    while True:
        worker._publish(JPEG)
        await asyncio.sleep(1 / fps)


def recorder(sent: list[tuple[float, int]], delay_s: float = 0.0) -> Callable[[bytes], Awaitable]:
    """A send() that records (time, seq) and can be slow, like a congested client."""

    async def send(message: bytes) -> None:
        assert message[FRAME_HEADER.size :] == JPEG
        sent.append((time.monotonic(), FRAME_HEADER.unpack_from(message)[0]))
        await asyncio.sleep(delay_s)

    return send


async def run_for(seconds: float, *coroutines) -> None:
    tasks = [asyncio.create_task(c) for c in coroutines]
    await asyncio.sleep(seconds)
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)


async def test_viewers_of_one_camera_get_their_own_rates():
    worker = idle_worker()
    slow, fast = [], []
    await run_for(
        2.0,
        produce(worker, fps=30),
        send_frames(recorder(slow), lambda: worker, Pace(2)),
        send_frames(recorder(fast), lambda: worker, Pace(10)),
    )
    assert 4 <= len(slow) <= 5
    assert 18 <= len(fast) <= 21
    # both get images that ffmpeg encoded once; the rates only pick different ones
    assert {seq for _, seq in slow} <= set(range(1, worker.frames_total + 1))


async def test_a_viewer_can_change_its_rate_while_watching():
    worker = idle_worker()
    pace, sent = Pace(2), []

    async def speed_up_after_one_second() -> None:
        await asyncio.sleep(1.0)
        pace.set(15)

    start = time.monotonic()
    await run_for(
        2.0,
        produce(worker, fps=30),
        send_frames(recorder(sent), lambda: worker, pace),
        speed_up_after_one_second(),
    )
    first_second = sum(t - start < 1.0 for t, _ in sent)
    assert 2 <= first_second <= 3
    assert 12 <= len(sent) - first_second <= 16


async def test_a_slow_viewer_skips_to_the_newest_image():
    worker, sent = idle_worker(), []
    await run_for(
        1.2,
        produce(worker, fps=30),
        send_frames(recorder(sent, delay_s=0.25), lambda: worker, Pace(30)),
    )
    seqs = [seq for _, seq in sent]
    assert 4 <= len(seqs) <= 6  # bounded by the client, nothing piles up
    assert all(later - earlier >= 5 for earlier, later in pairwise(seqs))


async def test_a_viewer_follows_a_replaced_worker():
    old, new = idle_worker(), idle_worker()  # e.g. the camera restarted with a new fps
    current = {"worker": old}
    sent: list[tuple[float, int]] = []
    viewer = asyncio.create_task(send_frames(recorder(sent), lambda: current["worker"], Pace(30)))
    old._publish(JPEG)
    await asyncio.sleep(0.1)
    current["worker"] = new
    for _ in range(3):
        new._publish(JPEG)  # seq 1, 2, 3 again: a new worker counts from 1
    await asyncio.sleep(1.3)  # noticed within WORKER_CHECK_S
    viewer.cancel()
    await asyncio.gather(viewer, return_exceptions=True)
    assert [seq for _, seq in sent] == [1, 3]


async def test_a_viewer_moves_at_once_when_its_worker_stops():
    old, new = idle_worker(), idle_worker()
    current = {"worker": old}
    sent: list[tuple[float, int]] = []
    viewer = asyncio.create_task(send_frames(recorder(sent), lambda: current["worker"], Pace(30)))
    old._publish(JPEG)
    new._publish(JPEG)
    await asyncio.sleep(0.1)
    current["worker"] = new  # the camera already has its next worker when the old one stops
    switched_at = time.monotonic()
    await old.stop("replaced by new settings")
    await asyncio.sleep(0.3)
    viewer.cancel()
    await asyncio.gather(viewer, return_exceptions=True)
    assert len(sent) == 2
    assert sent[1][0] - switched_at < 0.1  # not after WORKER_CHECK_S (1 s)


def test_pace_is_clamped():
    assert Pace(0).fps == 0.2
    assert Pace(500).fps == 30.0

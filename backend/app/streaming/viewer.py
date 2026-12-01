"""Sending one camera's images to one viewer, at the rate that viewer asked for.

The camera's ffmpeg encodes each JPEG once and every viewer shares it; a viewer's rate
only decides which images it gets. Images go out the moment ffmpeg produces them (no
added latency) and a viewer slower than the camera skips some. A viewer that cannot keep
up does not queue anything: when it is ready again it gets the newest image.
"""

import asyncio
import math
import struct
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from app.streaming.worker import CameraWorker, WorkerStopped

# A binary message is FRAME_HEADER + JPEG: seq (uint32) and the time the image came out of
# ffmpeg (float64, ms since the epoch, from which the browser computes the latency).
FRAME_HEADER = struct.Struct("<Id")
MIN_FPS, MAX_FPS = 0.2, 30.0
WORKER_CHECK_S = 1.0  # longest wait for an image before checking the camera's worker again
WORKER_POLL_S = 0.2  # while the camera has no running worker


@dataclass
class Pace:
    """The viewer's frame rate; the viewer may change it while it watches."""

    fps: float

    def __post_init__(self) -> None:
        self.set(self.fps)

    def set(self, fps: float) -> None:
        self.fps = min(MAX_FPS, max(MIN_FPS, fps))


async def send_frames(
    send: Callable[[bytes], Awaitable[None]],
    current_worker: Callable[[], CameraWorker | None],
    pace: Pace,
) -> None:
    loop = asyncio.get_running_loop()
    worker: CameraWorker | None = None
    last_seq = 0
    last_sent = -math.inf  # scheduled (anchored) loop time of the last image sent
    while True:
        current = current_worker()
        if current is not worker:  # first pass, new settings applied, camera disabled
            worker, last_seq = current, 0
        if worker is None or worker.stopping:
            await asyncio.sleep(WORKER_POLL_S)
            continue
        try:
            async with asyncio.timeout(WORKER_CHECK_S):
                frame = await worker.wait_frame(last_seq)
        except TimeoutError:  # no new image (stream down?): check the worker again
            continue
        except WorkerStopped:  # replaced (new settings): move to the new worker right away
            continue
        last_seq = frame.seq
        now = loop.time()
        period = 1 / pace.fps  # read every time: a new rate applies to the very next image
        due = last_sent + period
        # Half a camera frame of slack: images arrive with some jitter, and a viewer at the
        # camera's own rate must not skip one that came a little early.
        if now + 0.5 / worker.config.fps < due:
            continue  # too early for this viewer: skip this image
        await send(FRAME_HEADER.pack(frame.seq % 2**32, frame.ts * 1000) + frame.jpeg)
        # Anchored to the schedule, so a late image does not make the next ones look early;
        # after the first image or a real gap (over a period) it starts over: no burst.
        last_sent = due if now - due < period else now

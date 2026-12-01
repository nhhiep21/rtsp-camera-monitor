"""Fake camera sources and polling for the streaming tests."""

import asyncio
import shutil
import sys
from collections.abc import Callable
from typing import Any

from app.config import Settings
from app.streaming.ffmpeg import StreamConfig
from app.streaming.worker import CommandBuilder

FFMPEG = shutil.which("ffmpeg")

# Short timeouts, so that failures and recoveries happen within a second.
FAST: dict[str, Any] = {
    "first_frame_timeout_s": 3.0,
    "stall_timeout_s": 0.6,
    "kill_timeout_s": 0.5,
    "backoff_base_s": 0.05,
    "backoff_max_s": 0.2,
    "start_stagger_s": 0.0,
}


def fast_settings(**overrides: Any) -> Settings:
    return Settings(**{**FAST, **overrides})


def lavfi_source(duration_s: float | None = None) -> CommandBuilder:
    """A real ffmpeg writing a JPEG test pattern at the camera's fps, instead of reading RTSP."""

    def build(config: StreamConfig, settings: Settings) -> list[str]:
        assert FFMPEG is not None
        pattern = f"testsrc2=size={config.width}x{config.height}:rate={config.fps}"
        command = [FFMPEG, "-hide_banner", "-loglevel", "error", "-nostdin", "-re",
                   "-f", "lavfi", "-i", pattern]
        if duration_s is not None:
            command += ["-t", str(duration_s)]
        return command + ["-c:v", "mjpeg", "-q:v", "5", "-f", "image2pipe", "pipe:1"]

    return build


def silent_source(config: StreamConfig, settings: Settings) -> list[str]:
    """A process that runs but never writes an image."""
    return [sys.executable, "-c", "import time; time.sleep(60)"]


def stubborn_source(config: StreamConfig, settings: Settings) -> list[str]:
    """Images at the camera's fps from a process that ignores SIGTERM, like an ffmpeg stuck
    in a write: stopping it takes kill_timeout_s, then SIGKILL."""
    code = (
        "import signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "image = b'\\xff\\xd8' + bytes(1000) + b'\\xff\\xd9'\n"
        "while True:\n"
        "    sys.stdout.buffer.write(image)\n"
        "    sys.stdout.buffer.flush()\n"
        f"    time.sleep({1 / config.fps})\n"
    )
    return [sys.executable, "-c", code]


async def wait_until(predicate: Callable[[], bool], timeout_s: float = 10.0) -> None:
    """Poll the state under test (polling is the point here, hence the noqa)."""
    async with asyncio.timeout(timeout_s):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.02)

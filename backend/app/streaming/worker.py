"""One camera = one CameraWorker = at most one ffmpeg process at a time.

The worker loops over sessions: start ffmpeg, read JPEG images from its stdout until
something goes wrong, stop it, wait (backoff), start again. The watchdog is the read
deadline: the next complete image must arrive within `stall_timeout_s` of the previous one,
or within `first_frame_timeout_s` of starting ffmpeg. That catches every way a stream can
die, including the silent ones: a server that keeps the TCP connection open but sends
nothing, or an ffmpeg process that hangs.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from app.config import Settings
from app.models import StreamState
from app.schemas import ProcessUsage, StreamStatus
from app.streaming.backoff import Backoff
from app.streaming.ffmpeg import StreamConfig, build_command, describe_failure, parse_source_info
from app.streaming.mjpeg import MjpegSplitter
from app.streaming.rate import RateMeter

log = logging.getLogger(__name__)

READ_SIZE = 64 * 1024
STDERR_TAIL_LINES = 20


@dataclass(frozen=True)
class Frame:
    seq: int
    ts: float  # wall-clock time (epoch seconds) when the image came out of ffmpeg
    jpeg: bytes


class WorkerStopped(Exception):
    """Raised to someone waiting for images of a worker that has been stopped."""


@dataclass(frozen=True)
class StreamEvent:
    """A change worth keeping in the event log."""

    type: str
    severity: str
    message: str
    data: dict[str, Any] = field(default_factory=dict)


# Called on every state change; must not block (the supervisor only queues a DB write).
ChangeCallback = Callable[["CameraWorker", StreamEvent | None], None]
CommandBuilder = Callable[[StreamConfig, Settings], list[str]]


def utcnow() -> datetime:
    return datetime.now(UTC)


class CameraWorker:
    def __init__(
        self,
        camera_id: int,
        config: StreamConfig,
        settings: Settings,
        on_change: ChangeCallback,
        *,
        reconnect_count: int = 0,
        command_builder: CommandBuilder = build_command,
    ) -> None:
        self.camera_id = camera_id
        self.config = config
        self._settings = settings
        self._on_change = on_change
        self._command_builder = command_builder
        self._backoff = Backoff(settings.backoff_base_s, settings.backoff_max_s)
        self._task: asyncio.Task[None] | None = None
        self._proc: asyncio.subprocess.Process | None = None
        self._stderr_reader: asyncio.Task[None] | None = None

        self.state = StreamState.CONNECTING
        self.state_since = utcnow()
        self.connected_since: datetime | None = None
        self.reconnect_count = reconnect_count
        self.failed_attempts = 0
        self.next_retry_at: datetime | None = None
        self.last_error: str | None = None
        self.source_info: dict[str, Any] | None = None
        self.pid: int | None = None

        self.latest: Frame | None = None
        self.frames_total = 0
        self._ingest_rate = RateMeter()
        self._frame_ready = asyncio.Event()
        self._stopping = False  # set when stop() begins: no more images from this worker
        self._stderr_tail: deque[str] = deque(maxlen=STDERR_TAIL_LINES)
        self._down_since: datetime | None = None
        self._last_logged_failure: str | None = None

    # -- control ------------------------------------------------------------------

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name=f"camera-{self.camera_id}")

    async def stop(self, reason: str) -> None:
        """Stop ffmpeg and the worker for good; the final state is STOPPED.

        Viewers are sent away first: they move to the camera's new worker at once instead of
        waiting until ffmpeg has exited (up to kill_timeout_s if it ignores SIGTERM).
        Safe to call again: if a previous call was interrupted (cancelled), the next one
        finishes the cleanup."""
        self._stopping = True
        self._wake_waiters()  # viewers waiting here look for the camera's new worker
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self._close_session()  # the task may have been cancelled in the middle of one
        if self.state is not StreamState.STOPPED:
            event = StreamEvent("STREAM_STOPPED", "info", f"stream stopped: {reason}")
            self._set_state(StreamState.STOPPED, event)

    @property
    def stopped(self) -> bool:
        return self.state is StreamState.STOPPED

    @property
    def stopping(self) -> bool:
        """stop() has begun (or finished): this worker sends no more images."""
        return self._stopping

    async def wait_frame(self, after_seq: int = 0) -> Frame:
        """The newest image with seq > after_seq, waiting for it if necessary.
        Raises WorkerStopped once stop() has begun."""
        while (frame := self.latest) is None or frame.seq <= after_seq:
            if self._stopping:
                raise WorkerStopped
            await self._frame_ready.wait()
        return frame

    def status(self, process: ProcessUsage | None = None) -> StreamStatus:
        now = utcnow()
        latest = self.latest
        uptime = (now - self.connected_since).total_seconds() if self.connected_since else None
        return StreamStatus(
            state=self.state,
            state_since=self.state_since,
            connected_since=self.connected_since,
            uptime_s=round(uptime, 1) if uptime is not None else None,
            last_frame_at=datetime.fromtimestamp(latest.ts, UTC) if latest else None,
            ingest_fps=round(self._ingest_rate.rate(time.monotonic()), 1),
            frames_total=self.frames_total,
            reconnect_count=self.reconnect_count,
            failed_attempts=self.failed_attempts,
            next_retry_at=self.next_retry_at,
            last_error=self.last_error,
            source_info=self.source_info,
            process=process,
        )

    # -- session loop ---------------------------------------------------------------

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        first = True
        while True:
            self._set_state(StreamState.CONNECTING if first else StreamState.RECONNECTING)
            first = False
            try:
                failure = await self._session()
            except Exception as exc:  # a bug must not end the supervision of this camera
                log.exception("camera=%s session crashed", self.camera_id)
                failure = f"internal error: {exc!r}"
            retry_at = loop.time() + self._session_failed(failure)  # DISCONNECTED right away,
            await self._close_session()  # then stop ffmpeg (a frozen one takes kill_timeout_s)
            await asyncio.sleep(max(0.0, retry_at - loop.time()))

    async def _session(self) -> str:
        """Run ffmpeg and publish its images until the stream fails; return the reason.
        ffmpeg may still be running afterwards: _close_session() stops it."""
        loop = asyncio.get_running_loop()
        self._stderr_tail.clear()
        try:
            self._proc = proc = await asyncio.create_subprocess_exec(
                *self._command_builder(self.config, self._settings),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except OSError as exc:
            return f"cannot start ffmpeg: {exc}"
        self.pid = proc.pid
        assert proc.stdout is not None and proc.stderr is not None
        self._stderr_reader = stderr_reader = asyncio.create_task(self._read_stderr(proc.stderr))
        splitter = MjpegSplitter()
        started = loop.time()
        last_image: float | None = None
        while True:
            if last_image is None:
                deadline = started + self._settings.first_frame_timeout_s
                problem = f"no image within {self._settings.first_frame_timeout_s:g} s"
            else:
                deadline = last_image + self._settings.stall_timeout_s
                problem = f"stalled: no image for {self._settings.stall_timeout_s:g} s"
            try:
                async with asyncio.timeout_at(deadline):
                    chunk = await proc.stdout.read(READ_SIZE)
            except TimeoutError:
                return problem
            if not chunk:  # ffmpeg closed stdout: it is exiting
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(self._settings.kill_timeout_s):
                        await proc.wait()
                        await stderr_reader  # its last lines usually name the cause
                return describe_failure(self._stderr_tail, proc.returncode)
            for jpeg in splitter.feed(chunk):
                last_image = loop.time()
                self._publish(jpeg)
                if self.state is not StreamState.CONNECTED:
                    self._connected(time_to_first_frame=last_image - started)

    async def _close_session(self) -> None:
        """Stop ffmpeg and its stderr reader. A reference is only dropped once its cleanup
        has finished, so a cleanup interrupted by stop() is simply done again."""
        if self._proc is not None:
            await self._terminate(self._proc)
            self._proc = None
        if self._stderr_reader is not None:
            self._stderr_reader.cancel()
            await asyncio.gather(self._stderr_reader, return_exceptions=True)
            self._stderr_reader = None
        self.pid = None

    async def _read_stderr(self, stream: asyncio.StreamReader) -> None:
        """Keep draining stderr (a full pipe would block ffmpeg) and remember the last lines."""
        while True:
            try:
                raw = await stream.readline()
            except ValueError:  # a line longer than the reader's limit: skip it
                continue
            if not raw:
                return
            line = raw.decode(errors="replace").rstrip()
            if not line:
                continue
            self._stderr_tail.append(line)
            if self.source_info is None:
                self.source_info = parse_source_info(line)

    async def _terminate(self, proc: asyncio.subprocess.Process) -> None:
        """SIGTERM, then SIGKILL: a frozen (SIGSTOP) process ignores SIGTERM until resumed."""
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError):
            proc.terminate()
        try:
            async with asyncio.timeout(self._settings.kill_timeout_s):
                await proc.wait()
        except TimeoutError:
            log.warning("camera=%s ffmpeg pid=%s ignored SIGTERM", self.camera_id, proc.pid)
            with contextlib.suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()

    # -- state changes ----------------------------------------------------------------

    def _publish(self, jpeg: bytes) -> None:
        self.frames_total += 1
        self.latest = Frame(self.frames_total, time.time(), jpeg)
        self._ingest_rate.tick(time.monotonic())
        self._wake_waiters()

    def _wake_waiters(self) -> None:
        """Wake everyone in wait_frame(); later callers wait on a fresh event."""
        ready, self._frame_ready = self._frame_ready, asyncio.Event()
        ready.set()

    def _connected(self, time_to_first_frame: float) -> None:
        now = utcnow()
        data: dict[str, Any] = {
            "time_to_first_frame_s": round(time_to_first_frame, 2),
            "failed_attempts": self.failed_attempts,
        }
        if self._down_since is not None:
            data["downtime_s"] = round((now - self._down_since).total_seconds(), 1)
        if self.state is StreamState.RECONNECTING:
            self.reconnect_count += 1
        self.connected_since = now
        self.failed_attempts = 0
        self.next_retry_at = None
        self._down_since = None
        self._last_logged_failure = None
        self._set_state(StreamState.CONNECTED, StreamEvent("STREAM_UP", "info", "stream up", data))

    def _session_failed(self, failure: str) -> float:
        """Move to DISCONNECTED and return the backoff delay before the next attempt."""
        now = utcnow()
        event = None
        if self.state is StreamState.CONNECTED:
            assert self.connected_since is not None
            uptime = (now - self.connected_since).total_seconds()
            if uptime >= self._settings.stable_after_s:
                self._backoff.reset()
            self._down_since = now
            event = StreamEvent(
                "STREAM_DOWN", "error", f"stream lost: {failure}", {"uptime_s": round(uptime, 1)}
            )
        else:
            self.failed_attempts += 1
            self._down_since = self._down_since or now
            if failure != self._last_logged_failure:  # log a repeated failure only once
                self._last_logged_failure = failure
                event = StreamEvent(
                    "CONNECT_FAILED",
                    "warning",
                    f"cannot connect: {failure}",
                    {"failed_attempts": self.failed_attempts},
                )
        delay = self._backoff.next_delay()
        self.last_error = failure
        self.next_retry_at = now + timedelta(seconds=delay)
        self._set_state(StreamState.DISCONNECTED, event)
        return delay

    def _set_state(self, state: StreamState, event: StreamEvent | None = None) -> None:
        if state is not self.state:
            detail = f": {event.message}" if event else ""
            log.info("camera=%s %s -> %s%s", self.camera_id, self.state, state, detail)
            self.state = state
            self.state_since = utcnow()
        if state is not StreamState.CONNECTED:
            self.connected_since = None
        self._on_change(self, event)

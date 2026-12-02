"""Keeps exactly one CameraWorker per enabled camera, in line with the cameras table."""

import asyncio
import contextlib
import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.metrics import ResourceMonitor
from app.models import Camera, CameraStatus
from app.schemas import ProcessUsage, StreamStatus
from app.streaming.ffmpeg import StreamConfig, build_command
from app.streaming.worker import CameraWorker, CommandBuilder, Frame, StreamEvent, utcnow
from app.streaming.writer import StatusWriter

log = logging.getLogger(__name__)

EVENT_QUEUE_SIZE = 256  # per subscriber; a subscriber that falls this far behind misses events


class StreamSupervisor:
    """Level-triggered reconciliation.

    Each pass reads the desired state (enabled cameras and their stream settings) from the
    database, then stops, restarts or starts workers to match it. The API asks for a pass
    right after each change; a periodic pass also catches anything that was missed, such as
    a change made directly in the database. One task runs the passes, so they never overlap.

    New stream settings (URL, size, fps) restart the camera's worker: its ffmpeg stops, a new
    one starts with the new settings, and the viewers move to it as soon as it has an image.
    """

    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        writer: StatusWriter,
        monitor: ResourceMonitor,
        command_builder: CommandBuilder = build_command,
    ) -> None:
        self.workers: dict[int, CameraWorker] = {}  # the worker of each enabled camera
        self._settings = settings
        self._sessionmaker = sessionmaker
        self._writer = writer
        self._monitor = monitor
        self._command_builder = command_builder
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="stream-supervisor")

    def request_reconcile(self) -> None:
        self._wake.set()

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        workers = list(self.workers.values())
        await asyncio.gather(*(worker.stop("backend shutting down") for worker in workers))
        self.workers.clear()

    def status(self, camera_id: int) -> StreamStatus | None:
        worker = self.workers.get(camera_id)
        if worker is None:
            return None
        usage = self._monitor.processes.get(worker.pid) if worker.pid else None
        process = (
            ProcessUsage(pid=worker.pid, cpu_percent=usage.cpu_percent, rss_bytes=usage.rss_bytes)
            if worker.pid and usage
            else None
        )
        return worker.status(process)

    def latest_frame(self, camera_id: int) -> Frame | None:
        worker = self.workers.get(camera_id)
        return worker.latest if worker else None

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        """A queue that receives every stream event as it happens (for the web UI)."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=EVENT_QUEUE_SIZE)
        self._subscribers.add(queue)
        return queue

    def unsubscribe(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(queue)

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            try:
                await self.reconcile()
            except Exception:  # e.g. the database is unreachable: try again on the next pass
                log.exception("reconcile pass failed")
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(self._settings.reconcile_interval_s):
                    await self._wake.wait()

    async def reconcile(self) -> None:
        async with self._sessionmaker() as session:
            cameras = (await session.scalars(select(Camera))).all()
            statuses = await session.scalars(select(CameraStatus))
            reconnects = {status.camera_id: status.reconnect_count for status in statuses}
        known = {camera.id for camera in cameras}
        desired = {
            camera.id: StreamConfig(camera.rtsp_url, camera.width, camera.height, camera.fps)
            for camera in cameras
            if camera.enabled
        }

        # 1. Stop the workers of cameras that were deleted, disabled or given new settings.
        # A worker leaves self.workers only once stopped: if this pass is cancelled midway
        # (shutdown), stop() still finds it and finishes the cleanup.
        stopping: list[tuple[CameraWorker, str]] = []
        for camera_id, worker in self.workers.items():
            if camera_id not in desired:
                reason = "camera disabled" if camera_id in known else "camera deleted"
                stopping.append((worker, reason))
            elif worker.config != desired[camera_id]:
                stopping.append((worker, "new settings"))
        await asyncio.gather(*(worker.stop(reason) for worker, reason in stopping))
        for worker, _ in stopping:
            del self.workers[worker.camera_id]
            reconnects[worker.camera_id] = worker.reconnect_count  # a restart keeps the count

        # 2. Start a worker for every enabled camera that has none (new, enabled again, or
        # restarted with new settings), a little apart: no thundering herd.
        started = 0
        for camera_id, config in desired.items():
            if camera_id in self.workers:
                continue
            if started:
                await asyncio.sleep(self._settings.start_stagger_s)
            started += 1
            worker = CameraWorker(
                camera_id,
                config,
                self._settings,
                self._on_change,
                reconnect_count=reconnects.get(camera_id, 0),
                command_builder=self._command_builder,
            )
            self.workers[camera_id] = worker
            worker.start()

    def _on_change(self, worker: CameraWorker, event: StreamEvent | None) -> None:
        if self.workers.get(worker.camera_id) is worker:  # a worker already removed: silent
            self._record(worker, event)

    def _record(self, worker: CameraWorker, event: StreamEvent | None) -> None:
        at = utcnow()
        self._writer.submit(worker.camera_id, worker.status(), event, at)
        if event is None:
            return
        message = {
            "id": None,  # same shape as GET /api/events; the database id is not known yet
            "camera_id": worker.camera_id,
            "ts": at.isoformat(),
            "type": event.type,
            "severity": event.severity,
            "message": event.message,
            "data": event.data,
        }
        for queue in self._subscribers:
            with contextlib.suppress(asyncio.QueueFull):  # a stuck viewer only misses events
                queue.put_nowait(message)

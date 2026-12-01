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
from app.rtsp_url import mask_password
from app.schemas import ProcessUsage, StreamStatus
from app.streaming.alerts import Alerts
from app.streaming.ffmpeg import StreamConfig, build_command
from app.streaming.worker import (
    CameraWorker,
    CommandBuilder,
    Frame,
    StreamEvent,
    WorkerStopped,
    utcnow,
)
from app.streaming.writer import StatusWriter

log = logging.getLogger(__name__)

EVENT_QUEUE_SIZE = 256  # per subscriber; a subscriber that falls this far behind misses events


class StreamSupervisor:
    """Level-triggered reconciliation.

    Each pass reads the desired state (enabled cameras and their stream settings) from the
    database, then starts, replaces or stops workers to match it. The API asks for a pass
    right after each change; a periodic pass also catches anything that was missed, such as
    a change made directly in the database. One task runs the passes, so they never overlap.

    New settings are applied make-before-break: a new worker runs next to the current one and
    takes over once its first image is out, so a settings change does not interrupt the
    stream. Only the current worker of a camera records state changes and events; the
    takeover itself is recorded as CONFIG_APPLIED.
    """

    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        writer: StatusWriter,
        monitor: ResourceMonitor,
        command_builder: CommandBuilder = build_command,
    ) -> None:
        self.workers: dict[int, CameraWorker] = {}  # the current worker of each camera
        self._pending: dict[int, CameraWorker] = {}  # new settings, waiting for a first image
        self._takeovers: dict[int, asyncio.Task[None]] = {}
        self._retiring: set[CameraWorker] = set()  # replaced, being stopped
        self._settings = settings
        self._sessionmaker = sessionmaker
        self._writer = writer
        self._monitor = monitor
        self._command_builder = command_builder
        self._wake = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()
        self.alerts = Alerts(settings, self._record_for_camera)

    async def start(self) -> None:
        self._task = asyncio.create_task(self._loop(), name="stream-supervisor")

    def request_reconcile(self) -> None:
        self._wake.set()

    async def stop(self) -> None:
        tasks = [task for task in (self._task, *self._takeovers.values()) if task is not None]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        everyone = [*self.workers.values(), *self._pending.values(), *self._retiring]
        await asyncio.gather(*(worker.stop("backend shutting down") for worker in everyone))
        await self.alerts.close()
        self.workers.clear()
        self._pending.clear()
        self._retiring.clear()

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
            saved = {status.camera_id: status.reconnect_count for status in statuses}
        known = {camera.id for camera in cameras}
        self.alerts.names = {camera.id: camera.name for camera in cameras}
        desired = {
            camera.id: StreamConfig(camera.rtsp_url, camera.width, camera.height, camera.fps)
            for camera in cameras
            if camera.enabled
        }

        for camera_id in [c for c in self._pending if c not in desired]:
            await self._cancel_takeover(camera_id)
        # A worker leaves self.workers only once stopped: if this pass is cancelled midway
        # (shutdown), stop() still finds it and finishes the cleanup.
        gone = [worker for camera_id, worker in self.workers.items() if camera_id not in desired]
        await asyncio.gather(
            *(
                worker.stop("camera disabled" if worker.camera_id in known else "camera deleted")
                for worker in gone
            )
        )
        for worker in gone:
            del self.workers[worker.camera_id]

        started = 0
        for camera_id, config in desired.items():
            current = self.workers.get(camera_id)
            pending = self._pending.get(camera_id)
            if pending is not None and pending.config != config:
                await self._cancel_takeover(camera_id)  # changed again before it took over
                pending = None
            if pending is not None or (current is not None and current.config == config):
                continue
            if started:
                await asyncio.sleep(self._settings.start_stagger_s)  # no thundering herd
            started += 1
            if current is None:
                worker = self._new_worker(camera_id, config, saved.get(camera_id, 0))
                self.workers[camera_id] = worker
                worker.start()
            else:
                worker = self._new_worker(camera_id, config, current.reconnect_count)
                self._pending[camera_id] = worker
                worker.start()
                self._takeovers[camera_id] = asyncio.create_task(
                    self._take_over(current, worker), name=f"takeover-{camera_id}"
                )

    def _new_worker(self, camera_id: int, config: StreamConfig, reconnects: int) -> CameraWorker:
        return CameraWorker(
            camera_id,
            config,
            self._settings,
            self._on_change,
            reconnect_count=reconnects,
            command_builder=self._command_builder,
        )

    async def _take_over(self, old: CameraWorker, new: CameraWorker) -> None:
        """Hand the camera to `new` once its first image is out (or after the first-frame
        timeout: settings that do not work are applied anyway, so their error shows)."""
        loop = asyncio.get_running_loop()
        started = loop.time()
        seamless = True
        try:
            async with asyncio.timeout(self._settings.first_frame_timeout_s):
                await new.wait_frame()
        except TimeoutError:
            seamless = False
        except WorkerStopped:  # stopped meanwhile (settings changed again, shutdown)
            return
        was_live = old.connected_since is not None  # the old settings were streaming
        if seamless and was_live:
            new.connected_since = old.connected_since  # no interruption, no new uptime
        camera_id = new.camera_id
        self.workers[camera_id] = new  # viewers move over as soon as old.stop() begins
        self._pending.pop(camera_id, None)
        self._takeovers.pop(camera_id, None)
        # `new` changed state while pending, unseen by the alerts: an incident of the old
        # settings closes here if the new ones work.
        self.alerts.on_state(camera_id, new.state, new.last_error)
        self._retiring.add(old)  # if this task is cancelled during stop(), stop() finishes it
        await old.stop("replaced by new settings")
        self._retiring.discard(old)
        took = loop.time() - started
        changed = {
            name: {"old": getattr(old.config, name), "new": getattr(new.config, name)}
            for name in ("rtsp_url", "width", "height", "fps")
            if getattr(old.config, name) != getattr(new.config, name)
        }
        if "rtsp_url" in changed:
            changed["rtsp_url"] = {k: mask_password(v) for k, v in changed["rtsp_url"].items()}
        if seamless:
            note = ", without interruption" if was_live else ", the stream is back"
            event = StreamEvent("CONFIG_APPLIED", "info",
                                f"new settings live after {took:.1f} s{note}",
                                {"changed": changed, "took_s": round(took, 2), "seamless": True})
        else:
            event = StreamEvent("CONFIG_APPLIED", "warning",
                                f"new settings applied, but no image within {took:.0f} s",
                                {"changed": changed, "took_s": round(took, 2), "seamless": False})
        self._record(new, event)

    async def _cancel_takeover(self, camera_id: int) -> None:
        if (task := self._takeovers.pop(camera_id, None)) is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        if (worker := self._pending.pop(camera_id, None)) is not None:
            await worker.stop("settings changed again")

    def _on_change(self, worker: CameraWorker, event: StreamEvent | None) -> None:
        if self.workers.get(worker.camera_id) is worker:  # pending and retired workers: silent
            self._record(worker, event)
            self.alerts.on_state(worker.camera_id, worker.state, worker.last_error)

    def _record_for_camera(self, camera_id: int, event: StreamEvent) -> None:
        if (worker := self.workers.get(camera_id)) is not None:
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

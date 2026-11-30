"""Saves stream state changes and events without ever blocking a stream loop."""

import asyncio
import contextlib
import logging
from datetime import datetime

from sqlalchemy import insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.models import CameraEvent, CameraStatus
from app.schemas import StreamStatus
from app.streaming.worker import StreamEvent

log = logging.getLogger(__name__)

PERSISTED_FIELDS = (
    "state",
    "state_since",
    "connected_since",
    "last_frame_at",
    "reconnect_count",
    "last_error",
    "source_info",
)

Record = tuple[int, StreamStatus, StreamEvent | None, datetime]


class StatusWriter:
    """Workers call submit(), which never blocks; one task writes the records in order.

    Only state changes arrive here, never frames, so the write rate is bounded by the
    reconnect backoff. While the database is unreachable a record is retried a few times,
    then dropped with an error in the log; the live status in memory stays correct.
    """

    RETRIES = 3

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine
        self._queue: asyncio.Queue[Record] = asyncio.Queue()
        self._task: asyncio.Task[None] | None = None

    def start(self) -> None:
        self._task = asyncio.create_task(self._run(), name="status-writer")

    def submit(
        self, camera_id: int, status: StreamStatus, event: StreamEvent | None, at: datetime
    ) -> None:
        self._queue.put_nowait((camera_id, status, event, at))

    async def close(self, timeout_s: float = 5.0) -> None:
        """Write what is still queued (up to timeout_s), then stop."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(timeout_s):
                await self._queue.join()
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def _run(self) -> None:
        while True:
            record = await self._queue.get()
            try:
                await self._write_with_retries(record)
            finally:
                self._queue.task_done()

    async def _write_with_retries(self, record: Record) -> None:
        camera_id = record[0]
        for attempt in range(1, self.RETRIES + 1):
            try:
                await self._write(record)
                return
            except (SQLAlchemyError, OSError) as exc:
                log.warning("camera=%s status write failed (%d/%d): %s",
                            camera_id, attempt, self.RETRIES, exc)
                await asyncio.sleep(attempt)
        log.error("camera=%s status update dropped after %d attempts", camera_id, self.RETRIES)

    async def _write(self, record: Record) -> None:
        camera_id, status, event, at = record
        if event is not None:
            async with self._engine.begin() as conn:
                await conn.execute(
                    insert(CameraEvent).values(
                        camera_id=camera_id,
                        ts=at,
                        type=event.type,
                        severity=event.severity,
                        message=event.message,
                        data=event.data or None,
                    )
                )
        values = {"camera_id": camera_id, **status.model_dump(include=set(PERSISTED_FIELDS))}
        upsert = pg_insert(CameraStatus).values(**values)
        upsert = upsert.on_conflict_do_update(
            index_elements=[CameraStatus.camera_id],
            set_={name: upsert.excluded[name] for name in PERSISTED_FIELDS},
        )
        try:
            async with self._engine.begin() as conn:
                await conn.execute(upsert)
        except IntegrityError:  # the camera was deleted in the meantime: no status to keep
            log.debug("camera=%s no longer exists, status not saved", camera_id)

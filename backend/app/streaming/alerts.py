"""Incidents: a stream that stays down for ALERT_AFTER_S opens one; its recovery closes it.

Shorter blips stay in the event log only (STREAM_DOWN / STREAM_UP), so a flaky link does not
page anyone. Opening and closing are recorded as INCIDENT_OPENED / INCIDENT_RESOLVED events
and, when ALERT_WEBHOOK_URL is set, POSTed to it as JSON.
"""

import asyncio
import json
import logging
import urllib.request
from collections.abc import Callable
from datetime import datetime
from typing import Any

from app.config import Settings
from app.models import StreamState
from app.streaming.worker import StreamEvent, utcnow

log = logging.getLogger(__name__)

WEBHOOK_TIMEOUT_S = 2.0
WEBHOOK_ATTEMPTS = 2


class Alerts:
    def __init__(self, settings: Settings, record: Callable[[int, StreamEvent], None]) -> None:
        self.names: dict[int, str] = {}  # kept up to date by the supervisor
        self._settings = settings
        self._record = record
        self._timers: dict[int, asyncio.Task[None]] = {}  # down, not yet an incident
        self._open: dict[int, datetime] = {}  # open incidents: start time
        self._reasons: dict[int, str] = {}
        self._sending: set[asyncio.Task[None]] = set()

    def on_state(self, camera_id: int, state: StreamState, reason: str | None) -> None:
        if state is StreamState.DISCONNECTED:
            self._reasons[camera_id] = reason or "unknown"
            if camera_id not in self._timers and camera_id not in self._open:
                self._timers[camera_id] = asyncio.create_task(self._open_later(camera_id))
        elif state in (StreamState.CONNECTED, StreamState.STOPPED):
            if (timer := self._timers.pop(camera_id, None)) is not None:
                timer.cancel()  # back within ALERT_AFTER_S: no incident
            if (since := self._open.pop(camera_id, None)) is not None:
                self._resolve(camera_id, since, "stream back" if state is StreamState.CONNECTED
                              else "camera stopped")

    async def close(self) -> None:
        tasks = [*self._timers.values(), *self._sending]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _open_later(self, camera_id: int) -> None:
        since = utcnow()
        await asyncio.sleep(self._settings.alert_after_s)
        self._timers.pop(camera_id, None)
        self._open[camera_id] = since
        reason = self._reasons.get(camera_id, "unknown")
        message = f"down for {self._settings.alert_after_s:g} s: {reason}"
        data = {"since": since.isoformat(), "reason": reason}
        self._record(camera_id, StreamEvent("INCIDENT_OPENED", "error", message, data))
        self._notify({"type": "incident_opened", "camera_id": camera_id,
                      "camera": self.names.get(camera_id), "since": since.isoformat(),
                      "reason": reason})

    def _resolve(self, camera_id: int, since: datetime, how: str) -> None:
        duration = round((utcnow() - since).total_seconds(), 1)
        message = f"incident over after {duration:g} s ({how})"
        data = {"since": since.isoformat(), "duration_s": duration}
        self._record(camera_id, StreamEvent("INCIDENT_RESOLVED", "info", message, data))
        self._notify({"type": "incident_resolved", "camera_id": camera_id,
                      "camera": self.names.get(camera_id), "since": since.isoformat(),
                      "duration_s": duration, "how": how})

    def _notify(self, payload: dict[str, Any]) -> None:
        if not self._settings.alert_webhook_url:
            return
        task = asyncio.create_task(asyncio.to_thread(post_json, self._settings.alert_webhook_url,
                                                     payload))
        self._sending.add(task)  # keep a reference until it is done
        task.add_done_callback(self._sending.discard)


def post_json(url: str, payload: dict[str, Any]) -> None:
    """Blocking POST with a short timeout and one retry (runs in a thread)."""
    body = json.dumps(payload).encode()
    for attempt in range(1, WEBHOOK_ATTEMPTS + 1):
        request = urllib.request.Request(
            url, data=body, method="POST", headers={"Content-Type": "application/json"}
        )
        try:
            with urllib.request.urlopen(request, timeout=WEBHOOK_TIMEOUT_S):
                return
        except OSError as exc:  # URLError, HTTPError and timeouts are all OSError
            log.warning("alert webhook failed (%d/%d): %s", attempt, WEBHOOK_ATTEMPTS, exc)
    log.error("alert dropped after %d attempts: %s", WEBHOOK_ATTEMPTS, payload["type"])

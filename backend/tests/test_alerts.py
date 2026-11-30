"""Alerts: short blips ignored, incidents opened and resolved, webhook calls."""

import asyncio
import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.models import StreamState
from app.streaming.alerts import Alerts
from tests.helpers import fast_settings, wait_until

pytestmark = pytest.mark.anyio


class Receiver:
    """A local HTTP server that keeps the webhook payloads it receives."""

    def __init__(self) -> None:
        received = self.received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/alerts"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def receiver() -> Iterator[Receiver]:
    receiver = Receiver()
    yield receiver
    receiver.server.shutdown()
    receiver.server.server_close()


def make_alerts(receiver: Receiver) -> tuple[Alerts, list[tuple[int, str]]]:
    recorded: list[tuple[int, str]] = []
    settings = fast_settings(alert_after_s=0.3, alert_webhook_url=receiver.url)
    alerts = Alerts(settings, lambda camera_id, event: recorded.append((camera_id, event.type)))
    alerts.names = {1: "cam01"}
    return alerts, recorded


async def test_a_short_blip_is_not_an_incident(receiver):
    alerts, recorded = make_alerts(receiver)
    alerts.on_state(1, StreamState.DISCONNECTED, "stalled: no image for 5 s")
    await asyncio.sleep(0.1)
    alerts.on_state(1, StreamState.CONNECTED, None)
    await asyncio.sleep(0.4)
    await alerts.close()
    assert recorded == []
    assert receiver.received == []


async def test_a_long_outage_opens_and_resolves_an_incident(receiver):
    alerts, recorded = make_alerts(receiver)
    alerts.on_state(1, StreamState.DISCONNECTED, "stalled: no image for 5 s")
    alerts.on_state(1, StreamState.RECONNECTING, None)  # retries do not restart the clock
    alerts.on_state(1, StreamState.DISCONNECTED, "unreachable: Connection refused")
    await asyncio.sleep(0.5)
    alerts.on_state(1, StreamState.CONNECTED, None)
    await wait_until(lambda: len(receiver.received) == 2, timeout_s=5)
    await alerts.close()

    assert recorded == [(1, "INCIDENT_OPENED"), (1, "INCIDENT_RESOLVED")]
    opened, resolved = receiver.received
    assert opened["type"] == "incident_opened" and opened["camera"] == "cam01"
    assert opened["reason"] == "unreachable: Connection refused"  # the latest reason
    assert resolved["type"] == "incident_resolved" and resolved["duration_s"] >= 0.4


async def test_disabling_a_camera_closes_its_incident(receiver):
    alerts, recorded = make_alerts(receiver)
    alerts.on_state(1, StreamState.DISCONNECTED, "timeout: Connection timed out")
    await asyncio.sleep(0.4)
    alerts.on_state(1, StreamState.STOPPED, None)
    await wait_until(lambda: len(receiver.received) == 2, timeout_s=5)
    await alerts.close()
    assert recorded == [(1, "INCIDENT_OPENED"), (1, "INCIDENT_RESOLVED")]
    assert receiver.received[1]["how"] == "camera stopped"

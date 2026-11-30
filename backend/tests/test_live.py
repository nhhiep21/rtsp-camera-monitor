"""The WebSocket feeds end to end, through Starlette's TestClient (synchronous: it runs the
app in a thread), with ffmpeg test patterns instead of RTSP cameras."""

import json
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.main import create_app
from app.streaming.viewer import FRAME_HEADER
from tests.helpers import FAST, FFMPEG, lavfi_source

pytestmark = pytest.mark.skipif(FFMPEG is None, reason="needs ffmpeg")


@pytest.fixture
def client(test_settings, clean_database) -> Iterator[TestClient]:
    settings = test_settings.model_copy(update={**FAST, "streaming_enabled": True})
    with TestClient(create_app(settings, command_builder=lavfi_source())) as client:
        yield client


def connected_camera(client: TestClient, name: str = "a") -> int:
    camera = client.post("/api/cameras", json={"name": name, "rtsp_url": f"rtsp://t/{name}"})
    camera_id = camera.json()["id"]
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        status = client.get(f"/api/cameras/{camera_id}/status").json()
        if status and status["state"] == "connected":
            return camera_id
        time.sleep(0.05)
    raise TimeoutError("camera did not connect")


def receive_for(ws, seconds: float) -> list[bytes]:
    end, messages = time.monotonic() + seconds, []
    while time.monotonic() < end:
        messages.append(ws.receive_bytes())
    return messages


def test_stream_sends_jpeg_at_the_viewers_rate(client):
    camera_id = connected_camera(client)  # the camera itself produces 10 images/s
    with client.websocket_connect(f"/ws/cameras/{camera_id}/stream?fps=4") as ws:
        slow = receive_for(ws, 2.0)
        ws.send_text(json.dumps({"fps": 10}))
        receive_for(ws, 0.3)  # the old pace may still delay the next image
        fast = receive_for(ws, 2.0)

    assert 7 <= len(slow) <= 10
    assert 17 <= len(fast) <= 22
    seq, ts_ms = FRAME_HEADER.unpack_from(fast[-1])
    assert seq > FRAME_HEADER.unpack_from(slow[0])[0]
    assert abs(time.time() * 1000 - ts_ms) < 1000  # timestamp from the server clock, in ms
    jpeg = fast[-1][FRAME_HEADER.size :]
    assert jpeg[:2] == b"\xff\xd8" and jpeg[-2:] == b"\xff\xd9"


def test_stream_of_an_unknown_camera_is_closed_with_4404(client):
    with client.websocket_connect("/ws/cameras/999/stream") as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_bytes()
    assert closed.value.code == 4404


def test_status_feed_pushes_state_and_events(client):
    camera_id = connected_camera(client)
    with client.websocket_connect("/ws/status") as ws:
        status = ws.receive_json()
        assert status["type"] == "status"
        assert status["system"]["host"]["cpu_count"] > 0
        assert abs(status["server_time"] - time.time() * 1000) < 1000
        [camera] = status["cameras"]
        assert (camera["id"], camera["status"]["state"]) == (camera_id, "connected")

        client.patch(f"/api/cameras/{camera_id}", json={"enabled": False})
        for _ in range(10):  # statuses arrive every second; the event comes in between
            message = ws.receive_json()
            if message["type"] == "event":
                break
        assert message["event"]["type"] == "STREAM_STOPPED"
        assert message["event"]["camera_id"] == camera_id


def test_the_ui_is_served(client):
    page = client.get("/")
    assert page.status_code == 200 and "Camera Monitor" in page.text
    assert client.get("/static/app.js").status_code == 200

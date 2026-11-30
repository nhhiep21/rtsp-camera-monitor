"""WebSocket feeds of the web UI: the images of one camera, and the state of all cameras."""

import asyncio
import contextlib
import json
import time
from collections.abc import Callable, Coroutine
from typing import Any

import anyio
from fastapi import APIRouter, FastAPI, WebSocket, WebSocketDisconnect

from app.api.cameras import camera_overview
from app.api.system import collect_metrics
from app.models import Camera
from app.streaming.viewer import Pace, send_frames

router = APIRouter()

STATUS_INTERVAL_S = 1.0
CLOSE_NOT_FOUND = 4404  # application close codes are 4000-4999


@router.websocket("/ws/cameras/{camera_id}/stream")
async def camera_stream(websocket: WebSocket, camera_id: int, fps: float = 10.0) -> None:
    """Binary messages: FRAME_HEADER (seq, timestamp in ms) + JPEG, at most `fps` per second.
    Send {"fps": n} to change the rate without reconnecting."""
    await websocket.accept()
    supervisor = websocket.app.state.supervisor
    async with websocket.app.state.sessionmaker() as session:
        known = await session.get(Camera, camera_id) is not None
    if not known or supervisor is None:
        await websocket.close(CLOSE_NOT_FOUND, "unknown camera" if not known else "no streaming")
        return

    pace = Pace(fps)

    def on_message(message: dict[str, Any]) -> None:
        if isinstance(message.get("fps"), int | float):
            pace.set(message["fps"])

    frames = send_frames(websocket.send_bytes, lambda: supervisor.workers.get(camera_id), pace)
    await serve(websocket, frames, on_message)


@router.websocket("/ws/status")
async def status_feed(websocket: WebSocket) -> None:
    """JSON messages: {"type": "status", ...} every second (cameras with their stream status,
    system metrics, server time) and {"type": "event", "event": {...}} as events happen."""
    await websocket.accept()
    supervisor = websocket.app.state.supervisor
    events = supervisor.subscribe() if supervisor else asyncio.Queue()
    try:
        await serve(websocket, push_status(websocket, events))
    finally:
        if supervisor is not None:
            supervisor.unsubscribe(events)


async def push_status(websocket: WebSocket, events: asyncio.Queue[dict[str, Any]]) -> None:
    while True:
        await websocket.send_json(await status_message(websocket.app))
        with anyio.move_on_after(STATUS_INTERVAL_S):  # events in between, as they happen
            while True:
                await websocket.send_json({"type": "event", "event": await events.get()})


async def status_message(app: FastAPI) -> dict[str, Any]:
    async with app.state.sessionmaker() as session:
        cameras = await camera_overview(session, app.state.supervisor)
    metrics = await collect_metrics(app.state.monitor, app.state.supervisor)
    return {
        "type": "status",
        "server_time": time.time() * 1000,  # lets the browser correct its clock for latency
        "cameras": [camera.model_dump(mode="json") for camera in cameras],
        "system": metrics.model_dump(mode="json"),
    }


async def serve(
    websocket: WebSocket,
    producer: Coroutine[Any, Any, None],
    on_message: Callable[[dict[str, Any]], None] | None = None,
) -> None:
    """Run `producer` until the client leaves; hand the client's JSON messages to on_message.

    An anyio task group, like Starlette itself uses: whichever side ends first cancels the
    other, and a cancellation from outside reaches both."""
    async with anyio.create_task_group() as group:

        async def produce() -> None:
            with contextlib.suppress(WebSocketDisconnect):  # sending to a client that left
                await producer
            group.cancel_scope.cancel()

        async def receive() -> None:
            while True:
                message = await websocket.receive()
                if message["type"] == "websocket.disconnect":
                    group.cancel_scope.cancel()
                    return
                with contextlib.suppress(ValueError, TypeError):
                    data = json.loads(message.get("text") or "")
                    if on_message is not None and isinstance(data, dict):
                        on_message(data)

        group.start_soon(produce)
        group.start_soon(receive)

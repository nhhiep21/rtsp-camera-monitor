"""Camera registry API (needs PostgreSQL, see conftest.py)."""

import asyncio
from datetime import datetime

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.anyio

CAM = {"name": "cam01", "rtsp_url": "rtsp://admin:secret@rtsp-sim:8554/cam01"}


async def create(client, **overrides):
    return await client.post("/api/cameras", json={**CAM, **overrides})


async def test_create_applies_defaults_and_masks_password(client):
    resp = await create(client)
    assert resp.status_code == 201
    body = resp.json()
    assert body["rtsp_url"] == "rtsp://admin:***@rtsp-sim:8554/cam01"
    assert (body["width"], body["height"], body["fps"], body["enabled"]) == (640, 360, 10, True)

    assert (await client.get(f"/api/cameras/{body['id']}")).json() == body
    assert [c["name"] for c in (await client.get("/api/cameras")).json()] == ["cam01"]


@pytest.mark.parametrize(
    "overrides",
    [
        {"rtsp_url": "http://rtsp-sim:8554/cam01"},  # wrong scheme
        {"rtsp_url": "rtsp:///cam01"},  # no host
        {"fps": 0},
        {"fps": 31},
        {"width": 641},  # odd width cannot be encoded as YUV 4:2:0
        {"height": 4000},
        {"name": ""},
        {"fsp": 10},  # unknown field (typo) is rejected, not ignored
    ],
)
async def test_create_rejects_invalid_input(client, overrides):
    assert (await create(client, **overrides)).status_code == 422


async def test_duplicate_name_is_conflict(client):
    assert (await create(client)).status_code == 201
    resp = await create(client, rtsp_url="rtsp://rtsp-sim:8554/cam02")
    assert resp.status_code == 409


async def test_channel_limit(client, test_settings):
    for i in range(test_settings.max_channels):
        assert (await create(client, name=f"cam{i}")).status_code == 201
    resp = await create(client, name="one-too-many")
    assert resp.status_code == 409
    assert "limit" in resp.json()["detail"]


async def test_channel_limit_holds_under_concurrent_requests(client, test_settings):
    responses = await asyncio.gather(*(create(client, name=f"cam{i}") for i in range(10)))
    created = [r for r in responses if r.status_code == 201]
    assert len(created) == test_settings.max_channels
    assert len((await client.get("/api/cameras")).json()) == test_settings.max_channels


async def test_unknown_camera_is_404(client):
    assert (await client.get("/api/cameras/999")).status_code == 404
    assert (await client.patch("/api/cameras/999", json={"fps": 5})).status_code == 404
    assert (await client.delete("/api/cameras/999")).status_code == 404


async def test_patch_changes_only_given_fields(client):
    cam = (await create(client)).json()
    resp = await client.patch(
        f"/api/cameras/{cam['id']}", json={"fps": 5, "width": 1280, "height": 720}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert (body["name"], body["fps"], body["width"], body["height"]) == ("cam01", 5, 1280, 720)
    assert datetime.fromisoformat(body["updated_at"]) > datetime.fromisoformat(cam["updated_at"])


async def test_patch_rejects_nulls_and_duplicate_names(client):
    cam = (await create(client)).json()
    await create(client, name="cam02")
    url = f"/api/cameras/{cam['id']}"
    assert (await client.patch(url, json={"fps": None})).status_code == 422
    assert (await client.patch(url, json={"name": "cam02"})).status_code == 409


async def test_delete_keeps_masked_audit_trail(client):
    cam = (await create(client)).json()
    new_url = "rtsp://admin:new-secret@rtsp-sim:8554/cam02"
    await client.patch(f"/api/cameras/{cam['id']}", json={"rtsp_url": new_url})
    await client.patch(f"/api/cameras/{cam['id']}", json={"fps": 10})  # no change, no event
    assert (await client.delete(f"/api/cameras/{cam['id']}")).status_code == 204
    assert (await client.get(f"/api/cameras/{cam['id']}")).status_code == 404

    events = (await client.get("/api/events", params={"camera_id": cam["id"]})).json()
    assert [e["type"] for e in events] == ["CAMERA_DELETED", "CAMERA_UPDATED", "CAMERA_CREATED"]
    assert events[1]["data"]["rtsp_url"]["new"] == "rtsp://admin:***@rtsp-sim:8554/cam02"
    assert "secret" not in str(events)  # passwords never reach the log


async def test_status_and_snapshot_without_a_stream(client):
    cam = (await create(client)).json()
    assert cam["status"] is None  # streaming is disabled in these tests: nothing reported yet
    assert (await client.get(f"/api/cameras/{cam['id']}/status")).json() is None
    assert (await client.get(f"/api/cameras/{cam['id']}/snapshot")).status_code == 404
    assert (await client.get("/api/cameras/999/status")).status_code == 404


async def test_status_falls_back_to_the_saved_state(client, app):
    cam = (await create(client)).json()
    async with app.state.sessionmaker() as session:  # what a stopped worker leaves behind
        await session.execute(
            text(
                "INSERT INTO camera_status (camera_id, state, state_since, reconnect_count,"
                " last_error) VALUES (:id, 'stopped', now(), 3, 'stalled: no image for 5 s')"
            ),
            {"id": cam["id"]},
        )
        await session.commit()
    status = (await client.get(f"/api/cameras/{cam['id']}")).json()["status"]
    assert (status["state"], status["reconnect_count"]) == ("stopped", 3)
    assert status["last_error"] == "stalled: no image for 5 s"


async def test_system_metrics(client):
    body = (await client.get("/api/system/metrics")).json()
    assert body["host"]["cpu_count"] > 0
    assert 0 <= body["host"]["cpu_percent"] <= 100
    assert 0 < body["host"]["memory_used_bytes"] < body["host"]["memory_total_bytes"]
    assert body["backend"]["rss_bytes"] > 0
    assert body["gpu"]["available"] is False
    assert body["channels"] == {}


async def test_health(client):
    resp = await client.get("/api/health")
    assert resp.status_code == 200
    assert resp.json()["database"] == "ok"

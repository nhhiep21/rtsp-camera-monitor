"""Camera registry: CRUD on `cameras`, with an audit event for every change."""

from collections.abc import Sequence
from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import SessionDep, SettingsDep
from app.models import Camera, CameraEvent
from app.schemas import CameraCreate, CameraRead, CameraUpdate

router = APIRouter(prefix="/api/cameras", tags=["cameras"])

# Transaction-level advisory lock held by every POST, so that two concurrent requests
# cannot both pass the MAX_CHANNELS check.
CREATE_LOCK_KEY = 0x63616D  # "cam"
UNIQUE_VIOLATION = "23505"  # PostgreSQL SQLSTATE


async def get_camera_or_404(session: AsyncSession, camera_id: int) -> Camera:
    camera = await session.get(Camera, camera_id)
    if camera is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"camera {camera_id} not found")
    return camera


async def flush_or_conflict(session: AsyncSession) -> None:
    """Flush pending changes; a duplicate camera name becomes HTTP 409."""
    try:
        await session.flush()
    except IntegrityError as exc:
        if getattr(exc.orig, "sqlstate", None) != UNIQUE_VIOLATION:
            raise
        raise HTTPException(status.HTTP_409_CONFLICT, "camera name already exists") from exc


def snapshot(camera: Camera) -> dict[str, Any]:
    """Camera fields for event payloads, with the RTSP password masked."""
    return CameraRead.model_validate(camera).model_dump(
        mode="json", exclude={"created_at", "updated_at"}
    )


def audit(camera: Camera, type_: str, message: str, data: dict[str, Any]) -> CameraEvent:
    return CameraEvent(camera_id=camera.id, type=type_, message=message, data=data)


@router.post("", response_model=CameraRead, status_code=status.HTTP_201_CREATED)
async def create_camera(body: CameraCreate, session: SessionDep, settings: SettingsDep) -> Camera:
    """Register an RTSP camera."""
    await session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CREATE_LOCK_KEY})
    count = await session.scalar(select(func.count()).select_from(Camera))
    if count >= settings.max_channels:
        raise HTTPException(
            status.HTTP_409_CONFLICT, f"channel limit reached ({settings.max_channels} cameras)"
        )
    camera = Camera(**body.model_dump())
    session.add(camera)
    await flush_or_conflict(session)
    session.add(audit(camera, "CAMERA_CREATED", f"camera {camera.name!r} registered",
                      snapshot(camera)))
    await session.commit()
    return camera


@router.get("", response_model=list[CameraRead])
async def list_cameras(session: SessionDep) -> Sequence[Camera]:
    return (await session.scalars(select(Camera).order_by(Camera.id))).all()


@router.get("/{camera_id}", response_model=CameraRead)
async def get_camera(camera_id: int, session: SessionDep) -> Camera:
    return await get_camera_or_404(session, camera_id)


@router.patch("/{camera_id}", response_model=CameraRead)
async def update_camera(camera_id: int, body: CameraUpdate, session: SessionDep) -> Camera:
    """Partial update: only the fields present in the body change."""
    camera = await get_camera_or_404(session, camera_id)
    changed = {
        field: value
        for field, value in body.model_dump(exclude_unset=True).items()
        if getattr(camera, field) != value
    }
    if not changed:
        return camera
    before = snapshot(camera)
    for field, value in changed.items():
        setattr(camera, field, value)
    await flush_or_conflict(session)
    after = snapshot(camera)
    diff = {field: {"old": before[field], "new": after[field]} for field in changed}
    session.add(audit(camera, "CAMERA_UPDATED",
                      f"camera {camera.name!r} updated: {', '.join(changed)}", diff))
    await session.commit()
    return camera


@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(camera_id: int, session: SessionDep) -> Response:
    camera = await get_camera_or_404(session, camera_id)
    session.add(audit(camera, "CAMERA_DELETED", f"camera {camera.name!r} deleted",
                      snapshot(camera)))
    await session.delete(camera)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)

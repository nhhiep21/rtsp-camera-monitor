"""Camera registry: CRUD on `cameras` with an audit event for every change, plus the live
stream status and the latest image of each camera."""

from typing import Any

from fastapi import APIRouter, HTTPException, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.deps import SessionDep, SettingsDep, SupervisorDep
from app.models import Camera, CameraEvent, CameraStatus
from app.schemas import CameraCreate, CameraRead, CameraUpdate, StreamStatus
from app.streaming.supervisor import StreamSupervisor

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
        mode="json", exclude={"created_at", "updated_at", "status"}
    )


def audit(camera: Camera, type_: str, message: str, data: dict[str, Any]) -> CameraEvent:
    return CameraEvent(camera_id=camera.id, type=type_, message=message, data=data)


async def load_statuses(
    session: AsyncSession, supervisor: StreamSupervisor | None, camera_ids: list[int]
) -> dict[int, StreamStatus]:
    """Live status from the running workers; the last saved state for the other cameras."""
    statuses: dict[int, StreamStatus] = {}
    if supervisor is not None:
        for camera_id in camera_ids:
            if (live := supervisor.status(camera_id)) is not None:
                statuses[camera_id] = live
    missing = [camera_id for camera_id in camera_ids if camera_id not in statuses]
    if missing:
        rows = await session.scalars(
            select(CameraStatus).where(CameraStatus.camera_id.in_(missing))
        )
        statuses.update({row.camera_id: StreamStatus.model_validate(row) for row in rows})
    return statuses


def present(camera: Camera, camera_status: StreamStatus | None = None) -> CameraRead:
    camera_read = CameraRead.model_validate(camera)
    camera_read.status = camera_status
    return camera_read


async def camera_overview(
    session: AsyncSession, supervisor: StreamSupervisor | None
) -> list[CameraRead]:
    """All cameras with their stream status (GET /api/cameras and the /ws/status feed)."""
    cameras = (await session.scalars(select(Camera).order_by(Camera.id))).all()
    statuses = await load_statuses(session, supervisor, [camera.id for camera in cameras])
    return [present(camera, statuses.get(camera.id)) for camera in cameras]


def reconcile(supervisor: StreamSupervisor | None) -> None:
    """Ask the supervisor to start/restart/stop workers to match the committed change."""
    if supervisor is not None:
        supervisor.request_reconcile()


@router.post("", response_model=CameraRead, status_code=status.HTTP_201_CREATED)
async def create_camera(
    body: CameraCreate, session: SessionDep, settings: SettingsDep, supervisor: SupervisorDep
) -> CameraRead:
    """Register an RTSP camera; its stream starts within moments."""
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
    reconcile(supervisor)
    return present(camera)


@router.get("", response_model=list[CameraRead])
async def list_cameras(session: SessionDep, supervisor: SupervisorDep) -> list[CameraRead]:
    return await camera_overview(session, supervisor)


@router.get("/{camera_id}", response_model=CameraRead)
async def get_camera(camera_id: int, session: SessionDep, supervisor: SupervisorDep) -> CameraRead:
    camera = await get_camera_or_404(session, camera_id)
    statuses = await load_statuses(session, supervisor, [camera_id])
    return present(camera, statuses.get(camera_id))


@router.get("/{camera_id}/status", response_model=StreamStatus | None)
async def get_camera_status(
    camera_id: int, session: SessionDep, supervisor: SupervisorDep
) -> StreamStatus | None:
    """Connection state, FPS, uptime, reconnects and last error; null until first reported."""
    await get_camera_or_404(session, camera_id)
    return (await load_statuses(session, supervisor, [camera_id])).get(camera_id)


@router.get(
    "/{camera_id}/snapshot",
    response_class=Response,
    responses={200: {"content": {"image/jpeg": {}}, "description": "latest image"}},
)
async def get_camera_snapshot(
    camera_id: int, session: SessionDep, supervisor: SupervisorDep
) -> Response:
    """The latest JPEG image of the stream, at the camera's output size."""
    await get_camera_or_404(session, camera_id)
    frame = supervisor.latest_frame(camera_id) if supervisor else None
    if frame is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "no image yet: the stream is not up")
    return Response(
        frame.jpeg,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store",
            "X-Frame-Seq": str(frame.seq),
            "X-Frame-Timestamp": f"{frame.ts:.3f}",
        },
    )


@router.patch("/{camera_id}", response_model=CameraRead)
async def update_camera(
    camera_id: int, body: CameraUpdate, session: SessionDep, supervisor: SupervisorDep
) -> CameraRead:
    """Partial update: only the fields present in the body change."""
    camera = await get_camera_or_404(session, camera_id)
    changed = {
        field: value
        for field, value in body.model_dump(exclude_unset=True).items()
        if getattr(camera, field) != value
    }
    if not changed:
        return present(camera)
    before = snapshot(camera)
    for field, value in changed.items():
        setattr(camera, field, value)
    await flush_or_conflict(session)
    after = snapshot(camera)
    diff = {field: {"old": before[field], "new": after[field]} for field in changed}
    session.add(audit(camera, "CAMERA_UPDATED",
                      f"camera {camera.name!r} updated: {', '.join(changed)}", diff))
    await session.commit()
    reconcile(supervisor)
    return present(camera)


@router.delete("/{camera_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_camera(camera_id: int, session: SessionDep, supervisor: SupervisorDep) -> Response:
    camera = await get_camera_or_404(session, camera_id)
    session.add(audit(camera, "CAMERA_DELETED", f"camera {camera.name!r} deleted",
                      snapshot(camera)))
    await session.delete(camera)
    await session.commit()
    reconcile(supervisor)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

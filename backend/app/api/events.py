"""Event log queries: camera changes (audit), stream state changes and incidents."""

from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.cameras import get_camera_or_404
from app.deps import SessionDep
from app.models import CameraEvent
from app.schemas import EventRead

router = APIRouter(tags=["events"])

Limit = Annotated[int, Query(ge=1, le=1000)]


@router.get("/api/events", response_model=list[EventRead])
async def list_events(
    session: SessionDep, camera_id: int | None = None, limit: Limit = 100
) -> Sequence[CameraEvent]:
    """Newest first. Filtering by camera_id also works for deleted cameras."""
    query = select(CameraEvent).order_by(CameraEvent.ts.desc(), CameraEvent.id.desc()).limit(limit)
    if camera_id is not None:
        query = query.where(CameraEvent.camera_id == camera_id)
    return (await session.scalars(query)).all()


@router.get("/api/cameras/{camera_id}/events", response_model=list[EventRead])
async def list_camera_events(
    camera_id: int, session: SessionDep, limit: Limit = 100
) -> Sequence[CameraEvent]:
    await get_camera_or_404(session, camera_id)
    return await list_events(session, camera_id=camera_id, limit=limit)

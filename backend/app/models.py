"""Database schema.

- cameras:       desired configuration, written by the API
- camera_status: last observed stream state, written by the stream supervisor (day 2)
- camera_events: append-only log; CRUD audit now, stream incidents and reconnects later
"""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, Index, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class StreamState(StrEnum):
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"
    RECONNECTING = "reconnecting"
    STOPPED = "stopped"


class Camera(Base):
    __tablename__ = "cameras"
    __table_args__ = (
        CheckConstraint("fps BETWEEN 1 AND 30", name="fps_range"),
        CheckConstraint("width > 0 AND height > 0", name="resolution_positive"),
    )
    # Fetch server-generated created_at/updated_at with RETURNING: no lazy load under asyncio.
    __mapper_args__ = {"eager_defaults": True}

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    rtsp_url: Mapped[str] = mapped_column(Text)
    width: Mapped[int]  # output resolution of the grid stream
    height: Mapped[int]
    fps: Mapped[int]  # processing rate; each grid tile can ask for less
    enabled: Mapped[bool]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class CameraStatus(Base):
    __tablename__ = "camera_status"
    __table_args__ = (
        CheckConstraint(
            f"state IN ({', '.join(repr(s.value) for s in StreamState)})", name="state_valid"
        ),
    )

    camera_id: Mapped[int] = mapped_column(
        ForeignKey("cameras.id", ondelete="CASCADE"), primary_key=True
    )
    state: Mapped[str] = mapped_column(String(16))
    state_since: Mapped[datetime]
    connected_since: Mapped[datetime | None]  # uptime = now - connected_since
    last_frame_at: Mapped[datetime | None]
    reconnect_count: Mapped[int] = mapped_column(server_default="0")
    last_error: Mapped[str | None] = mapped_column(Text)
    source_info: Mapped[dict[str, Any] | None]  # codec, resolution, fps detected in the stream


class CameraEvent(Base):
    __tablename__ = "camera_events"
    __table_args__ = (Index("ix_camera_events_camera_id_ts", "camera_id", "ts"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    # No foreign key on purpose: the log must outlive a deleted camera.
    camera_id: Mapped[int | None]
    ts: Mapped[datetime] = mapped_column(server_default=func.now(), index=True)
    type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(8), server_default="info")
    message: Mapped[str | None] = mapped_column(Text)
    data: Mapped[dict[str, Any] | None]

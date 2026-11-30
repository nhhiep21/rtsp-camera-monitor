"""API models. Input validation lives here; the database only enforces basic integrity."""

from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

from app.models import StreamState
from app.rtsp_url import mask_password, validate_rtsp_url

Name = Annotated[str, Field(min_length=1, max_length=100)]
RtspUrl = Annotated[str, Field(max_length=2048), AfterValidator(validate_rtsp_url)]
# Output resolution of the grid stream: frames are scaled down to fit this box.
Width = Annotated[int, Field(ge=160, le=1920, multiple_of=2)]
Height = Annotated[int, Field(ge=90, le=1080, multiple_of=2)]
Fps = Annotated[int, Field(ge=1, le=30)]


class CameraCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    rtsp_url: RtspUrl
    width: Width = 640
    height: Height = 360
    fps: Fps = 10
    enabled: bool = True


class CameraUpdate(BaseModel):
    """PATCH body: only the fields that are sent change."""

    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    rtsp_url: RtspUrl | None = None
    width: Width | None = None
    height: Height | None = None
    fps: Fps | None = None
    enabled: bool | None = None

    @model_validator(mode="after")
    def reject_explicit_nulls(self) -> Self:
        nulls = sorted(f for f in self.model_fields_set if getattr(self, f) is None)
        if nulls:
            raise ValueError(f"fields cannot be null: {', '.join(nulls)}")
        return self


class ProcessUsage(BaseModel):
    pid: int
    cpu_percent: float = Field(description="CPU of the ffmpeg process, % of one core")
    rss_bytes: int


class StreamStatus(BaseModel):
    """Live stream state while a worker runs; otherwise the last state saved in the database."""

    model_config = ConfigDict(from_attributes=True)

    state: StreamState
    state_since: datetime
    connected_since: datetime | None = None
    uptime_s: float | None = Field(None, description="seconds connected without interruption")
    last_frame_at: datetime | None = None
    ingest_fps: float | None = Field(None, description="images per second coming out of ffmpeg")
    frames_total: int | None = None
    reconnect_count: int = Field(0, description="times the stream came back after a failure")
    failed_attempts: int | None = Field(None, description="failed attempts since last connected")
    next_retry_at: datetime | None = None
    last_error: str | None = None
    source_info: dict[str, Any] | None = Field(None, description="codec, size, fps of the input")
    process: ProcessUsage | None = None


class CameraRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    rtsp_url: str
    width: int
    height: int
    fps: int
    enabled: bool
    created_at: datetime
    updated_at: datetime
    status: StreamStatus | None = None

    @field_serializer("rtsp_url")
    def hide_password(self, url: str) -> str:
        return mask_password(url)


class HostMetrics(BaseModel):
    cpu_percent: float = Field(description="all cores, 0-100")
    cpu_count: int
    load_average: tuple[float, float, float]
    memory_used_bytes: int
    memory_total_bytes: int


class ContainerMetrics(BaseModel):
    memory_used_bytes: int | None
    memory_limit_bytes: int | None = Field(description="null: no limit")


class BackendMetrics(BaseModel):
    cpu_percent: float = Field(description="API process + all ffmpeg processes, % of one core")
    api_cpu_percent: float = Field(description="the API process alone, % of one core")
    rss_bytes: int
    ffmpeg_processes: int


class GpuMetrics(BaseModel):
    available: bool
    detail: str


class SystemMetrics(BaseModel):
    sampled_at: datetime
    host: HostMetrics
    container: ContainerMetrics
    backend: BackendMetrics
    gpu: GpuMetrics
    channels: dict[str, int] = Field(description="number of cameras per stream state")


class EventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    camera_id: int | None
    ts: datetime
    type: str
    severity: str
    message: str | None
    data: dict[str, Any] | None

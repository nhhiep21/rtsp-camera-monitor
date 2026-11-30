"""API models. Input validation lives here; the database only enforces basic integrity."""

from datetime import datetime
from typing import Annotated, Any, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_serializer, model_validator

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

    @field_serializer("rtsp_url")
    def hide_password(self, url: str) -> str:
        return mask_password(url)


class EventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    camera_id: int | None
    ts: datetime
    type: str
    severity: str
    message: str | None
    data: dict[str, Any] | None

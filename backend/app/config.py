from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration from environment variables (see .env.example)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://cameras:cameras@localhost:5432/cameras"
    max_channels: int = 32
    log_level: str = "INFO"

    # Stream ingest: one ffmpeg process per enabled camera.
    streaming_enabled: bool = True
    ffmpeg_path: str = "ffmpeg"
    jpeg_quality: int = 5  # ffmpeg -q:v of the grid images: 2 (best) .. 31 (smallest)
    rtsp_timeout_s: float = 5.0  # socket I/O timeout inside ffmpeg
    first_frame_timeout_s: float = 15.0  # longest keyframe interval measured: 10.4 s (fall2.mp4)
    stall_timeout_s: float = 5.0  # no image for this long = the stream is down
    kill_timeout_s: float = 2.0  # SIGTERM first, SIGKILL after this long
    backoff_base_s: float = 1.0
    # Worst-case wait after a camera comes back; 30 s cost a median 12 s recovery after a
    # 10 s outage (docs/results), and 32 cameras retrying every <=10 s is no load.
    backoff_max_s: float = 10.0
    # Connected this long = a real recovery: the backoff starts over. Only a stream that keeps
    # dropping sooner keeps backing off (60 s made unrelated incidents inherit long delays).
    stable_after_s: float = 10.0
    start_stagger_s: float = 0.15  # gap between ffmpeg starts when many cameras start at once
    reconcile_interval_s: float = 10.0
    metrics_interval_s: float = 2.0

    # Alerts: a stream down this long opens an incident (shorter blips: event log only).
    alert_after_s: float = 10.0
    alert_webhook_url: str | None = None  # POSTed as JSON when an incident opens or closes


@lru_cache
def get_settings() -> Settings:
    return Settings()

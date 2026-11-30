"""RTSP URL helpers: validation for the API, password masking for responses and logs."""

from urllib.parse import urlsplit, urlunsplit

ALLOWED_SCHEMES = {"rtsp", "rtsps"}


def validate_rtsp_url(url: str) -> str:
    url = url.strip()
    if any(ch.isspace() for ch in url):
        raise ValueError("must not contain whitespace")
    parts = urlsplit(url)
    if parts.scheme not in ALLOWED_SCHEMES:
        raise ValueError("must start with rtsp:// or rtsps://")
    if not parts.hostname:
        raise ValueError("must include a host")
    try:
        parts.port  # noqa: B018 - raises ValueError for a non-numeric or out-of-range port
    except ValueError:
        raise ValueError("invalid port") from None
    return url


def mask_password(url: str) -> str:
    """rtsp://user:secret@host/path -> rtsp://user:***@host/path; other URLs are unchanged."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    host = parts.netloc.rpartition("@")[2]
    return urlunsplit(parts._replace(netloc=f"{parts.username}:***@{host}"))

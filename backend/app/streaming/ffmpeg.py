"""The ffmpeg command line for one camera, and how to read what ffmpeg prints."""

import re
import signal
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from app.config import Settings


@dataclass(frozen=True)
class StreamConfig:
    """The camera settings the decoder process depends on (a change restarts it)."""

    rtsp_url: str
    width: int
    height: int
    fps: int


def build_command(config: StreamConfig, settings: Settings) -> list[str]:
    """RTSP in; `fps` JPEG images per second on stdout, scaled to fit width x height."""
    video_filter = (
        f"fps={config.fps},"
        f"scale={config.width}:{config.height}"
        ":force_original_aspect_ratio=decrease:force_divisible_by=2"
    )
    return [
        settings.ffmpeg_path, "-hide_banner", "-nostdin", "-nostats",
        "-loglevel", "info",  # info: prints the input stream line read by parse_source_info()
        "-rtsp_transport", "tcp",
        "-timeout", str(int(settings.rtsp_timeout_s * 1_000_000)),  # socket I/O timeout, in µs
        "-fflags", "nobuffer", "-flags", "low_delay",
        "-threads", "1",  # parallelism comes from one process per camera, not decoder threads
        "-i", config.rtsp_url,
        "-map", "0:v:0", "-vf", video_filter,
        "-c:v", "mjpeg", "-q:v", str(settings.jpeg_quality),
        "-f", "image2pipe", "pipe:1",
    ]


# Most specific first: ffmpeg often ends with a generic line ("Input/output error",
# "Invalid data found ...") after the line that names the real cause. Checked against
# the messages of FFmpeg 7.1 in the backend image (see docs/AI_LOG.md, entry #3).
FAILURE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("unreachable", re.compile(
        r"Failed to resolve hostname.*|Connection refused|No route to host|Network is unreachable"
    )),
    ("timeout", re.compile(r".*timed out")),
    ("rtsp_error", re.compile(r"Server returned \d{3}.*")),
    ("invalid_data", re.compile(r"Invalid data found when processing input")),
]
LOG_PREFIX = re.compile(r"^\[[^\]]* @ 0x[0-9a-f]+\] ")  # "[tcp @ 0x5bc4b0191f40] "
FINAL_STATS = re.compile(r"^(frame|size)=")  # printed at exit even with -nostats


def describe_failure(stderr_lines: Iterable[str], returncode: int | None) -> str:
    """Short reason for a failed session, e.g. "unreachable: Connection refused"."""
    lines = [LOG_PREFIX.sub("", line) for line in stderr_lines]
    for kind, pattern in FAILURE_PATTERNS:
        for line in reversed(lines):
            if match := pattern.search(line):
                return f"{kind}: {match.group(0)}"
    if returncode is not None and returncode < 0:
        return f"ffmpeg killed by {signal_name(-returncode)}"
    if returncode == 0:  # the source ended the stream, e.g. the RTSP server closed the connection
        return "end of stream (ffmpeg exited normally)"
    messages = [line for line in lines if not FINAL_STATS.match(line)]
    reason = f"ffmpeg exited (code {returncode})"
    return f"{reason}: {messages[-1]}" if messages else reason


def signal_name(number: int) -> str:
    try:
        return signal.Signals(number).name
    except ValueError:
        return f"signal {number}"


INPUT_VIDEO_STREAM = re.compile(
    r"Stream #0:\d+\S*: Video: (?P<codec>\w+).*?(?P<width>\d{2,5})x(?P<height>\d{2,5})"
    r"(?:.*?(?P<fps>\d+(?:\.\d+)?) fps)?"
)


def parse_source_info(line: str) -> dict[str, Any] | None:
    """Codec, size and frame rate from ffmpeg's input stream line, e.g.
    "Stream #0:0: Video: h264 (High), yuv420p(progressive), 1920x1080, 24 fps, 24 tbr".
    The input section comes first in ffmpeg's output, so take the first match only."""
    match = INPUT_VIDEO_STREAM.search(line)
    if match is None:
        return None
    fps = match["fps"]
    return {
        "codec": match["codec"],
        "width": int(match["width"]),
        "height": int(match["height"]),
        "fps": float(fps) if fps else None,
    }

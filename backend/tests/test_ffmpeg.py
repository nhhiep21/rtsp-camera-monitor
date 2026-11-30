import pytest

from app.config import Settings
from app.streaming.ffmpeg import StreamConfig, build_command, describe_failure, parse_source_info

# stderr of FFmpeg 7.1.5 in the backend container (2026-11-30); the last line is often generic.
DNS_FAILURE = [
    "[tcp @ 0x5bc4b0191f40] Failed to resolve hostname no-such-host: "
    "Temporary failure in name resolution",
    "[in#0 @ 0x5bc4b018f000] Error opening input: Input/output error",
    "Error opening input file rtsp://no-such-host:8554/cam01.",
    "Error opening input files: Input/output error",
]
SILENT_SERVER = [  # accepts the TCP connection, never answers
    "[rtsp @ 0x57ed082f22c0] Failed reading RTSP data: Connection timed out",
    "[in#0 @ 0x57ed082f2000] Error opening input: Invalid data found when processing input",
    "Error opening input file rtsp://127.0.0.1:9554/cam01.",
    "Error opening input files: Invalid data found when processing input",
]
UNKNOWN_PATH = [  # MediaMTX answers 400 (not 404) for a path it does not know
    "Error opening input file rtsp://rtsp-sim:8554/does-not-exist.",
    "Error opening input files: Server returned 400 Bad Request",
]
PORT_CLOSED = [
    "Error opening input file rtsp://rtsp-sim:9999/cam01.",
    "Error opening input files: Connection refused",
]
# Last lines when the server closes the connection (`docker compose stop rtsp-sim`, exit code 0)
STATS = "frame=  999 fps= 10 q=5.0 Lsize=   64265KiB time=00:01:40.70 bitrate=5228.0kbits/s"
SERVER_CLOSED = ["      cpb: bitrate max/min/avg: 0/0/200000 buffer size: 0 vbv_delay: N/A", STATS]


@pytest.mark.parametrize(
    ("stderr", "returncode", "reason"),
    [
        (DNS_FAILURE, 1, "unreachable: Failed to resolve hostname no-such-host: "
                         "Temporary failure in name resolution"),
        (SILENT_SERVER, 1, "timeout: Failed reading RTSP data: Connection timed out"),
        (UNKNOWN_PATH, 1, "rtsp_error: Server returned 400 Bad Request"),
        (PORT_CLOSED, 1, "unreachable: Connection refused"),
        (SERVER_CLOSED, 0, "end of stream (ffmpeg exited normally)"),
        (SERVER_CLOSED, -9, "ffmpeg killed by SIGKILL"),
        (["something else", STATS], 1, "ffmpeg exited (code 1): something else"),
        ([], 1, "ffmpeg exited (code 1)"),
    ],
)
def test_describe_failure_finds_the_real_cause(stderr, returncode, reason):
    assert describe_failure(stderr, returncode) == reason


@pytest.mark.parametrize(
    ("line", "info"),
    [
        (
            "  Stream #0:0: Video: h264 (High), yuv420p(progressive), 1920x1080, 24 fps, 24 tbr",
            {"codec": "h264", "width": 1920, "height": 1080, "fps": 24.0},
        ),
        (
            "  Stream #0:0[0x1](und): Video: hevc (Main), yuvj420p(pc), 2560x1440, 29.97 fps",
            {"codec": "hevc", "width": 2560, "height": 1440, "fps": 29.97},
        ),
        (
            "  Stream #0:1: Video: h264, yuv420p, 640x360, 90k tbr, 90k tbn",
            {"codec": "h264", "width": 640, "height": 360, "fps": None},
        ),
        ("Input #0, rtsp, from 'rtsp://rtsp-sim:8554/cam03':", None),
    ],
)
def test_parse_source_info(line, info):
    assert parse_source_info(line) == info


def test_command_reads_rtsp_over_tcp_and_writes_jpeg_to_stdout():
    command = build_command(StreamConfig("rtsp://cam/s", 640, 360, 10), Settings())
    assert command[command.index("-rtsp_transport") + 1] == "tcp"
    assert command[command.index("-timeout") + 1] == "5000000"  # 5 s, in microseconds
    assert command[command.index("-i") + 1] == "rtsp://cam/s"
    assert command[command.index("-vf") + 1].startswith("fps=10,scale=640:360:")
    assert command[-3:] == ["-f", "image2pipe", "pipe:1"]

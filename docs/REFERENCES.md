# References

Every link below was opened on **2026-11-30** (the access date of all entries) and checked for
the statement it is cited for. Versions are the ones this project uses.

## Video and streaming

1. **MediaMTX: On-demand publishing.**
   <https://mediamtx.org/docs/features/on-demand-publishing>. `runOnDemand` with a looping
   ffmpeg command (`-re -stream_loop -1 ... -c copy`): the RTSP simulator `rtsp-sim`.
2. **MediaMTX: Configuration file reference.**
   <https://mediamtx.org/docs/references/configuration-file>. `rtspTransports`, and switching off
   the servers this project does not use (`moq`, `rtmp`, `hls`, `webrtc`, `srt`). The keys were
   also checked against the `mediamtx.yml` shipped with the release below.
3. **MediaMTX v1.21.4 release.** <https://github.com/bluenviron/mediamtx/releases/tag/v1.21.4>.
   The pinned image `bluenviron/mediamtx:1.21.4-ffmpeg`.
4. **FFmpeg Protocols Documentation, "rtsp".** <https://ffmpeg.org/ffmpeg-protocols.html#rtsp>.
   `-rtsp_transport tcp`; `-timeout`, "socket TCP I/O timeout in microseconds" (5 s in the
   ingest command).
5. **FFmpeg Filters Documentation, "fps" and "scale".** <https://ffmpeg.org/ffmpeg-filters.html#fps>,
   <https://ffmpeg.org/ffmpeg-filters.html#scale>. The output rate, and the output size with
   `force_original_aspect_ratio=decrease:force_divisible_by=2`.
6. **FFmpeg Formats Documentation, "image2, image2pipe".**
   <https://ffmpeg.org/ffmpeg-formats.html#image2_002c-image2pipe>. A stream of JPEG images on
   ffmpeg's stdout.
7. **ITU-T Recommendation T.81 (JPEG).** <https://www.w3.org/Graphics/JPEG/itu-t81.pdf>. The SOI
   (`FFD8`) and EOI (`FFD9`) markers that split the image stream (`app/streaming/mjpeg.py`).
8. **Frigate NVR, `CameraWatchdog` in `frigate/video/ffmpeg.py`** (dev branch).
   <https://github.com/blakeblackshear/frigate/blob/dev/frigate/video/ffmpeg.py>. Prior art: one
   ffmpeg process per camera, restarted when no new frame has arrived for 20 s. This project
   uses a 5 s deadline (15 s for the first image).

## Backend

9. **FastAPI: WebSockets.** <https://fastapi.tiangolo.com/advanced/websockets/>.
10. **FastAPI: Lifespan Events.** <https://fastapi.tiangolo.com/advanced/events/>. Starting and
    stopping the stream supervisor, the status writer and the resource monitor.
11. **Starlette: Test Client.** <https://starlette.dev/testclient/>. WebSocket tests; "The
    TestClient is built on httpx2. Plain httpx is still supported, but deprecated".
12. **httpx2 on PyPI.** <https://pypi.org/project/httpx2/>. The HTTP client of the tests.
13. **AnyIO: Creating and managing tasks.** <https://anyio.readthedocs.io/en/stable/tasks.html>.
    Task groups in the WebSocket handlers (they fixed a cancellation error in the tests).
14. **Python: asyncio Subprocesses.** <https://docs.python.org/3/library/asyncio-subprocess.html>.
    Running ffmpeg and reading its stdout and stderr.
15. **SQLAlchemy 2.1: Asynchronous I/O (asyncio).**
    <https://docs.sqlalchemy.org/en/21/orm/extensions/asyncio.html>.
16. **Alembic 1.20: The Importance of Naming Constraints.**
    <https://alembic.sqlalchemy.org/en/latest/naming.html>. The naming convention in `models.py`.
17. **asyncpg documentation.** <https://magicstack.github.io/asyncpg/current/>.
18. **PostgreSQL 17: Explicit Locking, Advisory Locks.**
    <https://www.postgresql.org/docs/17/explicit-locking.html#ADVISORY-LOCKS>. The channel limit
    holds under concurrent requests (a transaction-level advisory lock around the count).
19. **websockets (Python library).** <https://websockets.readthedocs.io/en/stable/>. The viewers
    simulated by `bench.py` and `soak.py`.
20. **uv: Locking requirements.** <https://docs.astral.sh/uv/pip/compile/>. The locked
    `requirements*.txt` (`uv pip compile --exclude-newer`).

## Monitoring

21. **psutil documentation.** <https://psutil.io/>. CPU and memory of the backend and of each
    ffmpeg process.
22. **Linux kernel: Control Group v2.** <https://docs.kernel.org/admin-guide/cgroup-v2.html>.
    `memory.current`, the memory of the backend container.
23. **Linux kernel: DRM client usage stats.** <https://docs.kernel.org/gpu/drm-usage-stats.html>.
    `drm-engine-<keystr>` in `/proc/<pid>/fdinfo`: GPU engine time per process, the basis for
    GPU metrics with hardware decoding (not built).

## Browser

24. **MDN: Connection management in HTTP/1.x.**
    <https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Connection_management_in_HTTP_1.x>.
    Browsers open "6 parallel connections" per host, so a grid of MJPEG `<img>` streams stalls
    past 6 tiles; the grid uses one WebSocket per tile.
25. **MDN: WebSocket.** <https://developer.mozilla.org/en-US/docs/Web/API/WebSocket>.
26. **MDN: Window.createImageBitmap().**
    <https://developer.mozilla.org/en-US/docs/Web/API/Window/createImageBitmap>. Decoding each
    JPEG asynchronously before it is drawn on the tile's canvas.
27. **Chrome DevTools Protocol.** <https://chromedevtools.github.io/devtools-protocol/>. Driving
    headless Chrome to check the UI and take the screenshots.

## Reliability and deployment

28. **Marc Brooker, "Exponential Backoff and Jitter", AWS Architecture Blog, 4 March 2015.**
    <https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/>. "Full Jitter":
    each reconnect waits a random time between 0 and the exponential cap.
29. **Docker: Compose file reference, services.**
    <https://docs.docker.com/reference/compose-file/services/>. `healthcheck`, `init`,
    `extra_hosts`, `depends_on` conditions.

## Material and tools

- Sample videos: `Video_BE.zip`, provided by ORBRO with the assignment (17 clips in
  `b1_streaming/`). Company material, not part of this repository.
- AI assistant: Claude Code with Claude Opus 5.5, see [AI_LOG.md](AI_LOG.md).

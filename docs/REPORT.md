# RTSP Camera Monitor: assignment B1 report

<p class="byline">Nguyen Huu Hiep · December 2026 · setup, run and demo steps: README.md in the
submitted archive</p>

## 1. The task and what makes it hard

B1 asks for a service that registers RTSP cameras, ingests their streams and shows them in a
browser grid, with a frame rate per tile, the state, FPS, latency and uptime of every channel,
CPU / GPU / memory use, automatic reconnection, and a design that scales to 32 channels. Three
things make it harder than it looks. Streams fail in many ways and some are silent: a server
that keeps the TCP connection open but sends nothing, a decoder that hangs; detection cannot
wait for an error. Decoding is the expensive part and grows with resolution × bitrate ×
channels; the provided clips are 1080p at 12–21 Mbit/s, well above usual camera streams.
And viewers want different rates of the same stream, which must not multiply the decoding.

## 2. Architecture

![Architecture](architecture.svg)

A simulator (MediaMTX) loops each sample video as `rtsp://rtsp-sim:8554/camNN`, by stream
copy, on demand. The backend is one FastAPI process: for each enabled camera, a CameraWorker
runs one ffmpeg process that reads RTSP over TCP and writes `fps` JPEG images per second,
scaled to the camera's output size, on its stdout. The worker splits the images, keeps the
newest and watches the stream. Every browser tile has its own WebSocket and receives the images
at its own rate. Cameras are managed through a REST API (and a dialog in the UI); PostgreSQL
holds the configuration, the last state of each stream and an append-only event log.

## 3. Key design decisions

| Decision | Why | Rejected |
|---|---|---|
| One ffmpeg process per camera, supervised by asyncio | a hung decoder can be killed, a thread cannot; uses every core; CPU and memory per channel by PID; mature RTSP client | OpenCV `VideoCapture` or PyAV in threads of one process: a hung or crashing decoder cannot be isolated |
| Watchdog = read deadline from the last complete image: 5 s, 15 s for the first image | catches silent failures too; 15 s covers the 10.4 s keyframe interval measured in fall2.mp4 | waiting for an error or a closed socket |
| State change first, then SIGTERM, SIGKILL after 2 s | a frozen ffmpeg, or one blocked in a network read, ignores SIGTERM (4 of 8 in a pause test) | SIGTERM only |
| Backoff with full jitter, 1 s doubling to 10 s, reset after 10 s connected | no reconnect storm; values tuned by fault injection (a 30 s cap gave a 12 s median recovery) | fixed retry interval |
| Encode once, pace per viewer: images sent as soon as ffmpeg outputs them, slower viewers skip, newest image wins | a viewer costs bandwidth, not decoding; nothing queues; latency 2–4 ms (a per-viewer rhythm added 21–83 ms) | encoding per viewer |
| One WebSocket per tile: 12-byte header + JPEG | MJPEG over HTTP/1.1 stalls past ~6 tiles (connections per host) | MJPEG `<img>` |
| New settings restart that camera's ffmpeg | simple and predictable; its viewers stay connected and get the new stream 2–3 s later | make-before-break (a second ffmpeg takes over once it has an image): no pause, but more states to get right |
| Desired state, observed state, event log; database writes on transitions only, queued | the database never slows a stream; live FPS and latency stay in memory | writes per frame |

The camera's fps is the server's processing budget; a tile's fps is the viewer's bandwidth
budget. Lowering fps after decoding saves encoding and bandwidth but not decoding (P-frames
need the previous frames): that takes sub-streams, keyframe-only or hardware decoding.

## 4. Measurements

Laptop: Intel i7-1165G7 (4 cores, 8 threads), 14.8 GiB RAM, GPUs Intel Iris Xe and NVIDIA
GeForce MX330, Ubuntu 26.04, Docker 29.10, FFmpeg 7.1.5 in the backend image. GPU use is nil:
decoding runs on the CPU and no container has a GPU device. `make bench`: one WebSocket viewer per
camera at 10 fps, 30 s measured after 10 s of warm-up. Latency runs from the image leaving
ffmpeg to its arrival at the viewer (3–10 ms to the screen in Chrome); RTSP transport and
decoding are not included.

![Benchmark](results/bench.svg)

| Profile | Cameras | Images/s per viewer | Latency p50 / p95 | ffmpeg CPU per camera | API process | Host CPU | Container RAM |
|---|---|---|---|---|---|---|---|
| 1080p, 12–21 Mbit/s | 8 | 9.9 | 2 / 4 ms | 34 % | 18 % | 46 % | 633 MiB |
| | 12 | 9.8 | 2 / 6 ms | 38 % | 28 % | 74 % | 879 MiB |
| | **16** | **6.3** | **27 / 116 ms** | 41 % | 28 % | **100 %** | 1244 MiB |
| 640 × 360, 0.8 Mbit/s | 32 | 9.9 | 2 / 4 ms | 5 % | 49 % | 34 % | 1313 MiB |

CPU in % of one core, host CPU in % of all threads. Fault injection with 8 cameras (`make
chaos`): a stopped RTSP server is detected in 0.3 s, a frozen one (TCP still open) in 5.1 s, a
killed decoder in 0.3 s, a hung decoder in 5.3 s; recovery takes a median 2–4 s after the fix
(9.4 s for a hung decoder, detection and kill included). New fps and size restart the
camera's ffmpeg: it streams again after 2.3–2.7 s. A 33-minute soak with 32 channels (one
viewer each; an fps change every 10 minutes, one camera off for 20 s every 30): no unplanned
drop, each fps change streaming again after 1.9–2.1 s, container memory 1512–1540 MiB
(`docs/results/soak.md`); 33 minutes cannot rule out a slow leak, a 12-hour run would.

## 5. Operations and scaling

**Stream drops.** Every failure becomes DISCONNECTED with a reason read from ffmpeg's output
(`unreachable`, `timeout`, `rtsp_error: Server returned 400`); the reconnect loop never gives
up; each drop is an event in PostgreSQL with its reason, and an alert in the web UI.
**Decoder hangs** are caught by the same deadline and killed with SIGKILL; each decoder is its
own process, so a hang never blocks the other cameras or the API. **Memory growth** is bounded
by design: one newest-image slot per camera, viewers skip instead of buffering, the JPEG
splitter drops runaway data, the database gets transitions only; about 40 MiB of container
memory per 360p channel and 80 MiB per 1080p channel.

**From 8 to 80 channels.** *First bottleneck: CPU decoding.* At 30–40 % of a core per 1080p
channel, 80 channels need 24–32 cores. Options: camera sub-streams (5 % per channel, about 4
cores for 80), hardware decoding (NVDEC, Quick Sync / VAAPI), keyframe-only decoding for tiles
at 1 fps, decoding only the channels someone watches. *Second: the single API process* that
sends the images: 49 % of a core for 320 images/s, so 80 cameras at 10 fps would need more than
one core. Several processes or instances can each own part of the cameras (a lease in
PostgreSQL), or H.264 can go straight to the browser over WebRTC with no JPEG on the server.
*Then the network and the browser:* 80 main streams of 12–21 Mbit/s exceed 1 Gbit/s of ingest;
a 640 × 360 tile costs 2.5 Mbit/s at 10 fps (about 90 Mbit/s for a page of 36 tiles), and
headless Chrome, which draws without a GPU, spends 1.9 cores on 32 tiles: pages and lower rates
for overview tiles.

## 6. Limitations and next steps

- No GPU decoding: the UI reports the GPU as not used. The Intel iGPU exposes its video-engine
  load per process (DRM fdinfo), so VAAPI decoding with GPU metrics is the next step.
- One backend process: scaling out by camera ownership is designed above, not built.
- Latency excludes RTSP transport and decoding; a clock-overlay test would measure it end to end.
- Measured on a laptop with a browser and an IDE open; the CPU cost per 1080p channel rises
  with load (29 % at 4 channels, 41 % at 16).
- RTSP passwords are masked in the API and the logs but stored in clear; no authentication.
- New settings restart the camera's ffmpeg, so its tile pauses for 2–3 s; no retention for the
  event log; alerts reach the web UI only (no e-mail or webhook).

<p class="appendix">Outside the two pages: README (setup, run, demo), docs/AI_LOG.md (AI usage),
docs/AI_RETROSPECTIVE.md, docs/REFERENCES.md, raw results in docs/results/.</p>

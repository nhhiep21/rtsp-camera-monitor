# RTSP Camera Monitor

ORBRO backend assignment **B1**: camera management and multi-channel RTSP video monitoring.
Cameras are registered through a REST API; the backend ingests their RTSP streams and serves
them to a web grid with per-tile FPS, per-channel health (connected / disconnected /
reconnecting), FPS, latency and uptime, plus CPU / GPU / memory usage.

> **Status: day 3 of 5.** Done: RTSP camera simulator, camera CRUD API, stream ingest with
> one ffmpeg process per camera, watchdog and automatic reconnect, status and event log,
> CPU/memory metrics, fault injection, and the web grid with per-tile frame rates over
> WebSockets. Next: camera management screen, live reconfiguration, 32 channels and
> benchmarks (day 4). Plan: [docs/PLAN.md](docs/PLAN.md).

![Web grid: 8 cameras, 3 × 3 layout](docs/screenshots/day3-grid-3x3.jpg)

## Architecture

```
videos/*.mp4 ─► rtsp-sim (MediaMTX + ffmpeg, stream copy) ─► rtsp://rtsp-sim:8554/camNN
                                                                   │ RTSP over TCP
backend (FastAPI, asyncio, one process)                            │
 ├─ StreamSupervisor: one CameraWorker per enabled camera ◄────────┘
 │    └─ CameraWorker: ffmpeg (decode → fps → scale → JPEG on stdout), watchdog, backoff
 ├─ StatusWriter: state changes and events → PostgreSQL (queued, never blocks a stream)
 ├─ ResourceMonitor: CPU / memory of host, container, backend and each ffmpeg
 ├─ REST API /api/...  ─────────────────────────────────────────► db (PostgreSQL)
 └─ WebSockets: /ws/cameras/{id}/stream (JPEG at each tile's rate), /ws/status
        │
        ▼
browser: grid of tiles (static HTML/JS served by the backend, no build step)
```

## Requirements

- Docker Engine with the Compose plugin (developed with Docker 29.10.1 / Compose v5.8.1, Ubuntu 26.04)
- Free ports 8000 (backend) and 8554 (RTSP)
- The sample videos of `Video_BE.zip` (company material, not part of this repository)

## Quick start

```bash
# 1. sample videos -> ./videos (or point VIDEO_DIR in .env to another folder)
unzip Video_BE.zip && cp Video_BE/b1_streaming/*.mp4 videos/

# 2. build and start rtsp-sim, db and backend (the backend runs the DB migrations on start)
docker compose up -d --build
docker compose ps                       # db and backend turn "healthy"

# 3. register cameras through the API: their streams start within a second or two
docker compose exec backend python scripts/seed.py --count 4
# then open http://localhost:8000 (the web grid)
curl -s localhost:8000/api/cameras/1/status | python3 -m json.tool
curl -s -o cam01.jpg localhost:8000/api/cameras/1/snapshot      # latest image
curl -s localhost:8000/api/system/metrics | python3 -m json.tool

# 4. optional: look at a simulated camera from the host (or open the URL in VLC)
ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name,width,height \
  rtsp://localhost:8554/cam01
```

Swagger UI: <http://localhost:8000/docs>. Make targets wrap the same commands
(`make up`, `make seed N=8`, `make test`, `make chaos`, `make logs`).

Camera URLs are opened from inside the backend container, so they use the Compose service
name, `rtsp://rtsp-sim:8554/cam01`, not `localhost`.

## How streams are monitored

Each enabled camera gets a `CameraWorker` that runs one ffmpeg process at a time:
RTSP over TCP in, `fps` JPEG images per second out on stdout, scaled to the camera's
`width` × `height`. The worker moves through these states:

```
CONNECTING ─first image─► CONNECTED ─(no image for 5 s | ffmpeg exits)─► DISCONNECTED
                             ▲                                               │ backoff
                             └──── first image ◄──── RECONNECTING ◄──────────┘ 0-10 s
(any state) ─ camera disabled / deleted / shutdown ─► STOPPED
```

- **Watchdog**: the next complete image must arrive within `STALL_TIMEOUT_S` (5 s) of the
  previous one, or within `FIRST_FRAME_TIMEOUT_S` (15 s) of starting ffmpeg. This also catches
  the silent failures: a server that keeps the TCP connection open but sends nothing, or a hung
  ffmpeg. A failed ffmpeg gets SIGTERM, then SIGKILL after 2 s.
- **Reconnect**: exponential backoff with full jitter, 1 s doubling up to 10 s; it starts over
  once a connection has held for 10 s.
- **Status** (`GET /api/cameras/{id}/status`): state, uptime, ingest FPS, reconnect count,
  failed attempts, next retry, last error (e.g. `unreachable: Connection refused`), source
  codec/size/fps, and the ffmpeg process's CPU and memory.
- **Events** (`GET /api/events`): `STREAM_UP` (with time to first image and downtime),
  `STREAM_DOWN` (with the reason), `CONNECT_FAILED` (once per distinct error, not per retry),
  `STREAM_STOPPED`, plus the CRUD audit events.

## Web UI

<http://localhost:8000>: a grid of live tiles (1 × 1 to 6 × 6, with pages), one per enabled
camera. Each tile shows the camera name, its state (Connected, Connecting, Reconnecting,
Disconnected), the images per second coming out of ffmpeg (`in`) and reaching the browser
(`out`), the latency, the uptime, the reconnect count and the CPU of its ffmpeg, plus the
reason and the next retry while the stream is down. A selector sets the frame rate of that
tile only. The header shows the channels per state and the CPU / RAM / GPU usage; the side
panel lists events as they happen, and a stream that drops or comes back raises a toast
(one toast per message, so a server outage reads as one alert, not eight).

- **One WebSocket per tile** (`/ws/cameras/{id}/stream?fps=N`), not MJPEG over HTTP: browsers
  open about 6 HTTP/1.1 connections per host, so a grid of `<img>` streams stalls past 6 tiles.
- **Encoded once, sent many times**: every viewer of a camera shares the JPEG images its
  ffmpeg already produced. An image goes out as soon as ffmpeg produces it; a viewer slower
  than the camera skips images, a viewer that cannot keep up gets the newest image when it is
  ready again (nothing queues up). `{"fps": n}` on the socket changes the rate at once.
- **Latency** = time the image is drawn on the canvas − time it came out of ffmpeg (sent in a
  12-byte header with each image), with the browser's clock corrected from the server time in
  `/ws/status`. Images are decoded with `createImageBitmap`, and only the newest is drawn.
- A hidden tab closes every stream; tiles reconnect on their own.

![All cameras reconnecting while the RTSP server is paused](docs/screenshots/day3-outage-reconnecting.jpg)

Measured with 8 cameras (Python clients, `/ws/cameras/{id}/stream`): two viewers of one camera
at 2 and 10 fps receive 1.99 and 9.95 images per second while that camera's ffmpeg CPU stays
the same; 8 viewers at 10 fps receive 9.8–10 fps each with a latency of 2–4 ms (p50) and at
most 10 ms (p95), for about 15 % of a core in the backend process. In headless Chrome the
tiles show 3–10 ms from ffmpeg to the screen.

## REST API

| Method | Path | Description |
|---|---|---|
| POST | `/api/cameras` | register `{name, rtsp_url, width=640, height=360, fps=10, enabled=true}` |
| GET | `/api/cameras` | list cameras with their stream status |
| GET | `/api/cameras/{id}` | one camera with its stream status |
| PATCH | `/api/cameras/{id}` | change some fields; a new URL, size or fps restarts its ffmpeg |
| DELETE | `/api/cameras/{id}` | delete (its event history is kept) |
| GET | `/api/cameras/{id}/status` | stream status only |
| GET | `/api/cameras/{id}/snapshot` | latest JPEG image |
| GET | `/api/events?camera_id=&limit=` | event log, newest first |
| GET | `/api/cameras/{id}/events` | events of one camera |
| GET | `/api/system/metrics` | CPU and memory of the host, the container, the backend and ffmpeg |
| GET | `/api/health` | readiness: API and database |
| WS | `/ws/cameras/{id}/stream?fps=N` | binary: 12-byte header (seq `uint32`, timestamp ms `float64`, little-endian) + JPEG; send `{"fps": n}` to change the rate; closed with 4404 for an unknown camera |
| WS | `/ws/status` | JSON: `{"type": "status", "cameras": [...], "system": {...}, "server_time": ms}` every second, `{"type": "event", "event": {...}}` as events happen |

Validation: `rtsp://` or `rtsps://` URL with a host; `fps` 1–30; `width` 160–1920 and
`height` 90–1080, even numbers (output size of the grid stream); unknown fields are rejected
(422). A duplicate name or more than `MAX_CHANNELS` cameras returns 409. Passwords in RTSP
URLs are masked (`rtsp://user:***@host/...`) in every response and event.

## Configuration

Environment variables, all optional (put them in `.env`, see `.env.example`):

| Variable | Default | Meaning |
|---|---|---|
| `VIDEO_DIR` | `./videos` | host folder with the sample videos |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | `cameras` | database credentials |
| `BACKEND_PORT` | `8000` | host port of the backend |
| `MAX_CHANNELS` | `32` | maximum number of registered cameras |
| `STALL_TIMEOUT_S` | `5` | no image for this long = the stream is down |
| `FIRST_FRAME_TIMEOUT_S` | `15` | first image after (re)connecting (fall2.mp4: keyframe every 10.4 s) |
| `RTSP_TIMEOUT_S` | `5` | socket I/O timeout inside ffmpeg |
| `BACKOFF_MAX_S` / `STABLE_AFTER_S` | `10` / `10` | reconnect backoff cap; reset after this long connected |
| `JPEG_QUALITY` | `5` | grid images, 2 (best) to 31 (smallest) |
| `LOG_LEVEL` | `INFO` | backend log level |

## Fault injection

`make chaos` (or `python3 scripts/chaos.py [stop pause kill freeze bad-url]`) breaks the
streams on purpose and measures how long the backend takes to notice and to recover. Result
with 8 cameras ([docs/results/chaos.md](docs/results/chaos.md); earlier tuning runs next to it):

| Scenario | Detected after | Recovered after (median / max) |
|---|---|---|
| `docker compose stop rtsp-sim` (server down) | 0.4 s | 4.1 / 11.7 s after restart |
| `docker compose pause rtsp-sim` (TCP open, no data) | 5.2 s | 2.1 / 15.6 s after unpause |
| `kill -KILL` one ffmpeg (decoder crash) | 0.2 s | 2.5 s |
| `kill -STOP` one ffmpeg (decoder hang) | 5.3 s | 9.4 s |
| wrong RTSP path | 0.2 s | stays down: `Server returned 400 Bad Request`, one event |

The slowest recoveries belong to cam03: fall2.mp4 has a keyframe only every 10.4 s, and a
decoder needs a keyframe to produce its first image.

## Tests

```bash
docker compose exec backend pytest                    # 69 tests, about 20 s
docker compose exec backend ruff check --no-cache .
```

Unit tests (JPEG splitter, backoff, ffmpeg command and error parsing with real FFmpeg output,
per-viewer pacing), worker tests with real ffmpeg processes (test pattern source, process
exit, frozen process, no image), supervisor tests, API tests against PostgreSQL (migrated
with Alembic) and end-to-end WebSocket tests.

## Project layout

```
docker-compose.yml         rtsp-sim, db, backend
rtsp-sim/mediamtx.yml      simulator config, generated by scripts/gen_mediamtx.py
scripts/                   gen_mediamtx.py (simulator config), chaos.py (fault injection)
backend/
  Dockerfile               Python 3.13 + ffmpeg; runs `alembic upgrade head`, then uvicorn
  requirements*.in/.txt    top-level dependencies / locked versions
  alembic/                 database migrations
  app/
    main.py                app factory; lifespan starts/stops supervisor, writer, monitor
    config.py              settings from environment variables
    models.py              cameras, camera_status, camera_events
    schemas.py             request / response models
    metrics.py             ResourceMonitor (psutil, cgroup)
    streaming/             supervisor, worker, writer, viewer pacing, ffmpeg command,
                           JPEG splitter, backoff
    api/                   cameras, events, system, health routers; live.py (WebSockets)
    static/                web UI: index.html, app.js, style.css
  scripts/seed.py          registers N simulated cameras through the API
  tests/
docs/                      plan, AI usage log, results, screenshots
```

## Troubleshooting

- `permission denied while trying to connect to the docker API`: add your user to the `docker`
  group (`sudo usermod -aG docker $USER`), then log out and back in.
- Port 8000 or 8554 is taken: set `BACKEND_PORT` in `.env`; for 8554 change the host side of
  the `rtsp-sim` port mapping.
- A camera stays `reconnecting` with `rtsp_error: Server returned 400 Bad Request`: the path
  does not exist in `rtsp-sim/mediamtx.yml`, or its video is missing from `VIDEO_DIR`
  (`docker compose logs rtsp-sim`).
- cam03 needs about 10 s to connect: see Fault injection above.
- Start from an empty database: `docker compose down -v` (deletes the volume).

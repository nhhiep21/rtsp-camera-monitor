# RTSP Camera Monitor

ORBRO backend assignment **B1**: camera management and multi-channel RTSP video monitoring.
Cameras are registered through a REST API; the backend ingests their RTSP streams and serves
them to a web grid with per-tile FPS, per-channel health (connected / disconnected /
reconnecting), FPS, latency and uptime, plus CPU / GPU / memory usage.

> **Status: day 2 of 5.** Done: RTSP camera simulator, camera CRUD API, stream ingest with
> one ffmpeg process per camera, watchdog and automatic reconnect, status and event log,
> CPU/memory metrics, fault-injection script. Next: WebSocket streaming and the web grid
> (day 3). Plan: [docs/PLAN.md](docs/PLAN.md).

## Architecture

```
videos/*.mp4 ─► rtsp-sim (MediaMTX + ffmpeg, stream copy) ─► rtsp://rtsp-sim:8554/camNN
                                                                   │ RTSP over TCP
backend (FastAPI, asyncio, one process)                            │
 ├─ StreamSupervisor: one CameraWorker per enabled camera ◄────────┘
 │    └─ CameraWorker: ffmpeg (decode → fps → scale → JPEG on stdout), watchdog, backoff
 ├─ StatusWriter: state changes and events → PostgreSQL (queued, never blocks a stream)
 ├─ ResourceMonitor: CPU / memory of host, container, backend and each ffmpeg
 └─ REST API /api/...  ─────────────────────────────────────────► db (PostgreSQL)
    day 3: WebSocket frames ─► web grid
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
docker compose exec backend pytest                    # 60 tests, about 10 s
docker compose exec backend ruff check --no-cache .
```

Unit tests (JPEG splitter, backoff, ffmpeg command and error parsing with real FFmpeg output),
worker tests with real ffmpeg processes (test pattern source, process exit, frozen process,
no image), supervisor tests and API tests against PostgreSQL (migrated with Alembic).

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
    streaming/             supervisor, worker, writer, ffmpeg command, JPEG splitter, backoff
    api/                   cameras, events, system, health routers
  scripts/seed.py          registers N simulated cameras through the API
  tests/
docs/                      plan, AI usage log, results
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

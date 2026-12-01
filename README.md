# RTSP Camera Monitor

Backend assignment **B1**: camera management and multi-channel RTSP video monitoring.
Cameras are registered through a REST API; the backend ingests their RTSP streams and serves
them to a web grid with per-tile FPS, per-channel health (connected / disconnected /
reconnecting), FPS, latency and uptime, plus CPU / GPU / memory usage.

> **Status.** Done: RTSP camera simulator, camera CRUD API and management screen, stream
> ingest with one ffmpeg process per camera, watchdog and automatic reconnect, settings
> applied live without interruption, incidents with webhook alerts, the web grid with
> per-tile frame rates over WebSockets, 32 channels, benchmarks, fault injection, report.
> Checked from a fresh copy of the project: build, start, 4 cameras connected, 78 tests passing.

![Web grid: 8 cameras, 3 × 3 layout](docs/screenshots/grid-3x3.jpg)

## Documents

| | |
|---|---|
| Report (2 pages) | [docs/REPORT.pdf](docs/REPORT.pdf), source [docs/REPORT.md](docs/REPORT.md) |
| Commands and test cases | [docs/RUNBOOK.md](docs/RUNBOOK.md): build, start, stop, reset; every camera case, success and failure |
| Demo | [docs/DEMO.md](docs/DEMO.md) (video script), [docs/screenshots/](docs/screenshots/) |
| Measurements | [docs/results/](docs/results/): fault injection, benchmarks, soak test |
| AI usage | [docs/AI_LOG.md](docs/AI_LOG.md) (log), [docs/AI_RETROSPECTIVE.md](docs/AI_RETROSPECTIVE.md) |
| References | [docs/REFERENCES.md](docs/REFERENCES.md) |

## Architecture

![Architecture](docs/architecture.svg)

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
- The sample videos of `Video_BE.zip` (company material, not included)

## Quick start

```bash
# 1. sample videos -> ./videos (or point VIDEO_DIR in .env to another folder)
unzip Video_BE.zip && cp Video_BE/b1_streaming/*.mp4 videos/

# 2. build and start rtsp-sim, db and backend (the backend runs the DB migrations on start)
docker compose up -d --build --wait     # returns once db and backend are "healthy"
```

3. Register the cameras through the API; their streams start within a second or two.
Choose one:

```bash
# a) 4 cameras on the original 1080p videos
docker compose exec backend python scripts/seed.py --count 4

# b) all 32 channels, on 640x360 sub-streams of the videos (made once, about 1.5 min)
make substreams
docker compose exec backend python scripts/seed.py --count 32 --suffix _sub
```

`make up32` runs step 2 and option b in one command. To grow from option a to 32 channels
later: `make substreams`, then `seed.py --start 5 --count 28 --suffix _sub`.

4. Open <http://localhost:8000> (the web grid), and check through the API:

```bash
curl -s localhost:8000/api/cameras/1/status | python3 -m json.tool
curl -s -o cam01.jpg localhost:8000/api/cameras/1/snapshot      # latest image
curl -s localhost:8000/api/system/metrics | python3 -m json.tool
# optional: look at a simulated camera from the host (or open the URL in VLC)
ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name,width,height \
  rtsp://localhost:8554/cam01
```

Why 32 channels use sub-streams: the original videos are 1080p at 12–21 Mbit/s, and a laptop
with 4 cores decodes about 12 of them in real time (16 saturate it, see Benchmarks); 32 of
them would need about 10–13 cores at the measured 30–40 % of a core each. IP cameras offer a
low-resolution second stream for multi-camera grids; `make substreams` makes such a copy of
every video (`camNN_sub` in rtsp-sim), and 32 of those stream at 10 fps on the same laptop
with a third of its CPU.

![32 cameras in the 6 × 6 layout](docs/screenshots/grid-32-channels.jpg)

Swagger UI: <http://localhost:8000/docs>. Make targets wrap the same commands
(`make up`, `make up32`, `make seed N=8`, `make seed N=32 SUFFIX=_sub`, `make test`,
`make chaos`, `make logs`).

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
  `STREAM_STOPPED`, `CONFIG_APPLIED`, `INCIDENT_OPENED` / `INCIDENT_RESOLVED`, plus the CRUD
  audit events.
- **New settings without interruption** (make-before-break): a PATCH of the URL, size or fps
  starts a second ffmpeg next to the running one; viewers move to it as soon as its first image
  is out, then the old one stops. The stream stays connected and keeps its uptime;
  `CONFIG_APPLIED` records how long it took. Settings that never produce an image are applied
  after the first-frame timeout anyway, with a warning, so the error shows.
- **Incidents and alerts**: a camera down for `ALERT_AFTER_S` (10 s) opens an incident,
  its recovery closes it; shorter blips stay in the event log only. Both are POSTed as JSON to
  `ALERT_WEBHOOK_URL` when set (try it with `python3 scripts/alert_sink.py` and
  `ALERT_WEBHOOK_URL=http://host.docker.internal:9099/alerts docker compose up -d`).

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
- **Full screen** for one camera: the ⛶ button next to the tile's frame-rate selector, or a
  double-click on the image; the same button, a double-click or Esc returns to the grid. Where
  the browser does not allow it (iPhone, an iframe), the tile covers the window instead. The
  picture is the camera's output size, so a camera watched in full screen deserves a larger one
  (Cameras dialog): at 1920 × 1080 its ffmpeg took 14 % of a core here, against 5 % at 640 × 360.
- **Cameras** (header button): a table to add, edit (name, URL, size, fps, on/off) and delete
  cameras through the REST API. A password in an RTSP URL is never shown or sent back: the field
  stays empty unless a new URL is typed.

![Camera management](docs/screenshots/camera-management.jpg)

![All cameras reconnecting while the RTSP server is paused](docs/screenshots/outage-reconnecting.jpg)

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
| `ALERT_AFTER_S` | `10` | a stream down this long opens an incident |
| `ALERT_WEBHOOK_URL` | – | POSTed as JSON when an incident opens or closes |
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
| new fps and size while streaming (`make chaos` → `reconfig`) | – | live after 2.6 s and 2.9 s (there and back), always connected |

The slowest recoveries belong to cam03: fall2.mp4 has a keyframe only every 10.4 s, and a
decoder needs a keyframe to produce its first image. `bad-url` registers a test camera for
about 15 s, so it is skipped when all `MAX_CHANNELS` cameras are in use.

### Every state by hand

One camera at a time, the others keep streaming. Follow its state changes and their reasons
in a second terminal:

```bash
docker compose logs -f --tail 0 backend | grep 'camera=2 '
```

Then run these blocks one at a time (camera 2 here; any id from `GET /api/cameras` works):

```bash
API=localhost:8000/api/cameras/2
cam_patch() { curl -s -o /dev/null -w '%{http_code}\n' -X PATCH $API -H 'Content-Type: application/json' -d "$1"; }

# STOPPED, then CONNECTING -> CONNECTED in 1-2 s
cam_patch '{"enabled": false}'
cam_patch '{"enabled": true}'

# CONNECTED -> DISCONNECTED -> RECONNECTING -> CONNECTED: a crashed decoder
# (kill -STOP instead: a hung one, caught by the watchdog after 5 s)
PID=$(curl -s $API/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["process"]["pid"])')
docker compose exec -T backend kill -KILL "$PID"

# DISCONNECTED <-> RECONNECTING with backoff, and an incident after 10 s: a wrong path.
# Disabled first, so that it applies at once (a running camera keeps its old stream for up
# to 15 s: make-before-break). The URL is read first; seeded cameras have no password.
URL=$(curl -s $API | python3 -c 'import json,sys; print(json.load(sys.stdin)["rtsp_url"])')
cam_patch '{"enabled": false}'
cam_patch '{"enabled": true, "rtsp_url": "rtsp://rtsp-sim:8554/no-such-path"}'
# 15 s later, the right URL back: CONNECTED, and the incident is resolved
cam_patch "{\"rtsp_url\": \"$URL\"}"

# what was recorded, newest first
curl -s "$API/events?limit=12" | python3 -c 'import json,sys; [print(e["ts"][11:19], e["type"], e["message"]) for e in json.load(sys.stdin)]'
```

The web UI shows the same: the tile's state and error (a disabled camera leaves the grid), a
toast when the incident opens, and the event list. Every camera at once: stop or pause
`rtsp-sim` as in the table above.

## Benchmarks

`make bench PROFILE=main CHANNELS=4,8,12,16` and `make bench PROFILE=sub CHANNELS=8,16,24,32`
(`backend/scripts/bench.py`, run with the backend image in the Compose network): N cameras,
one WebSocket viewer per camera at 10 fps, 10 s warm-up, 30 s measured. Laptop: Intel
i7-1165G7 (4 cores, 8 threads), 14.8 GiB RAM, GPUs Intel Iris Xe and NVIDIA GeForce MX330 (not
used: software decoding, no GPU device in the containers), Ubuntu 26.04, Docker 29.10.

| Profile | N | ingest fps min | delivered fps avg | latency p50 / p95 | ffmpeg CPU per channel | API process CPU | host CPU | container RAM |
|---|---|---|---|---|---|---|---|---|
| 1080p, 12–21 Mbit/s | 4 | 10.0 | 10.0 | 2 / 2 ms | 29 % | 7 % | 22 % | 404 MiB |
| | 8 | 10.0 | 9.9 | 2 / 4 ms | 34 % | 18 % | 46 % | 633 MiB |
| | 12 | 9.9 | 9.8 | 2 / 6 ms | 38 % | 28 % | 74 % | 879 MiB |
| | **16** | **7.5** | **6.3** | **27 / 116 ms** | 41 % | 28 % | **100 %** | 1244 MiB |
| 640×360, 0.8 Mbit/s | 8 | 10.0 | 10.0 | 3 / 6 ms | 8 % | 23 % | 19 % | 390 MiB |
| | 16 | 10.0 | 10.0 | 1 / 4 ms | 5 % | 27 % | 21 % | 704 MiB |
| | 24 | 10.0 | 9.9 | 1 / 3 ms | 4 % | 34 % | 24 % | 1013 MiB |
| | 32 | 10.0 | 9.9 | 2 / 4 ms | 5 % | 49 % | 34 % | 1313 MiB |

CPU in % of one core, except host CPU (% of all 8 threads). The first limit is CPU decoding:
16 channels of the original 1080p videos saturate the laptop, and the delivery then degrades
(fewer images, more latency) without errors or reconnects. Next comes the single API process
that sends the images (49 % of a core for 320 images/s at 32 channels). Full tables and CSVs:
[docs/results/](docs/results/).

## Tests

```bash
docker compose exec backend pytest                    # 78 tests, about 40 s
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
scripts/                   gen_mediamtx.py (simulator config), make_substreams.sh,
                           chaos.py (fault injection), alert_sink.py (webhook receiver),
                           plot_results.py (report chart), build_report.py (report PDF),
                           analyze_soak.py (soak run summary)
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
  scripts/                 seed.py (register cameras), bench.py (benchmark), soak.py (hours-long run)
  tests/
docs/                      report, runbook (commands, test cases), demo script, AI usage log
                           and retrospective, references, results, screenshots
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

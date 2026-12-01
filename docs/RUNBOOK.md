# Runbook: commands and test cases

Every Docker command needed to build, start, stop and reset the stack, and every test case for
the cameras, success and failure, with the result it gave. The whole runbook was run top to
bottom, as written, from a fresh copy of the project with an empty database (Ubuntu 26.04,
Docker 29.10.1, Compose v5.8.1); it takes about 6 minutes. The tables give what that run
printed; times vary by a second or two between runs.

Run the commands from the project folder, in one terminal unless a block says "second
terminal": later blocks reuse the variables and functions of earlier ones. The backend is at
`localhost:8000`; inside the stack the simulated cameras are `rtsp://rtsp-sim:8554/camNN`.

| Section | Test cases |
|---|---|
| [1. Build, start, stop](#1-build-start-stop) | first start, stop and start again, restart, settings, rebuild, shells |
| [2. Camera API](#2-camera-api) | A1–A8 success, E1–E14 rejected requests |
| [3. Live images](#3-live-images) | W1–W5 WebSocket streams and status feed |
| [4. Stream states and failures](#4-stream-states-and-failures) | S1–S16 every state, every kind of failure, recovery, alerts |
| [5. Web UI](#5-web-ui) | U1–U6 checks by hand in the browser |
| [6. Automated tests and tools](#6-automated-tests-and-tools) | pytest, ruff, fault injection, benchmark, soak |
| [7. Remove everything](#7-remove-everything) | containers, database, image |

## 1. Build, start, stop

Before the first start: Docker with the Compose plugin, ports 8000 and 8554 free, and the 17
sample videos in `videos/` (README, Quick start, step 1).

```bash
docker --version && docker compose version
ss -ltn | grep -E ':(8000|8554) ' || echo "ports 8000 and 8554 are free"
ls videos/*.mp4 | wc -l
```

Build and start. The backend applies the database migrations (Alembic) when it starts.
Expected: three services up, `db` and `backend` healthy, `{"status":"ok","database":"ok"}`.

```bash
docker compose build                 # the backend image; rtsp-sim and db use published images
docker compose up -d --wait          # start the three services, return once db and backend are healthy
docker compose ps --format '{{.Service}}: {{.Status}}'
curl -s localhost:8000/api/health; echo
```

Register cameras: four on the original videos (for 32 channels see README, Quick start, option
b, or `make up32`). Expected: `created cam01 id=1` to `cam04 id=4`, all four `connected` (cam03
needs about 10 s: its video has a keyframe every 10.4 s), one ffmpeg per camera, and H.264
1920 × 1080 from the simulator.

```bash
docker compose exec backend python scripts/seed.py --count 4
sleep 12
curl -s localhost:8000/api/cameras | python3 -c 'import json,sys; [print(c["id"], c["name"], c["rtsp_url"], c["status"]["state"]) for c in json.load(sys.stdin)]'
docker compose top backend | grep -c 'ffmpeg -hide_banner'
docker compose exec backend ffprobe -v error -rtsp_transport tcp -show_entries stream=codec_name,width,height -of csv=p=0 rtsp://rtsp-sim:8554/cam01
docker compose logs --tail 3 backend
docker compose logs --tail 3 rtsp-sim
```

`docker compose logs -f backend` follows the log (Ctrl+C to stop following).

Stop and start again: `stop` keeps the containers and the database, so the cameras come back by
themselves after `start`. Expected: `backend: Exited (143)` after the stop (uvicorn shuts down
cleanly, then exits with the status of the SIGTERM it received: 128 + 15), `db` and `rtsp-sim`
`Exited (0)`; after `start`, four times `connected`.

```bash
docker compose stop
docker compose ps -a --format '{{.Service}}: {{.Status}}'
docker compose start
until curl -sf localhost:8000/api/health > /dev/null; do sleep 1; done
sleep 12
curl -s localhost:8000/api/cameras | python3 -c 'import json,sys; print([c["status"]["state"] for c in json.load(sys.stdin)])'
docker compose restart backend       # one service only
until curl -sf localhost:8000/api/health > /dev/null; do sleep 1; done; echo "backend is back"
sleep 12
```

Settings come from `.env` (copy `.env.example`; all optional) or from the shell. Changing one
recreates the container: `LOG_LEVEL=DEBUG docker compose up -d backend`, and
`docker compose up -d backend` goes back to the defaults (test case E14 does this with
`MAX_CHANNELS`). After a code change: `docker compose up -d --build backend`.

Inside the containers: `docker compose exec backend bash` opens a shell (`exit` to leave), and
the database answers SQL. Expected: the four cameras, and the state each one saved last.

```bash
docker compose exec db psql -U cameras -d cameras -c 'SELECT id, name, fps, enabled FROM cameras ORDER BY id'
docker compose exec db psql -U cameras -d cameras -c 'SELECT camera_id, state, reconnect_count FROM camera_status ORDER BY camera_id'
```

Make targets wrap the same commands: `make up`, `make up32`, `make seed N=8`, `make ps`,
`make logs`, `make down`, `make test`, `make lint`, `make chaos`, `make bench`.

## 2. Camera API

| ID | Request | Result |
|---|---|---|
| A1 | Register `lab` on cam05 | 201, with the defaults: 640 × 360, 10 fps, enabled |
| A2 | List the cameras | 200, each camera with its stream status |
| A3, A4 | One camera; its stream status | 200; `connected`, about 10 images/s in, source H.264 1280 × 720 at 59.94 fps, the pid of its ffmpeg |
| A5 | Latest image | 200 `image/jpeg`, 640 × 360, about 34 KB |
| A6 | Rename, and back | 200 |
| A7 | URL with a password | 200; the response shows `rtsp://viewer:***@rtsp-sim:8554/cam05`; `CONFIG_APPLIED` "new settings live after 1.6 s, without interruption" |
| A8 | Events, all events, metrics | Newest first; 200; `{'connected': 5}`, five ffmpeg processes |
| E1 | `http://` URL | 422 `must start with rtsp:// or rtsps://` |
| E2 | No host: `rtsp:///cam06` | 422 `must include a host` |
| E3 | Port 99999 | 422 `invalid port` |
| E4 | A space in the URL | 422 `must not contain whitespace` |
| E5 | fps 31 | 422 `Input should be less than or equal to 30` |
| E6 | Width 641 | 422 `Input should be a multiple of 2` |
| E7 | Width 3840 | 422 `Input should be less than or equal to 1920` |
| E8 | Unknown field `resolution` | 422 `Extra inputs are not permitted` |
| E9 | No name | 422 `Field required` |
| E10 | Broken JSON | 422 `JSON decode error` |
| E11 | `{"fps": null}` in a PATCH | 422 `fields cannot be null: fps` |
| E12 | A name already taken, on create or rename | 409 `camera name already exists` |
| E13 | Camera 999: GET, PATCH, DELETE, status, snapshot, events | 404 `camera 999 not found` |
| E14 | A camera over `MAX_CHANNELS` | 409 `channel limit reached (5 cameras)` |

After E1–E13 the list still has 5 cameras: nothing rejected is stored.

```bash
CAMS=localhost:8000/api/cameras
CT='Content-Type: application/json'
```

```bash
# A1
curl -s -X POST $CAMS -H "$CT" -d '{"name": "lab", "rtsp_url": "rtsp://rtsp-sim:8554/cam05"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
LAB=$(curl -s $CAMS | python3 -c 'import json,sys; print(next(c["id"] for c in json.load(sys.stdin) if c["name"] == "lab"))'); echo "lab is camera $LAB"
sleep 3

# A2
curl -s $CAMS -w '\nHTTP %{http_code}\n' | tail -1

# A3, A4
curl -s $CAMS/$LAB -o /dev/null -w 'HTTP %{http_code}\n'
curl -s $CAMS/$LAB/status | python3 -c 'import json,sys; s=json.load(sys.stdin); print(s["state"], s["ingest_fps"], "fps in, source", s["source_info"], "| ffmpeg pid", s["process"]["pid"])'

# A5
curl -s $CAMS/$LAB/snapshot -o /dev/null -w 'HTTP %{http_code} %{content_type} %{size_download} bytes\n'
curl -s $CAMS/$LAB/snapshot | file -

# A6
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"name": "lab-1"}' -o /dev/null -w 'HTTP %{http_code}\n'
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"name": "lab"}' -o /dev/null -w 'HTTP %{http_code}\n'

# A7 (the simulator accepts any credentials), then the URL without them
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"rtsp_url": "rtsp://viewer:secret@rtsp-sim:8554/cam05"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["rtsp_url"])'
sleep 4
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"rtsp_url": "rtsp://rtsp-sim:8554/cam05"}' -o /dev/null -w 'HTTP %{http_code}\n'
sleep 4

# A8
curl -s "$CAMS/$LAB/events?limit=4" | python3 -c 'import json,sys; [print(e["ts"][11:19], e["type"], "-", e["message"]) for e in json.load(sys.stdin)]'
curl -s "localhost:8000/api/events?limit=2" -o /dev/null -w 'HTTP %{http_code}\n'
curl -s localhost:8000/api/system/metrics | python3 -c 'import json,sys; m=json.load(sys.stdin); print(m["channels"], "| host CPU", m["host"]["cpu_percent"], "% | ffmpeg processes", m["backend"]["ffmpeg_processes"])'
```

```bash
# E1 to E4: the URL
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e1", "rtsp_url": "http://rtsp-sim:8554/cam06"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e2", "rtsp_url": "rtsp:///cam06"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e3", "rtsp_url": "rtsp://rtsp-sim:99999/cam06"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e4", "rtsp_url": "rtsp://rtsp-sim:8554/cam 06"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
# E5 to E7: fps and size
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e5", "rtsp_url": "rtsp://rtsp-sim:8554/cam06", "fps": 31}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e6", "rtsp_url": "rtsp://rtsp-sim:8554/cam06", "width": 641}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e7", "rtsp_url": "rtsp://rtsp-sim:8554/cam06", "width": 3840}' -w '\nHTTP %{http_code}\n' | cut -c1-150
# E8 to E11: the body
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e8", "rtsp_url": "rtsp://rtsp-sim:8554/cam06", "resolution": "1080p"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"rtsp_url": "rtsp://rtsp-sim:8554/cam06"}' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e10", ' -w '\nHTTP %{http_code}\n' | cut -c1-150
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"fps": null}' -w '\nHTTP %{http_code}\n' | cut -c1-150
# E12: a name already taken
curl -s -X POST $CAMS -H "$CT" -d '{"name": "cam01", "rtsp_url": "rtsp://rtsp-sim:8554/cam06"}' -w '\nHTTP %{http_code}\n'
curl -s -X PATCH $CAMS/$LAB -H "$CT" -d '{"name": "cam01"}' -w '\nHTTP %{http_code}\n'
# E13: a camera that does not exist
curl -s $CAMS/999 -w '\nHTTP %{http_code}\n'
curl -s -X PATCH $CAMS/999 -H "$CT" -d '{"fps": 5}' -o /dev/null -w 'PATCH -> HTTP %{http_code}\n'
curl -s -X DELETE $CAMS/999 -o /dev/null -w 'DELETE -> HTTP %{http_code}\n'
curl -s $CAMS/999/status -o /dev/null -w 'status -> HTTP %{http_code}\n'
curl -s $CAMS/999/snapshot -o /dev/null -w 'snapshot -> HTTP %{http_code}\n'
curl -s $CAMS/999/events -o /dev/null -w 'events -> HTTP %{http_code}\n'
curl -s $CAMS | python3 -c 'import json,sys; print(len(json.load(sys.stdin)), "cameras: nothing was added")'
```

E14, the channel limit (`MAX_CHANNELS`, 32 by default): with the limit set to the 5 cameras
already registered, a sixth is refused. Changing the setting recreates the backend container,
so the streams restart.

```bash
MAX_CHANNELS=5 docker compose up -d --wait backend
curl -s -X POST $CAMS -H "$CT" -d '{"name": "e14", "rtsp_url": "rtsp://rtsp-sim:8554/cam06"}' -w '\nHTTP %{http_code}\n'
docker compose up -d --wait backend    # back to the default of 32
```

## 3. Live images

A WebSocket per viewer: binary messages of a 12-byte header (sequence number `uint32`, capture
time in ms `float64`, little-endian) and a JPEG. The client below runs in the backend
container, which has the `websockets` package.

| ID | Case | Result |
|---|---|---|
| W1 | `?fps=10`, the camera's rate | About 10 images/s, JPEG of about 30 KB, 2 ms old |
| W2 | `?fps=2`, a slower viewer | About 2 images/s from the same camera |
| W3 | `{"fps": 5}` sent on an open stream | About 5 images/s, without reconnecting |
| W4 | Unknown camera | Closed with code 4404, reason `unknown camera` |
| W5 | `/ws/status` | `status` message: 5 cameras, `{'connected': 5}` |

```bash
docker compose exec -T backend python - <<'EOF'
import asyncio, json, struct, time
import websockets

async def rate(path, change=None, seconds=5):
    arrivals = []
    async with websockets.connect("ws://localhost:8000" + path, max_size=None) as ws:
        if change:
            await ws.send(json.dumps({"fps": change}))
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            message = await ws.recv()
            arrivals.append(time.monotonic())
    seq, ts_ms = struct.unpack("<Id", message[:12])
    per_s = (len(arrivals) - 1) / (arrivals[-1] - arrivals[0])
    print(f"{path} {'then fps ' + str(change) if change else ''}: {per_s:.1f} images/s,"
          f" JPEG {len(message) - 12} bytes, seq {seq}, {time.time() * 1000 - ts_ms:.0f} ms old")

async def main():
    await rate("/ws/cameras/1/stream?fps=10")             # W1
    await rate("/ws/cameras/1/stream?fps=2")              # W2
    await rate("/ws/cameras/1/stream?fps=10", change=5)   # W3
    try:                                                  # W4
        async with websockets.connect("ws://localhost:8000/ws/cameras/999/stream") as ws:
            await ws.recv()
    except websockets.ConnectionClosed as closed:
        print("/ws/cameras/999/stream:", closed.rcvd.code, closed.rcvd.reason)
    async with websockets.connect("ws://localhost:8000/ws/status") as ws:   # W5
        message = json.loads(await ws.recv())
        print("/ws/status:", message["type"], len(message["cameras"]), "cameras", message["system"]["channels"])

asyncio.run(main())
EOF
```

## 4. Stream states and failures

States: CONNECTING (until the first image), CONNECTED, DISCONNECTED (waiting before the next
attempt: backoff from 1 s doubling to 10 s, with jitter), RECONNECTING (an attempt), STOPPED
(camera disabled or deleted, or the backend shutting down). A stream down for 10 s
(`ALERT_AFTER_S`) opens an incident, and its recovery closes it.

| ID | Case | States | Recorded |
|---|---|---|---|
| S1 | Camera disabled | CONNECTED → STOPPED | `STREAM_STOPPED` |
| S2 | Enabled again | CONNECTING (0.3 s after) → CONNECTED (by 3 s) | `STREAM_UP` |
| S3 | Decoder crash: ffmpeg killed | DISCONNECTED at once → RECONNECTING → CONNECTED in 1–2 s; reconnects + 1 | `STREAM_DOWN` "ffmpeg killed by SIGKILL", `STREAM_UP` |
| S4 | Decoder hang: ffmpeg frozen | CONNECTED for 5 s (watchdog) → DISCONNECTED; SIGTERM ignored, SIGKILL 2 s later → CONNECTED about 8 s after the freeze | `STREAM_DOWN` "stalled: no image for 5 s" |
| S5 | Unknown host | DISCONNECTED ⇄ RECONNECTING | `unreachable: Failed to resolve hostname no-such-host: Temporary failure in name resolution` |
| S6 | Nothing listens on the port | DISCONNECTED ⇄ RECONNECTING | `unreachable: Connection refused` |
| S7 | An address that does not answer | RECONNECTING, each attempt about 5 s (`RTSP_TIMEOUT_S`) | `timeout: Error opening input files: Connection timed out` |
| S8 | A server that is not an RTSP server | DISCONNECTED ⇄ RECONNECTING | `invalid_data: Invalid data found when processing input` |
| S9 | A path the RTSP server does not have | DISCONNECTED ⇄ RECONNECTING; 5 attempts in 13 s (backoff); snapshot 404 `no image yet: the stream is not up` | `CONNECT_FAILED` once; `INCIDENT_OPENED` "down for 10 s: rtsp_error: Server returned 400 Bad Request" |
| S10 | The right URL back, with a PATCH | CONNECTED within 1 s | `INCIDENT_RESOLVED` "incident over after 14 s (stream back)", `CONFIG_APPLIED` "new settings live after 0.8 s, the stream is back" |
| S11 | New fps and size while streaming; then a wrong path while streaming | CONNECTED throughout; with the wrong path, CONNECTED for 15 s, then DISCONNECTED | `CONFIG_APPLIED` "new settings live after 1.1 s, without interruption"; `CONFIG_APPLIED` (warning) "new settings applied, but no image within 15 s" |
| S12 | RTSP server stopped, then started | All 5 DISCONNECTED within 3 s → all CONNECTED within 15 s of the start, cam03 last | `unreachable: Failed to resolve hostname rtsp-sim`; cam03, down 14–16 s in all, opens and closes an incident |
| S13 | RTSP server frozen 16 s (TCP stays open) | All down after 5 s (watchdog); all back within 15 s of the unpause, cam03 last | `stalled: no image for 5 s`; 5 incidents opened and resolved, each POSTed to the webhook |
| S14 | Backend restarted | STOPPED → CONNECTED within 5 s; reconnect counts kept | `STREAM_STOPPED` "backend shutting down", `STREAM_UP` |
| S15 | Database stopped for 11 s | Streams keep running: still five ffmpeg processes, no state change | `/api/health` 503 "database unavailable: gaierror", `/api/cameras` 500; 200 again once the database is back |
| S16 | Camera deleted | STOPPED; the camera is gone (404) | `STREAM_STOPPED` "camera deleted", `CAMERA_DELETED`; its events are kept |

Follow every state change, with its reason, in a second terminal (the command keeps following
when the backend container is recreated):

```bash
# second terminal
docker compose logs -f --tail 0 backend | grep 'camera='
```

Helpers for the test camera `lab` (cam05) of section 2. `point_to URL` disables the camera,
then enables it on that URL, so that the URL applies at once: a PATCH of a running camera
keeps the old stream until the new one has an image (S11).

```bash
state() { curl -s $CAMS/$LAB/status | python3 -c 'import json,sys; s=json.load(sys.stdin); print(s["state"], "| failed attempts:", s["failed_attempts"], "| reconnects:", s["reconnect_count"], "| last error:", s["last_error"])'; }
events() { curl -s "$CAMS/$LAB/events?limit=${1:-3}" | python3 -c 'import json,sys; [print(e["ts"][11:19], e["type"], "-", e["message"]) for e in json.load(sys.stdin)]'; }
cam_patch() { curl -s -X PATCH $CAMS/$LAB -H "$CT" -d "$1" -o /dev/null -w 'HTTP %{http_code}\n'; }
point_to() { cam_patch '{"enabled": false}'; sleep 1; cam_patch "{\"enabled\": true, \"rtsp_url\": \"$1\"}"; }
```

One camera at a time; the other cameras keep streaming.

```bash
# S1, S2
cam_patch '{"enabled": false}'; sleep 1; state
cam_patch '{"enabled": true}'; sleep 0.3; state; sleep 3; state; events 1

# S3
docker compose exec -T backend kill -KILL $(curl -s $CAMS/$LAB/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["process"]["pid"])')
sleep 0.5; state; sleep 4; state; events 2

# S4
docker compose exec -T backend kill -STOP $(curl -s $CAMS/$LAB/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["process"]["pid"])')
sleep 6; state; sleep 6; state; events 2
```

A source that cannot be reached: the camera stays down and retries with backoff; the error is
recorded once (`CONNECT_FAILED`), not at every attempt.

```bash
# S5 to S8
point_to rtsp://no-such-host:8554/cam05; sleep 3; state
point_to rtsp://rtsp-sim:9999/cam05; sleep 3; state
point_to rtsp://192.0.2.1:8554/cam05; sleep 8; state       # 192.0.2.1 is reserved for documentation
point_to rtsp://backend:8000/cam05; sleep 3; state         # the backend's own HTTP port

# S9, and 10 s later the incident
point_to rtsp://rtsp-sim:8554/no-such-path; sleep 3; state
curl -s $CAMS/$LAB/snapshot -w '\nHTTP %{http_code}\n'
sleep 10; state; events 2
```

```bash
# S10
cam_patch '{"rtsp_url": "rtsp://rtsp-sim:8554/cam05"}'; sleep 4; state; events 3

# S11: new settings, back to the old ones, then a wrong path, then the right one
cam_patch '{"fps": 5, "width": 960, "height": 540}'; sleep 1; state; sleep 4; events 1
cam_patch '{"fps": 10, "width": 640, "height": 360}'; sleep 5
cam_patch '{"rtsp_url": "rtsp://rtsp-sim:8554/no-such-path"}'; sleep 5; state; sleep 13; state; events 1
cam_patch '{"rtsp_url": "rtsp://rtsp-sim:8554/cam05"}'; sleep 4; state
```

Every camera at once. An alert receiver shows the incidents: start it in a second terminal,
then give its address to the backend (this recreates the backend container). Expected in that
terminal: one JSON line per incident opened and per incident resolved, with the camera and the
reason.

```bash
# second terminal
python3 scripts/alert_sink.py
```

```bash
ALERT_WEBHOOK_URL=http://host.docker.internal:9099/alerts docker compose up -d --wait backend
states() { curl -s $CAMS | python3 -c 'import json,sys,collections; print(dict(collections.Counter(c["status"]["state"] for c in json.load(sys.stdin))))'; }
sleep 12; states

# S12
docker compose stop rtsp-sim; sleep 3; states; state
docker compose start rtsp-sim; sleep 20; states

# S13
docker compose pause rtsp-sim; sleep 7; states; state; sleep 9
docker compose unpause rtsp-sim; sleep 20; states; events 2
```

```bash
# S14 (this also removes the webhook address)
state
docker compose up -d --wait backend
sleep 12; states; state; events 2

# S15
docker compose stop db; sleep 3
curl -s localhost:8000/api/health -w '\nHTTP %{http_code}\n'
curl -s $CAMS -o /dev/null -w 'GET /api/cameras -> HTTP %{http_code}\n'
docker compose top backend | grep -c 'ffmpeg -hide_banner'
docker compose start db; sleep 8
curl -s localhost:8000/api/health -w '\nHTTP %{http_code}\n'; states

# S16
curl -s -X DELETE $CAMS/$LAB -w 'HTTP %{http_code}\n'
curl -s $CAMS/$LAB -w '\nHTTP %{http_code}\n'
sleep 3
curl -s "localhost:8000/api/events?camera_id=$LAB&limit=3" | python3 -c 'import json,sys; [print(e["ts"][11:19], e["type"], "-", e["message"]) for e in json.load(sys.stdin)]'
```

## 5. Web UI

Open <http://localhost:8000> and check by hand:

| ID | Do | Expected |
|---|---|---|
| U1 | Layout 1 × 1 to 6 × 6; ‹ › for the next page | The tiles reflow; every tile plays |
| U2 | Look at one tile | State badge, `in` / `out` images per second, latency, uptime, reconnects, CPU of its ffmpeg |
| U3 | Set a tile's selector to 2 | `out` drops to 2, `in` stays at the camera's rate |
| U4 | ⛶ on a tile, or a double-click; then Esc | The camera fills the screen; Esc returns to the grid |
| U5 | Cameras dialog: add, edit, disable, delete a camera; a URL with a password | The grid follows; the table shows `user:***` |
| U6 | `docker compose pause rtsp-sim`, wait 15 s, `docker compose unpause rtsp-sim` | Tiles turn Reconnecting with the reason, one toast per message, the event list fills; the tiles come back |

## 6. Automated tests and tools

Expected: `78 passed` in about 40 s, `All checks passed!`, and the crash scenario detected in
0.1–0.3 s and recovered in about 2 s.

```bash
make test        # docker compose exec backend pytest
make lint        # docker compose exec backend ruff check
python3 scripts/chaos.py kill --gap 0 --out /dev/null    # one fault-injection scenario
```

`make chaos` runs all six fault scenarios (server down, server frozen, decoder crash, decoder
hang, wrong path, new settings) and rewrites `docs/results/chaos.md`; `bad-url` needs a free
channel. The benchmark (`make bench`, `PROFILE=main|sub`) and the soak test
(`backend/scripts/soak.py`) run for many minutes to hours; see README, Benchmarks. Neither was
run again for this runbook.

## 7. Remove everything

Pick the one you need; each goes further than the one before. Expected: the containers and the
network removed, then the volume `pgdata`, then the image; `docker compose ps -a` lists nothing.

```bash
docker compose down                   # containers and network; the database volume stays
docker compose down -v                # also the database: every camera and event
docker compose down -v --rmi local    # also the backend image built here
docker compose ps -a
```

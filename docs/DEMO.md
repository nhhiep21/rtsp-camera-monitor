# Demo video script

A screen recording of 4–5 minutes that shows each B1 requirement on the real stack. Record at
1920 × 1080 with the browser and a terminal side by side, or switch between them. The narration
can be spoken or added as captions.

> The video shows frames of the company's sample videos. Send it through the submission channel
> or as a link that only the reviewers can open; do not publish it.

## Before recording

```bash
docker compose down -v                  # empty database: start as a reviewer would
make substreams                         # once, if videos/sub/ is missing (about 1.5 min)
python3 scripts/alert_sink.py           # in a second terminal: prints every webhook call
ALERT_WEBHOOK_URL=http://host.docker.internal:9099/alerts docker compose up -d --build
docker compose ps                       # wait until db and backend are "healthy"
```

Open <http://localhost:8000> in a browser window with no other tabs. Use a terminal font of at
least 16 px. Leave Swagger UI (<http://localhost:8000/docs>) and `docs/REPORT.pdf` open in other
tabs for the end.

## Script

| Time | Show | Say or caption |
|---|---|---|
| 0:00 | README and `docs/architecture.svg` | "Assignment B1: an RTSP camera monitor. MediaMTX simulates the cameras from the sample videos, a FastAPI backend runs one ffmpeg per camera, and the browser receives JPEG images over WebSockets." |
| 0:20 | Terminal: `make seed N=8`, then `curl -s localhost:8000/api/cameras/1/status \| python3 -m json.tool` | "Cameras are registered through the REST API, and their streams start within a second or two." |
| 0:45 | Browser, 3 × 3 grid. Point at one tile (state, `in` / `out` images per second, latency, uptime, reconnects, CPU of its ffmpeg), then at the header (channels per state, CPU, RAM, GPU) | "Every tile shows the state of its stream, the images per second out of ffmpeg and into the browser, the latency and the uptime." |
| 1:10 | Set one tile's selector to 2 fps: its `out` drops to 2, `in` stays at 10. Then ⛶ on that tile (or a double-click on it): the camera fills the screen; Esc returns to the grid | "Each tile has its own frame rate. An image is encoded once and sent at each viewer's rate. Any camera can go full screen." |
| 1:30 | **Cameras** dialog: add `demo` with `rtsp://viewer:secret@rtsp-sim:8554/cam09_sub`. It appears in the grid; the table shows `viewer:***` | "Cameras can be added, edited and deleted here. A password is never shown or sent back." |
| 2:00 | Edit cam01: fps 10 → 5, size 640 × 360 → 320 × 180. The tile keeps playing; about 3 s later the event list shows "new settings live after … s, without interruption" | "New settings apply without an interruption: a second ffmpeg takes over once it has an image." |
| 2:30 | Terminal: `docker compose pause rtsp-sim`. Within about 5 s every tile turns Reconnecting with the reason, and one toast appears. About 10 s later the alert terminal prints the incidents | "A frozen server keeps the TCP connection open, so the watchdog waits for the next image. A stream down for 10 s opens an incident, and the webhook is called." |
| 3:05 | `docker compose unpause rtsp-sim`. Most tiles come back within a few seconds; cam03 can take 10–15 s, because its video has a keyframe only every 10.4 s. The alert terminal shows the incidents resolved | "Reconnection with backoff, with no manual step." |
| 3:25 | Kill one decoder (commands below). Only that tile drops, and it is back after 2–3 s | "A crashed decoder affects only its own camera." |
| 3:45 | Switch cam01–cam08 to their sub-streams, then add 23 more cameras (commands below). Choose the 6 × 6 layout and point at "Backend" in the header (the server, decoders included; "CPU" also counts this browser) | "No tile goes dark while it switches. With sub-streams, 32 channels at 10 fps take about two of this laptop's eight threads on the server side." |
| 4:15 | Swagger UI; `/api/events`. Terminal: `make test` (76 passed; this part can be cut in editing) | "REST API, event log and 76 automated tests." |
| 4:40 | `docs/REPORT.pdf`, the benchmark chart | "Measurements, limits and the scaling plan are in the report." |

Kill one decoder (camera 2):

```bash
PID=$(curl -s localhost:8000/api/cameras/2/status | python3 -c 'import json,sys; print(json.load(sys.stdin)["process"]["pid"])')
docker compose exec -T backend kill -KILL "$PID"
```

32 channels: the 8 original cameras move to their 640 × 360 sub-streams (make-before-break, so
the tiles keep playing); then cam10–cam32 are added (`demo` is the 9th camera):

```bash
for n in 1 2 3 4 5 6 7 8; do
  curl -s -o /dev/null -X PATCH localhost:8000/api/cameras/$n -H 'Content-Type: application/json' \
    -d "{\"rtsp_url\": \"rtsp://rtsp-sim:8554/cam0${n}_sub\"}"
done
docker compose exec backend python scripts/seed.py --start 10 --count 23 --suffix _sub
```

## Without a video

The same evidence as files: screenshots in [screenshots/](screenshots/), measurements in
[results/](results/) (fault injection, benchmarks, soak test), and the backend log
(`docker compose logs backend`), which records every state change with its reason.

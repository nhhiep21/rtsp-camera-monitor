# AI usage log

| | |
|---|---|
| Tool | Claude Code, VS Code extension 2.1.332 (CLI 2.1.143 also installed) |
| Model | Claude Opus 5.5 (`claude-opus-5-5`) |
| Raw transcripts | `~/.claude/projects/-home-hiepnh-projects-rtsp-camera-monitor/*.jsonl` |

Each entry: what I asked, what the AI produced, what was verified and how (command and result),
and what was changed or decided. "Agent checks" are commands the AI ran in my terminal session;
"My review" is what I checked myself afterwards.

---

## #1 — 2026-11-30 — Task analysis and 5-day plan

**Prompt (Vietnamese, summarized):** the full B1/B2 assignment text; "I choose B1, Python,
Docker, PostgreSQL. Make a detailed plan so that it is finished, runs and meets the requirements
in 5 days."

**What the AI did:** inspected the machine and the provided videos before planning, then wrote
the architecture and a day-by-day plan (now `docs/PLAN.md`).

**Agent checks:**
- `ffprobe` on the 17 B1 clips: all H.264 High, mostly 1080p29.97 at 12–21 Mbps, 5–9 s long,
  AAC audio; keyframe interval 1 s except `fall2` (≈10.4 s), `lpr` (≈4.2 s), `fire` (0.5 s).
- Decode benchmark with the host FFmpeg 8.0.1 (`-benchmark`, sofa.mp4 looped 4×):
  decode + fps 10 + scale 640×360 + MJPEG costs ≈28 % of one core per real-time channel with
  `-threads 1` and ≈53 % with automatic threading → one thread per decoder process.
  **Corrected in #3:** that was a file throughput test; on a live stream in the container the
  difference is 61 % vs 65 %.
- `ffmpeg -h demuxer=rtsp`: `-timeout` is the socket I/O timeout in microseconds.
- VAAPI decode failed (no Intel VA driver on the host); `drawtext` with `%{localtime\:%T.%3N}`
  renders a millisecond clock; the i915 driver exposes `drm-engine-video` in `/proc/<pid>/fdinfo`.

**My review:** _TODO — read the MDN note on the per-host HTTP/1.1 connection limit; read
Frigate's ffmpeg watchdog before citing it. (The container benchmark was re-run in #3.)_

**Changed / decided:** _TODO._

---

## #2 — 2026-11-30 — Day-1 scaffold: RTSP simulator, database, CRUD API

**Prompt:** "OK" to the offer "save the plan as docs/PLAN.md and scaffold day 1 (compose,
MediaMTX config generator, FastAPI/Alembic, CRUD)".

**What the AI did:** wrote `docker-compose.yml`, `scripts/gen_mediamtx.py`, the FastAPI backend
(app factory, models, schemas, CRUD + events + health routers), the Alembic setup, tests, the
seed script, README and this log. Image tags were looked up on Docker Hub (`mediamtx
1.21.4-ffmpeg`, `postgres 17.12-alpine`, `python 3.13.18-slim-trixie`); Python packages were
locked with `uv pip compile --python-version 3.13 --exclude-newer 2026-11-16`.

**Agent checks** (Docker was not usable yet, so the same components ran outside Docker):
- MediaMTX v1.21.4 release binary (SHA-256 checked) with the generated config and the real
  videos: cam01–cam04 play as 1080p H.264 with the audio dropped.
- Configuration keys checked against the `mediamtx.yml` shipped with v1.21.4, not from memory.
- PostgreSQL 17.12 binaries (SHA-1 checked): `alembic upgrade head`, `alembic check`
  ("No new upgrade operations detected"), downgrade and upgrade again.
- `pytest`: all tests pass against PostgreSQL; `ruff check`: clean.
- uvicorn + `scripts/seed.py` (idempotent on the second run) + curl: CRUD, 422/409 errors,
  events, OpenAPI paths; passwords never appear in responses or events.
- `docker compose config --quiet` validates the compose file; the MediaMTX image config read
  from the registry: entrypoint `/mediamtx`, workdir `/`, ffmpeg installed, amd64/arm64/arm.

**Problems found during verification and how they were fixed:**
1. MediaMTX v1.21.4 starts a MoQ server by default (and writes `auto.key`/`auto.crt`). The
   AI's first config did not know this option; it appeared in the startup log. Fixed with
   `moq: false` and checked again.
2. Ruff sorted `alembic` as a first-party import because the migrations folder is also named
   `alembic/`. Fixed in the ruff config (`known-third-party`), not by reordering imports.
3. SQLAlchemy resolved to 2.1.8 (the plan assumed 2.0). The Alembic templates were taken
   from the installed version; `exc.orig.sqlstate == "23505"` for duplicate names is covered
   by a test.
4. The first ingest experiment returned 247 of 350 expected frames for `fall2`. A second
   measurement (per-frame arrival times) showed a steady 10 fps with a maximum gap of 0.16 s
   across loop seams; the missing frames were the wait for the first keyframe (10.3 s, GOP
   10.4 s). This sets `FIRST_FRAME_TIMEOUT_S=15` for day 2.
5. The channel-limit advisory lock was tested instead of assumed: 10 concurrent POSTs with a
   limit of 3 create exactly 3 cameras; with the lock removed (temporary copy) they create 10.

**Not verified yet:** building and running the stack with Docker (the user is not in the
`docker` group yet).

**My review:** _TODO — read the code of `app/api/cameras.py` and the migration; run
`docker compose up -d --build`, `make seed`, `make test`._

**Changed / decided:** _TODO._

---

## #3 — 2026-11-30 — Docker check of day 1; day 2: stream ingest and health monitoring

**Prompt (Vietnamese):** "Kiểm tra stack docker cho tôi, rồi tiếp tục ngày 2" (check the Docker
stack for me, then continue with day 2).

**What the AI did:**
- Checked the day-1 stack in Docker: the 4 RTSP paths from the host, the seed script, 29/29
  tests and ruff inside the container.
- Before writing code, re-measured the CPU cost per channel inside the container (FFmpeg 7.1.5,
  live RTSP) and captured FFmpeg 7.1.5's real error messages for DNS failure, closed port,
  unknown path and a server that never answers.
- Wrote day 2: `app/streaming/` (worker, supervisor, status writer, ffmpeg command and output
  parsing, JPEG splitter, backoff, rate meter), `app/metrics.py`, the status, snapshot and
  metrics endpoints, 31 new tests and `scripts/chaos.py`.
- Deployed it, scaled to 8 cameras, ran the fault-injection scenarios three times and tuned two
  parameters from the measurements.

**Agent checks:**
- 60 tests pass locally (FFmpeg 8.0.1) and inside the container (FFmpeg 7.1.5); ruff clean.
- 8 cameras CONNECTED at 10.0 fps each; two snapshots fetched through the API were viewed and are
  real frames of chair.mp4 and fall2.mp4.
- Backend logs during the fault runs: no traceback, no ERROR; health-check lines filtered out.

**Problems found and how they were fixed:**
1. The day-1 threading claim did not hold. On a live stream in the container, `-threads 1` and
   automatic threading cost 61 % and 65 % of a core (four decoders at once); the 28 % / 53 % came
   from a file throughput test. PLAN.md corrected; `-threads 1` is kept for latency and
   per-process accounting, not for CPU.
2. Error-message assumptions were wrong: MediaMTX answers 400, not 404, for an unknown path; a
   silent server ends with "Invalid data found" while the real cause ("Failed reading RTSP data:
   Connection timed out") is on the line before; a DNS failure ends with "Input/output error".
   The classifier scans every stderr line by priority, and its tests use the captured lines.
3. Design bug found while writing a test: the state became DISCONNECTED only after the SIGTERM ->
   SIGKILL escalation (+2 s for a frozen ffmpeg). Fixed: change the state first, then clean up.
4. Shutdown race: a reconcile pass removed workers from the dict before stopping them; when
   shutdown cancelled the pass, the STOPPED event was lost and an ffmpeg could stay alive. Fixed
   (remove only after stop, idempotent `stop()`). The regression test fails on the old code
   (checked on a copy) and passes on the fix.
5. Fault-injection run 1: a killed decoder took 19.6 s to recover because `STABLE_AFTER_S=60` let
   unrelated incidents inherit long backoff delays; 10 s brought it to 2.4 s. Run 2: after a
   10 s server outage the median recovery was 12.2 s, because attempts that fail fast (DNS
   error) push the backoff to its 30 s cap; `BACKOFF_MAX_S=10` brought it to 4.1 s (max 11.7 s)
   in run 3. All three runs are in docs/results/.
6. ffmpeg prints a final statistics line ("frame= ... speed=...") even with `-nostats`, which made
   the exit reason meaningless; exit code 0 now reads "end of stream", a signal "killed by
   SIGKILL".
7. Smaller: the backoff exponent is capped (`2.0 ** 1024` overflows after ~1000 failures; tested).
   `make seed | head` closed the pipe and made the seed look failed (exit 255): a measuring
   mistake, not a bug. The host `awk` (mawk) has no `match()` with arrays; Python was used.

**Not verified yet:** display in a browser (day 3); CPU per channel at 16-32 channels (day 4).

**My review:** _TODO — read `_run`, `_session` and `_close_session` in worker.py and the state
diagram in the README; run `make chaos` and compare with docs/results/chaos.md._

**Changed / decided:** _TODO._

---

## #4 — 2026-11-30 — Commit of day 2; day 3: WebSocket streaming and the web grid

**Prompt (Vietnamese):** "OK" to "commit day 2, push it to `feat/day2-ingest` for a PR like
last time, then start day 3 (WebSocket + grid UI)".

**What the AI did:**
- Committed day 2 as four commits (streaming core, API, fault injection, docs), ran the tests
  on the first commit alone in a temporary worktree (57 passed), pushed `feat/day2-ingest`.
- Wrote day 3 on `feat/day3-web-grid`: `app/streaming/viewer.py` (per-viewer pacing),
  `app/api/live.py` (`/ws/cameras/{id}/stream`, `/ws/status`), an event subscription in the
  supervisor, the static UI (`index.html`, `app.js`, `style.css`), 9 new tests.
- Checked it against the running stack with Python WebSocket clients, then in headless Chrome
  driven through the DevTools Protocol (a Node 22 script in the session scratchpad): overlays
  read from the page, a tile switched to 2 fps through its selector, `rtsp-sim` paused and
  resumed, screenshots taken (now in docs/screenshots/).

**Agent checks:**
- 69 tests pass locally and in the container; the viewer and WebSocket tests 8 times in a row.
- Two viewers of one camera at 2 and 10 fps receive 1.99 and 9.95 fps; that camera's ffmpeg CPU
  does not change (images are encoded once). 8 viewers at 10 fps: 9.8–10 fps each, latency
  p50 2–4 ms, p95 ≤ 10 ms; the backend process spends about 15 % of a core sending them.
- In Chrome: 8 live tiles, 3–10 ms from ffmpeg to the screen; with `rtsp-sim` paused all tiles
  turn "Reconnecting" with the reason, and they are all back about 13 s after the resume.

**Problems found and how they were fixed:**
1. The first pacing loop (wait for the viewer's turn, then send the newest image) kept each
   viewer's own rhythm, so every viewer had a constant extra latency between 21 and 83 ms (up to
   one camera frame), depending on when it connected. Found from the per-viewer measurements.
   Now an image is sent the moment ffmpeg produces it and slower viewers skip images.
2. The first fix reset the schedule on every late image, which made the next on-time image look
   early: viewers at the camera's rate dropped to 8.9 fps. Then the first image of a session
   came with a second one 34 ms later (a burst). Final rule: an anchored schedule, restarted only
   after a gap of more than one period, with half a camera frame of tolerance.
3. A rate change waited for the slot planned with the old rate (up to 1 s at 1 fps); the due
   time is now computed from the current rate on every image. Found by a failing test.
4. A WebSocket test failed about one run in three with `CancelledError`. Starlette's TestClient
   cancels the handler right after the disconnect, while the handler was still cleaning up
   plain asyncio tasks (one of them in a database query); anyio's repeated cancellation then
   hit the TestClient's own task. The handler now uses an anyio task group, as Starlette does
   itself: 8 of 8 runs pass.
5. Starlette 1.10 warns that `TestClient` with `httpx` is deprecated in favour of `httpx2`.
   Checked on PyPI (same author as httpx, repository under the pydantic organisation, the
   name Starlette's message gives); it has the same `AsyncClient` / `ASGITransport` API, so the
   tests use it instead of httpx.
6. UI: when the server went down, 8 identical toasts covered the event list. They are now
   merged per message ("cam05, cam08, cam07 and 5 more: ..."). The tiles kept showing the
   last latency while no image arrived; they show "–" now.

**Not verified yet:** a real (non-headless) browser on another machine; 32 tiles at once (day 4).

**My review:** _TODO — open http://localhost:8000, change a tile's FPS, run `make chaos` while
watching the grid; read `send_frames` in viewer.py._

**Changed / decided:** _TODO._

---

## #5 — 2026-11-30 — Commit of day 3; day 4: live settings, alerts, 32 channels, benchmarks

**Prompt (Vietnamese):** "OK" to "commit day 3, push `feat/day3-web-grid`, then day 4 (camera
management screen, live reconfiguration, alerts/webhook, 32 channels, benchmarks)".

**What the AI did:**
- Committed day 3 as three commits (the first tested alone in a worktree: 60 passed), pushed.
- Day 4 on `feat/day4-ops-scale`: make-before-break takeover in the supervisor, `WorkerStopped`
  so viewers switch at once, incidents with debounce and a webhook (`app/streaming/alerts.py`,
  `scripts/alert_sink.py`), the camera management dialog, sub-streams
  (`scripts/make_substreams.sh`, `camNN_sub` paths), `backend/scripts/bench.py` and `soak.py`,
  a `reconfig` scenario in `scripts/chaos.py`, 7 new tests.
- Checked everything on the running stack: reconfiguration while streaming, a 25 s RTSP server
  outage with the webhook receiver, the management dialog driven in headless Chrome, 32
  channels in the 6 × 6 grid, the benchmark for both profiles; started a 12-hour soak run.

**Agent checks:**
- 76 tests pass; the full suite 3 runs in a row; ruff clean for backend and scripts.
- Reconfiguration: new fps and size live after 2.6 s and 2.9 s, the state never left
  "connected", `seamless: true`; switching 8 cameras to their sub-stream: 8/8 seamless.
- Alerts: 32 incidents opened 10 s after the failures and closed after the recovery; the
  receiver got 64 webhook calls with name, start time and reason.
- Benchmark (clean run): 12 channels of the 1080p originals at 74 % host CPU; 16 saturate the
  laptop (ingest 7.5 fps min, delivery 6.3 fps, p95 116 ms) with no reconnect; 32 sub-streams
  at 10 fps with 34 % host CPU.

**Problems found and how they were fixed:**
1. The first benchmark run was wrong: the "API process CPU" read 118–134 % with only 4 viewers,
   which did not fit the ~15 % measured on day 3. `configure()` only managed cam01..cam16, so
   cam17..cam32 kept streaming in the background and their ffmpeg CPU was counted as API CPU
   (and in the host CPU). Fixed: the benchmark disables every other camera, and
   `/api/system/metrics` reports `api_cpu_percent` directly instead of a subtraction. Rerun;
   the first results were discarded.
2. Self-review of the takeover code before testing found an orphan risk: removing the old
   worker from `_retiring` in a `finally` would lose track of it if shutdown cancelled the
   takeover during `stop()`. It is removed only after a successful stop now (tested: shutdown
   during a takeover leaves no ffmpeg).
3. The replaced worker would also have overwritten the new worker's saved status with
   "stopped". Only the current worker of a camera records state changes now; the takeover is
   recorded once, as `CONFIG_APPLIED`.
4. Viewers noticed a replaced worker only after their 1 s wait; `stop()` now wakes them
   (`WorkerStopped`), measured below 0.1 s in a test.
5. The live reconfiguration takes 2.6–2.9 s, above the plan's 2 s target: it is the new
   ffmpeg's connection plus its first keyframe. There is no interruption, so the target was
   about the wrong thing; noted as is.
6. Operator mistakes: `pkill -f` with a pattern that also matched the invoking shell (killed it,
   twice in the session); `sh` in the Debian image is dash, the sub-stream script needs bash.

**Not done:** VAAPI (GPU decoding) — the GPU is reported as not used. The soak run ends on
2026-12-01 around 04:00 (UTC+7); analysis on day 5.

**My review:** _TODO — open the Cameras dialog and change a camera's fps while watching it;
compare `docs/results/bench-*.md` with the README table; read `_take_over` in supervisor.py._

**Changed / decided:** _TODO._

---

## #6 — 2026-11-30 — Commit of day 4; day 5: report, chart, references, demo script

**Prompt (Vietnamese):** "OK" to "commit day 4 (all but `soak.csv`, which is still being
written), push `feat/day4-ops-scale`, then day 5: soak analysis, the English report (at most 2
pages) with charts, the AI retrospective and references, a demo video script, and a run from a
fresh clone to check that the setup reproduces".

**What the AI did:**
- Committed day 4 as four commits and pushed `feat/day4-ops-scale`.
- Day 5 on `feat/day5-report`: `scripts/plot_results.py` (the benchmark chart: three panels side
  by side instead of one chart with two y-axes), `docs/architecture.svg` (drawn as SVG by hand),
  `docs/REPORT.md` and `scripts/build_report.py` (Markdown → HTML → PDF in headless Chrome),
  `scripts/analyze_soak.py` (soak summary from the CSV and the event log), `docs/REFERENCES.md`,
  `docs/DEMO.md`, the document links in the README.
- **The report and `docs/AI_RETROSPECTIVE.md` are AI drafts.** The report's figures come from
  docs/results/ and the earlier entries; the retrospective has to be rewritten by me.

**Agent checks:**
- `pdfinfo`: the report is 2 A4 pages. Both pages were rendered to images and looked at, with
  zoomed crops of the diagram and the chart (no overlapping labels, no overflow).
- The chart colours passed the palette validator of the dataviz skill (colour-blind separation,
  contrast on the chart background).
- Every reference URL answered HTTP 200 on 2026-11-30, and the statement each one is cited for
  was found on the page: MDN's "6 parallel connections", FFmpeg's "socket TCP I/O timeout in
  microseconds", Starlette's "The TestClient is built on httpx2", the 20 s no-frames check of
  Frigate's `CameraWatchdog` (moved to `frigate/video/ffmpeg.py`; the first URL tried was a
  404). `www.starlette.io` no longer resolves; the docs are at `starlette.dev`.
- The references and the demo script were checked against the code: the advisory lock,
  `memory.current`, the MediaMTX keys, the compose options, the event messages the UI shows. An
  RTSP URL with a user and a password plays from rtsp-sim (ffprobe).

**Problems found and how they were fixed:**
1. The soak run did not do what its description said. `soak.py` gave camera `ids[tick % 32]`
   fps 8 on odd ticks and 10 on even ones; with 32 cameras a camera always gets the same
   value, so after 16 real changes (the first 5.3 h) every "change" repeats the current fps
   and nothing happens. Found while trying the analysis script (`scripts/analyze_soak.py`) on
   the first 33 minutes: the second change had left no event. Fixed (each change flips the
   camera's current fps); the backend image was rebuilt and the run restarted at 16:21, after
   36 minutes. The first run's events also showed two fps changes of cam01 (10 → 5 → 10 at
   15:51) that came from outside the run, not from the AI's commands; the analysis script now
   compares the changes in the event log with the ones the run printed.
2. For the browser's CPU, the AI first meant to reuse an observation from day 4: my own Chrome
   at about 75 % of a core, which it had guessed came from the 32-tile grid. It measured
   instead: headless Chrome showing 32 tiles takes 1.9 cores (it draws without a GPU). The
   report gives that figure and says how it was obtained.
3. The demo script first said that 32 channels take "a third of the CPU" while pointing at the
   header. That figure comes from the benchmark (viewers in Python); the header's CPU also
   counts the browser drawing 32 tiles. The script now points at the "Backend" figure.
4. Chrome aborted while printing the PDF. Its log: `FATAL ... process_singleton_posix.cc:315
   Socket path too long: <TMPDIR>/com.google.Chrome.XXXXXX/SingletonSocket`. The session's
   TMPDIR is 106 characters long, and a UNIX socket path is limited to 107 bytes; the build
   script now starts Chrome without TMPDIR (exit 134 with it, 0 without).
5. Chart and diagram: an annotation collided with a data label, and the "RTSP / TCP" label sat
   next to the wrong arrow. Both found by looking at the rendered image.
6. `docker ps` shows the soak container as unhealthy: `docker compose run` gives it the
   backend's healthcheck, which polls an API that this container does not run. Harmless; noted
   in `soak.py`.

**Not done yet:** soak analysis (the run ends on 2026-12-01 around 04:25); the check from a fresh
clone (it needs the ports and the CPU that the soak run uses); the demo video; VAAPI.

**My review:** _TODO — read REPORT.pdf against docs/results/; rewrite AI_RETROSPECTIVE.md in my
own words; open some references and check the cited statements; record the demo._

**Changed / decided:** _TODO._

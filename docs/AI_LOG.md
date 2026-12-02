# AI usage log

| | |
|---|---|
| Tool | Claude Code, VS Code extension 2.1.332 (CLI 2.1.143 also installed) |
| Model | Claude Opus 5.5 (`claude-opus-5-5`) |
| Purpose | planning; writing the code, tests and scripts; running, measuring and fault-injecting the stack; drafting the documents |
| Raw transcripts | `~/.claude/projects/-home-hiepnh-projects-rtsp-camera-monitor/*.jsonl` |

Each entry: what I asked, what the AI produced, what was verified and how (command and result),
and what was changed or decided. "Agent checks" are commands the AI ran in my terminal session;
"My review" is what I checked myself afterwards.

---

## #1 — 2026-11-30 — Task analysis and plan

**Prompt (Vietnamese, summarized):** the full B1/B2 assignment text; I choose B1 with Python,
Docker and PostgreSQL; make a detailed plan so that it is finished, runs and meets the
requirements.

**What the AI did:** inspected the machine and the provided videos before planning, then wrote
the architecture and a plan in five phases.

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

**My review:** Read the plan and approved it as the basis for the work. (The container
benchmark was re-run in #3.)

**Changed / decided:** Chose assignment B1 (camera management and video streaming) and the stack:
Python, Docker, PostgreSQL. Asked for a plan that gets the system finished, running and meeting
every requirement before the deadline.

---

## #2 — 2026-11-30 — Scaffold: RTSP simulator, database, CRUD API

**Prompt:** "OK" to the AI's offer to save the plan and build the first phase
(compose, MediaMTX config generator, FastAPI/Alembic, CRUD).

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
   10.4 s). This sets `FIRST_FRAME_TIMEOUT_S=15` for the ingest worker.
5. The channel-limit advisory lock was tested instead of assumed: 10 concurrent POSTs with a
   limit of 3 create exactly 3 cameras; with the lock removed (temporary copy) they create 10.

**Not verified yet:** building and running the stack with Docker (the user is not in the
`docker` group yet).

**My review:** Asked for the scaffold to be checked in Docker before any new work started (done
at the start of #3).

**Changed / decided:** Added my user to the `docker` group, so that the stack and its tests could
run in Docker on this machine.

---

## #3 — 2026-11-30 — Docker check of the scaffold; stream ingest and health monitoring

**Prompt (Vietnamese, summarized):** check the Docker stack, then continue with the next phase
(stream ingest).

**What the AI did:**
- Checked the scaffold in Docker: the 4 RTSP paths from the host, the seed script, 29/29
  tests and ruff inside the container.
- Before writing code, re-measured the CPU cost per channel inside the container (FFmpeg 7.1.5,
  live RTSP) and captured FFmpeg 7.1.5's real error messages for DNS failure, closed port,
  unknown path and a server that never answers.
- Wrote the ingest phase: `app/streaming/` (worker, supervisor, status writer, ffmpeg command and output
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
1. The threading claim from #1 did not hold. On a live stream in the container, `-threads 1` and
   automatic threading cost 61 % and 65 % of a core (four decoders at once); the 28 % / 53 % came
   from a file throughput test. The plan was corrected; `-threads 1` is kept for latency and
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

**Not verified yet:** display in a browser (#4); CPU per channel at 16-32 channels (#5).

**My review:** Read the summary of this session, with the fault-injection results, before
approving the next phase.

**Changed / decided:** Approved the two values tuned from the measurements (`BACKOFF_MAX_S` and
`STABLE_AFTER_S` at 10 s), and keeping `-threads 1` for latency and per-process accounting
rather than for CPU.

---

## #4 — 2026-11-30 — WebSocket streaming and the web grid

**Prompt (Vietnamese):** "OK" to the AI's offer to start the WebSocket streaming and the grid UI.

**What the AI did:**
- Wrote the web phase: `app/streaming/viewer.py` (per-viewer pacing),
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

**Not verified yet:** a real (non-headless) browser on another machine; 32 tiles at once (#5).

**My review:** Read the summary of this session, with the latency and per-tile FPS
measurements, before approving the next phase.

**Changed / decided:** Approved WebSocket + JPEG for the grid and the per-viewer pacing.

---

## #5 — 2026-11-30 — Live settings, alerts, 32 channels, benchmarks

**Prompt (Vietnamese):** "OK" to the AI's offer to build the camera management screen, live
reconfiguration, alerts/webhook, 32 channels and benchmarks.

**What the AI did:**
- Wrote the make-before-break takeover in the supervisor, `WorkerStopped`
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
   which did not fit the ~15 % measured in #4. `configure()` only managed cam01..cam16, so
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

**Not done:** VAAPI (GPU decoding) — the GPU is reported as not used. A 12-hour soak run was
started; see #6.

**My review:** In my own browser I used the Cameras dialog while the cameras were streaming:
changed cam01's fps from 10 to 5 and back, renamed it "CAM 01", and set cam01 and cam13 to
1920 × 1080 output. The event log recorded each change as `CONFIG_APPLIED`, without
interruption, 2.9–3.6 s after the request.

**Changed / decided:** cam01 and cam13 keep the 1920 × 1080 output.

---

## #6 — 2026-11-30 — Report, chart, references, demo script

**Prompt (Vietnamese):** "OK" to the AI's offer of the next steps: soak analysis, the English
report (at most 2 pages) with charts, the AI retrospective and references, a demo video script,
and a run from a fresh copy to check that the setup reproduces.

**What the AI did:**
- Wrote `scripts/plot_results.py` (the benchmark chart: three panels side
  by side instead of one chart with two y-axes), `docs/architecture.svg` (drawn as SVG by hand),
  `docs/REPORT.md` and `scripts/build_report.py` (Markdown → HTML → PDF in headless Chrome),
  `scripts/analyze_soak.py` (soak summary from the CSV and the event log), `docs/REFERENCES.md`,
  `docs/DEMO.md`, the document links in the README.
- **The report and `docs/AI_RETROSPECTIVE.md` were drafted by the AI.** The report's figures
  come from docs/results/ and the earlier entries; the retrospective was finished in #9.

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
2. For the browser's CPU, the AI first meant to reuse an earlier observation (#5): my own Chrome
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

**Not done yet:** soak analysis (after the 12-hour run); the check from a fresh copy of the
project (it needs the ports and the CPU that the soak run uses); the demo video; VAAPI.

**My review:** Read the drafts (report, README, this log) and listed the wording to change for
a .zip submission (done in #7).

**Changed / decided:** Approved the English two-page report and the demo script.

---

## #7 — 2026-11-30 — Wording for a .zip submission; full screen per camera; soak stopped

**Prompt (Vietnamese, summarized):** the project is handed in as a .zip, so the documents must
not mention the original schedule or where the code is hosted; in the web UI, a pointer cursor on
the layout, Cameras and fps controls, and a click that shows one camera in full; then stop the
soak run and rebuild.

**What the AI did:**
- Rewrote the documents around the work instead of the schedule and renamed the screenshots; the report's byline points to "README.md in the submitted archive" (PDF rebuilt:
  2 pages, no link or local path inside).
- UI: a pointer cursor on every button and selector (the default one on a disabled button); a
  ⛶ button on each tile, and a double-click on the image, switch that tile to full screen
  (Fullscreen API). Where the API is missing or refused, the tile covers the window instead,
  and Esc closes it.
- Stopped the soak run after 38 minutes, as I asked, undid its fps changes and rebuilt the
  stack.

**Agent checks:**
- Headless Chrome on the rebuilt stack: the computed cursor is `pointer` on the layout
  selector, the Cameras button, the fps selectors, the ⛶ buttons and the page buttons, and
  `default` on the disabled page button. With real mouse events (DevTools
  `Input.dispatchMouseEvent`): ⛶ enters and leaves full screen, a double-click on the image
  enters and leaves it, a double-click on the fps selector does not. With the Fullscreen API
  removed, the tile covers the 1600 × 900 window and Esc brings the grid back.
- Not checked: Esc in a real full screen. It is the browser's own shortcut, and DevTools key
  events go to the page, not to the browser.
- The stopped soak run: no unplanned event in 38 minutes. Memory stayed flat at 1318–1347 MiB,
  stepped to 1632–1643 MiB when two cameras were switched to 1920 × 1080 output from the UI
  (09:34:50 and 09:35:15 UTC in the event log), then stayed flat again: no sign of a leak. The
  CSV kept only the first 29 minutes: the file was replaced while the run was still writing.

**Problems found and how they were fixed:**
1. In the first test the clicks came from page JavaScript and `requestFullscreen()` was
   refused, so the fallback ran; with real mouse events the Fullscreen API works. The fallback
   is what a browser without the API gets.

**Not done yet:** a 12-hour soak run (the report gives the 29 recorded minutes); the check from
a fresh copy; the demo video; VAAPI.

**My review:** After these changes, asked for a check of every deliverable against the
assignment text (#8).

**Changed / decided:** Decided to hand in a .zip instead of a repository link; removed the
company name from the README and the references myself; asked for the pointer cursor and the
full-screen view per camera; stopped the soak run early to rebuild with the new UI.

---

## #8 — 2026-12-01 — Check of every deliverable against the assignment

**Prompt (Vietnamese, summarized):** the list of deliverables and the four topics the report must
cover, copied from the assignment: check that everything is there. Then "OK, fix it".

**What the AI did:** compared each requirement with the repository and listed what was missing
or wrong; after my OK, fixed the report's OpenCV claim, the GPU models in the hardware line and
the soak sentence (the 12-hour run had been stopped), added nine references and the "Purpose"
row of this log, and rebuilt the PDF.

**Agent checks:**
- OpenCV's own source (`modules/videoio/include/opencv2/videoio.hpp`, branches 4.x and 4.6.0)
  defines `CAP_PROP_READ_TIMEOUT_MSEC`, a read timeout for the FFmpeg and GStreamer back-ends:
  the report's "no read timeout" was wrong. docs.opencv.org refused the automated request
  (HTTP 403), hence the source file.
- `lspci`: Intel Iris Xe (TigerLake-LP GT2) and NVIDIA GeForce MX330 (GP108M); the compose file
  maps no GPU device into any container.
- The soak CSV: 57 samples over 29 minutes, 32/32 cameras connected in every sample, reconnect
  count constant, memory 1318–1359 MiB before the step and 1632–1652 MiB after it.
- Each new reference opened (HTTP 200) and checked for the statement it supports; the three
  Docker image tags exist (Docker Hub API). `www.uvicorn.org` no longer resolves; the project's
  home is `uvicorn.dev`.
- `pdfinfo`: still 2 A4 pages, with no link or local path inside the PDF.

**Problems found and how they were fixed:**
1. A claim in the report contradicted by a public source: OpenCV "has no read timeout". The real
   reason for one process per camera is isolation; the report now says that a decoder in a
   thread of a shared process cannot be isolated when it hangs or crashes.
2. The report announced a 12-hour soak test that had been stopped; it now states what the 29
   recorded minutes show.
3. The hardware line named no GPU; it now names both and says why GPU use is nil.

**My review:** Asked for this check against the assignment text.

**Changed / decided:** Approved the fixes above.

---

## #9 — 2026-12-01 — Final clean-up, and a run from a fresh copy

**Prompt (Vietnamese, summarized):** write down the parts of these documents that were mine to
fill in, and remove what the submission does not need, while the code keeps running as before.

**What the AI did:**
- Wrote the "My review" and "Changed / decided" lines of #1–#8 from the record of the sessions:
  only what I did, saw or decided.
- Finished `docs/AI_RETROSPECTIVE.md` from this log.
- Removed what the submission does not need: the working plan in Vietnamese (kept outside the
  project) and an unused screenshot; the README now shows the 32-channel screenshot.

**Agent checks** (a fresh copy of exactly the files to be submitted, with an empty database):
- `docker compose up -d --build` built and started the three services; `seed.py --count 4`
  registered four cameras and all four connected, cam03 included (its video has a keyframe
  every 10.4 s).
- `pytest`: 76 passed in 30 s; `ruff check`: clean; the web UI, with its full-screen code, and a
  camera snapshot (JPEG) are served.
- The copy was then removed and my own stack restarted: 32 of 32 cameras connected.

**My review:** Asked for this clean-up and for the code to keep running as before.

**Changed / decided:** The working plan stays out of the submission.

---

## #10 — 2026-12-01 — 32 cameras from the install guide; every camera state by hand

**Prompt (Vietnamese, summarized):** can the install guide start 32 cameras at once? Then: do
the documents have the commands to test every state of a camera?

**What the AI did:**
- Added `make up32` (build, make the sub-streams, register 32 cameras on them) and a choice of
  4 or 32 cameras in the README's Quick start, with the reason why 32 channels use the
  640 × 360 sub-streams on this laptop.
- Found that the documents showed the failures (`make chaos`, the demo script) but neither
  STOPPED nor a way to watch one camera's states, and wrote "Every state by hand" in the
  README: one camera followed in the backend log, each state reached with one command
  (disable and enable, kill its ffmpeg, a wrong path that opens an incident, the right URL
  back).
- Running those commands exposed three bugs in its own earlier code (below); the two in the
  backend now have regression tests that fail on the old code.

**Agent checks:**
- Fresh copy, empty database: `make up32` registered cam01–cam32 on their sub-streams, and all
  32 connected 16 s after the command (sub-streams already made; making them takes 84 s).
- The README commands, run verbatim on camera 2 of a fresh copy with 4 cameras: every state
  in the log with its reason, `INCIDENT_OPENED` 10 s after the wrong path, `INCIDENT_RESOLVED`
  1 s after the right URL was back.
- One viewer of camera 2 on the live 32-camera stack, fps changed back and forth: longest gap
  between two images 0.20–0.88 s over 4 changes before the fix, 0.20–0.21 s over 6 after
  (0.2 s is the frame interval at 5 fps).
- `pytest`: 78 passed, four full runs in a row and once more in the fresh copy; `ruff check`:
  clean.

**Problems found and how they were fixed:**
1. An incident never closed when a PATCH brought the stream back. The new ffmpeg connects
   while it waits to take over, when its state changes are not reported, and the takeover did
   not tell the alerts either. Seen on camera 2: stream back after 0.9 s, no
   `INCIDENT_RESOLVED` in the next 19 s, so the webhook would never hear of the recovery. The
   takeover now passes the new worker's state to the alerts.
2. Viewers waited for the old ffmpeg to exit before moving to the new one, although the README
   said they move as soon as its first image is out: up to 0.88 s without an image on the live
   stack, and up to the 2 s kill timeout when ffmpeg ignores SIGTERM. It was also why a timing
   test failed in 2 of 5 full runs. `stop()` now sends the viewers away before it stops
   ffmpeg.
3. `make chaos` stopped with HTTP 409 on a stack with 32 cameras: `bad-url` adds a test camera,
   and the limit is 32. It is now skipped, with the reason.

The first version of the new incident test was itself flaky: it polled for DISCONNECTED, a
state that can last only a few milliseconds; it now waits for `failed_attempts`. And after such
a fix, `CONFIG_APPLIED` said "without interruption" for a camera that had been down; it now
says "the stream is back".

**My review:** Asked whether the install guide could start 32 cameras at once, and whether the
documents had the commands to test every camera state.

**Changed / decided:** Wanted all 32 channels configurable straight from the install guide.

---

## #11 — 2026-12-02 — A simpler core: restart on new settings, incidents as events

**Prompt (Vietnamese, summarized):** remove what is unnecessary or complex, so that the codebase
stays close to the assignment and simple, while it still runs and stays correct. Of the three
levels the AI offered, I chose "simplify the core".

**What the AI did:**
- Mapped the code to the B1 requirements. Every part served a requirement or a bonus point; the
  two most complex parts served only the two bonus points, and both can be met more simply.
- New settings: replaced make-before-break with a restart. A new URL, size or fps now stops the
  camera's ffmpeg and starts a new one; the reconnect count is kept, the viewers stay connected
  and move to the new stream. The supervisor lost its pending workers, takeovers and the
  `CONFIG_APPLIED` event (261 → 171 lines). The two bugs of #10 were in this code.
- Incidents: removed the 10 s incident layer, the webhook and its receiver (`alerts.py`,
  `alert_sink.py`). Each drop was already an event in PostgreSQL (`STREAM_DOWN`,
  `CONNECT_FAILED`, with the reason) and a toast in the web UI, which meets "send an alert or
  save the event".
- Tests: removed the 3 alert tests and the 5 make-before-break tests, added one for the restart
  (a viewer follows it, the reconnect count is kept): 78 → 71. Updated `chaos.py` (the
  `reconfig` scenario now measures the restart), `soak.py`, `analyze_soak.py`, the architecture
  diagram, README, report, runbook and demo script. In all, 452 lines fewer in code, tests and
  scripts.

**Agent checks:**
- `pytest`: 71 passed, twice in a row; `ruff check`: clean.
- Live stack, camera 2, fps changed four times with one viewer: longest gap between two images
  1.5–3.2 s; `STREAM_STOPPED` "new settings", then `STREAM_UP` 1.3–3.0 s later.
- `make chaos` with 8 cameras on a fresh copy: detection 0.2–5.3 s, median recovery 2.0–3.7 s,
  new settings streaming again after 2.3 and 2.7 s (`docs/results/chaos.md`).
- `docs/RUNBOOK.md` top to bottom on a fresh copy with an empty database, in 4 min 55 s: every
  command ran; `make test` 71 passed; a new URL or new fps and size gave `STREAM_STOPPED`
  "new settings" and `STREAM_UP` about 1 s later; the result tables were updated from it.
- A 33-minute soak with the new code, 32 cameras, one viewer each: no unplanned `STREAM_DOWN` or
  `CONNECT_FAILED`; 3 fps changes streaming again after 1.9–2.1 s; container memory 1512–1540 MiB
  (`docs/results/soak.md`). It replaces the 29-minute run of the old code in the report.
- Report PDF rebuilt: still 2 pages.

**Problems found and how they were fixed:**
1. The first `make chaos` run counted 9 cameras in one scenario while 8 were registered; most
   likely a camera was added from outside during the run (the test stack answered on
   localhost:8000), but the stack was gone before it could be checked. The run was repeated, with
   the camera list printed at the end: 8 cameras throughout.

**My review:** Asked for this simplification and chose its scope among the three options.

**Changed / decided:** Simplicity over the two refinements of the bonus points: a pause of 2–3 s
when settings change, and alerts in the web UI instead of a webhook.

---

## #12 — 2026-12-02 — Final steps: plain-language retrospective, commit, the .zip

**Prompt (Vietnamese, summarized):** do the steps that were left for me, and write simply.

**What the AI did:**
- Rewrote `docs/AI_RETROSPECTIVE.md` in plain English (489 words), from the facts in this log,
  and added the simplification of #11. The wording is the AI's, at my request.
- Committed the work and built the submission with `git archive` from that commit.
- Unzipped it into an empty folder and ran `docs/RUNBOOK.md` from there, as a reviewer would.

**Agent checks:**
- The .zip: 1.6 MB, 89 files; no sample video, no `.env`, no `.git`, no personal notes;
  `videos/` holds only its README.
- From the unzipped copy, with an empty database: every runbook command ran, in 4 min 56 s;
  `make test` 71 passed; `ruff check` clean; every state as in the runbook tables.
- AI log #11 checked against the session record: its "My review" and "Changed / decided" lines
  match what I asked and chose.

**My review:** Asked the AI to finish the remaining steps, in simple words.

**Changed / decided:** The retrospective in plain English.

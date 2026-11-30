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
- `ffmpeg -h demuxer=rtsp`: `-timeout` is the socket I/O timeout in microseconds.
- VAAPI decode failed (no Intel VA driver on the host); `drawtext` with `%{localtime\:%T.%3N}`
  renders a millisecond clock; the i915 driver exposes `drm-engine-video` in `/proc/<pid>/fdinfo`.

**My review:** _TODO — re-run the decode benchmark inside the backend container; read the MDN
note on the per-host HTTP/1.1 connection limit; read Frigate's ffmpeg watchdog before citing it._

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

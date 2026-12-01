# Kế hoạch — B1: Hệ thống quản lý camera & streaming video

> Tài liệu làm việc (tiếng Việt). README, report và AI log để nộp viết bằng tiếng Anh.
> Stack: Python 3.13 · FastAPI · PostgreSQL 17 · Docker Compose · MediaMTX · FFmpeg.

## Tiến độ

| Giai đoạn | Mục tiêu | Trạng thái |
|---|---|---|
| 1 | RTSP giả lập, DB, CRUD API | ✅ stack Docker chạy, 29 test xanh trong container |
| 2 | Ingest worker, watchdog, reconnect, status | ✅ 8 kênh 10 fps, 60 test, chaos test 5 kịch bản |
| 3 | Đưa stream lên web + Grid UI | ✅ grid trong Chrome thật, FPS từng ô, độ trễ 2–10 ms, 69 test |
| 4 | Bonus, 32 kênh, benchmark, soak | ✅ make-before-break, cảnh báo + webhook, màn hình quản lý, 32 kênh, benchmark; VAAPI chưa làm |
| 5 | Đo lường, tài liệu, demo, nộp | ◐ report 2 trang + biểu đồ, references, kịch bản demo, AI log #7, nháp retrospective, UI toàn màn hình từng camera; còn: kiểm tra từ bản sao sạch, video, đóng gói .zip; soak 12 h (tuỳ chọn) |

Nộp bằng file .zip. Chỉ có một lượt nộp lại: chỉ dùng khi phát hiện lỗi tái lập.

## 0. Số liệu đo được (ảnh hưởng trực tiếp tới thiết kế)

| Hạng mục | Kết quả | Hệ quả |
|---|---|---|
| Máy | i7-1165G7 (4C/8T), RAM 14 GiB, Intel Iris Xe + MX330 (driver `nouveau`, không dùng được) | GPU dùng được = iGPU Intel (VAAPI) → stretch |
| Docker | 29.10.1 / Compose v5.8.1; user **chưa thuộc group `docker`** | `sudo usermod -aG docker $USER` rồi đăng nhập lại |
| 17 video B1 | H.264 High; đa số 1080p29.97 **12–21 Mbps**, clip 5–9 s, có audio AAC; GOP 1 s trừ `fall2` ≈ 10.4 s, `lpr` ≈ 4.2 s | Publisher bỏ audio (`-map 0:v:0`) |
| Chi phí 1 kênh — **đo lại trong container, luồng live** | 1080p ~20 Mbps: 35–50% 1 core; 720p60 12 Mbps: 34%; fall2 2.4 Mbps: 13–20%; 800×600 1 Mbps: 8.5% (8 kênh chạy cùng lúc). Tăng theo số kênh song song (44% → 61% khi 2 → 4 decoder) | Chi phí phụ thuộc bitrate + độ phân giải; không ngoại suy tuyến tính được → phải đo N kênh (benchmark) |
| `-threads 1` vs auto — **sửa kết luận cũ** | Live (container): 61% vs 65% (gần như như nhau). Con số 28% vs 53% đo lúc đầu là *throughput* file (decode nhanh nhất có thể), không phải luồng live | Vẫn dùng `-threads 1` (không trễ frame-thread, CPU/process dễ đo) nhưng **không** còn lý do "giảm nửa CPU" |
| FFmpeg trong image | backend: 7.1.5 (Debian trixie); rtsp-sim: 8.1.3 (Alpine) | Thông báo lỗi lấy từ bản 7.1.5 |
| FFmpeg RTSP | `-timeout` = socket I/O timeout (µs) (`ffmpeg -h demuxer=rtsp`) | `-timeout 5000000` |
| Frame đầu tiên | Kết nối mới: 1.3–2.3 s (GOP 1 s). `fall2`: **10.3 s** (reader lỡ keyframe đầu, chờ keyframe sau). Join giữa chừng `fall2`: 2.9–5.4 s | `FIRST_FRAME_TIMEOUT_S=15` (timeout 5 s sẽ báo lỗi giả) |
| Điểm nối vòng lặp | 3 luồng (có/không B-frame) đều 10.0–10.1 fps, khe lớn nhất 0.16 s trong 40 s | `STALL_TIMEOUT_S=5` không báo động giả |
| Kích thước JPEG 640×360 q5 | 29–32 KiB/frame → 10 fps ≈ 2.5 Mbit/s mỗi ô; 32 ô ≈ 79 Mbit/s mỗi người xem | Số liệu cho phần băng thông trong report |
| MediaMTX v1.21.4 | Bật sẵn server MoQ (tự sinh cert `auto.key`); Control API mặc định chỉ cho localhost | Tắt `moq`, `api`; gây lỗi bằng `docker compose pause/stop` |
| Giới hạn kênh | 10 POST đồng thời, MAX=3: có advisory lock → đúng 3; bỏ lock → **10** | Giữ `pg_advisory_xact_lock` (test `test_channel_limit_holds_under_concurrent_requests`) |
| Lỗi thật của FFmpeg 7.1.5 | Path sai trên MediaMTX → **400** (không phải 404); server im lặng → dòng cuối "Invalid data", nguyên nhân thật ("Connection timed out") nằm ở dòng trước; DNS → dòng cuối "Input/output error"; server đóng kết nối → exit 0 + dòng thống kê "frame=…" (in cả khi `-nostats`) | Phân loại quét toàn bộ stderr theo thứ tự ưu tiên; test dùng đúng các dòng thật |
| 8 kênh trong Docker | 8/8 CONNECTED, 10.0 fps/kênh; ffmpeg tổng 292% 1 core; host CPU 58% / 8 luồng; RAM container 569 MB (tổng RSS từng process 509 MB với 4 kênh — RSS đếm trùng thư viện dùng chung, cgroup chính xác hơn) | Số liệu cho report |
| Phát ảnh tới người xem | Bản đầu giữ nhịp riêng của người xem → mỗi người một độ trễ cố định 21–83 ms (tới 1 khung hình). Gửi ngay khi có ảnh + lịch neo → **p50 2–4 ms, p95 ≤ 10 ms**; 8 người xem tốn ~15% 1 core Python; CPU ffmpeg không đổi theo số người xem | Số liệu cho report (encode 1 lần, fan-out N lần) |
| Benchmark (`docs/results/bench-*.md`) | 1080p gốc: 12 kênh ổn (host 74%), **16 kênh bão hoà** (host 100%, ingest min 7.5 fps, người xem nhận 6.3 fps, p95 116 ms, không reconnect). Sub 360p: **32 kênh 10 fps**, host 34%, process API 49% 1 core, RAM container 1.3 GiB | Nút thắt 1: CPU decode; nút thắt 2: process API (Python, 1 core) khi ~80 kênh × 10 fps |
| Chaos test (`docs/results/`) | Phát hiện: stop 0.4 s, pause 5.2 s, kill 0.2 s, freeze 5.3 s. Hồi phục sau tinh chỉnh: stop median 4.1 s, kill 2.5 s, freeze 9.4 s | Tinh chỉnh từ số đo: `STABLE_AFTER_S` 60→10 (kill 19.6→2.4 s), `BACKOFF_MAX_S` 30→10 (stop median 12.2→4.1 s) |
| Đo latency | drawtext `%{localtime\:%T.%3N}` in đồng hồ ms (FFmpeg 8) | Thí nghiệm glass-to-glass |
| GPU stats | i915 có `drm-engine-video` trong `/proc/<pid>/fdinfo` (không cần root), 2 video engine | % GPU của các process ffmpeg khi bật VAAPI |

## 1. Kiến trúc

```
videos/*.mp4 ─► [rtsp-sim] MediaMTX + ffmpeg (-re -stream_loop -1 -c copy, on demand)
                  │ rtsp://rtsp-sim:8554/cam01…cam32  (RTSP/TCP)
                  ▼
[backend] FastAPI – 1 process asyncio (uvicorn --workers 1)
 ├─ REST /api/cameras (CRUD, status, events) ──────► [db] PostgreSQL
 ├─ StreamSupervisor: reconcile DB↔worker, watchdog, backoff
 │   └─ CameraWorker ×N = 1 ffmpeg subprocess / camera
 │        RTSP → decode → fps → scale → MJPEG → stdout pipe
 ├─ FrameHub: 1 slot "frame mới nhất" / camera (không queue)
 ├─ WS /ws/cameras/{id}/stream?fps=N  (throttle riêng từng ô)
 ├─ WS /ws/status  (status + metrics 1 Hz, alert tức thời)
 └─ static web UI
                  ▼
[browser] grid 2×2…6×6: badge · fps in/out · latency · uptime · FPS/ô
```

### 5 quyết định thiết kế (khung cho mục Design decisions của report)

1. **1 camera = 1 process ffmpeg** (decode/scale/JPEG chạy bằng C, Python chỉ chuyển byte). Cô lập lỗi (decoder treo → `kill -9`; thread Python thì không kill được), đa nhân thật (không GIL), đo CPU/RAM theo PID. Loại: `cv2.VideoCapture` hoặc PyAV trong thread của cùng một process (decoder treo hoặc crash thì không cô lập được; OpenCV ≥ 4.6 có `CAP_PROP_READ_TIMEOUT_MSEC` nhưng không giải quyết việc cô lập). Tham chiếu: Frigate NVR cũng chạy ffmpeg theo từng camera + watchdog (`CameraWatchdog`, đã kiểm tra, xem REFERENCES).
2. **1 event loop asyncio** cho mọi I/O (pipe, WS, DB); việc nặng ở process con. **`--workers 1` bắt buộc** (N worker = N bộ ffmpeg trùng nhau). Scale-out = shard camera ra nhiều instance.
3. **FPS từng ô = encode 1 lần, fan-out N lần**: JPEG encode 1 lần/camera ở `camera.fps`; mỗi WS subscriber có rate limiter riêng + *latest-frame-wins* (không queue → RAM có trần, client chậm chỉ nhận ít frame hơn). Đổi FPS ô bằng `{"fps": N}`, không reconnect. Hai tầng: `camera.fps` = ngân sách xử lý server (DB, hot-restart ffmpeg); tile fps = ngân sách băng thông người xem (localStorage). Hạ FPS sau decode **không giảm chi phí decode** (P-frame phụ thuộc frame trước) — muốn giảm phải dùng `-skip_frame nokey` hoặc HW decode.
4. **Watchdog theo frame + state machine**: không frame trong `STALL_TIMEOUT` = sự cố; `-timeout` RTSP chống treo socket; exit code + 20 dòng stderr cuối → `last_error`; exponential backoff + jitter. **DB chỉ ghi khi đổi trạng thái**; metric tần suất cao (fps, latency) giữ trong RAM.
5. **WebSocket binary (header 12 byte + JPEG)**, không MJPEG-over-HTTP: browser chỉ mở ~6 kết nối HTTP/1.1 mỗi host (MDN) → lưới `<img>` multipart treo từ ô thứ 7.

## 2. Phạm vi

- **MUST** (đề bắt buộc): RTSP loop, CRUD + status API, ingest, watchdog/reconnect/log/uptime, grid ≥ 4 ô (thiết kế tới 32), FPS từng ô, trạng thái + FPS/latency từng kênh, CPU/GPU/RAM, đủ tài liệu nộp.
- **SHOULD** (bonus + điểm chất lượng): hot-apply config, incident event + alert, UI quản lý camera, công cụ benchmark + soak test, unit test + chaos script.
- **COULD** (nếu còn giờ): VAAPI + % GPU, chế độ keyframe-only, đo glass-to-glass, availability %, CI chạy test tự động.

## 3. Kế hoạch theo giai đoạn

### Giai đoạn 1 — Nền móng: RTSP giả lập, DB, CRUD API
- [x] `sudo usermod -aG docker $USER` (group đã có; shell mới cần đăng nhập lại, tạm dùng `sg docker -c ...`)
- [x] Khung dự án; video mẫu không nằm trong mã nguồn (tài liệu công ty, 419 MB)
- [x] `scripts/gen_mediamtx.py` → `rtsp-sim/mediamtx.yml` (cam01..cam32, `runOnDemand`, `moq/api` tắt)
- [x] Compose: `rtsp-sim` (mediamtx 1.21.4-ffmpeg), `db` (postgres 17.12-alpine + healthcheck), `backend` (python 3.13.18-slim-trixie + ffmpeg, `init: true`, user non-root, log rotation)
- [x] Kiểm tra loop của `fall2`/`lpr`: không cần chuẩn hoá (10 fps đều qua điểm nối)
- [x] Backend: FastAPI app factory + lifespan, pydantic-settings, SQLAlchemy 2.1 async + asyncpg, Alembic migration `0001` (3 bảng, `alembic check` sạch)
- [x] CRUD API + validation + mask password + audit events + Swagger; `scripts/seed.py`
- [x] 29 test (pytest + httpx, trên PostgreSQL thật) xanh; ruff sạch
- [x] `docker compose up -d --build` → `make seed` → `make test` trong container (29/29)
- **DoD:** `docker compose up -d` → 4 luồng RTSP phát được; CRUD qua Swagger; test xanh ✅

### Giai đoạn 2 — Lõi ingest: worker, watchdog, reconnect, status
- [x] `CameraWorker` (`app/streaming/worker.py`): `asyncio.create_subprocess_exec`, `MjpegSplitter` (cắt ở mọi vị trí đều đúng), slot frame + `wait_frame()` (event thay thế mỗi frame), `RateMeter` 2 s, đọc stderr liên tục (pipe đầy sẽ chặn ffmpeg)
- [x] Watchdog = hạn chót của lần đọc tiếp theo, tính từ *frame hoàn chỉnh cuối*: `STALL_TIMEOUT_S=5`, `FIRST_FRAME_TIMEOUT_S=15`; chuyển DISCONNECTED **trước**, rồi mới SIGTERM → 2 s → SIGKILL; backoff full jitter, trần 10 s, reset sau 10 s ổn định (đã tinh chỉnh từ chaos test); `last_error` phân loại `unreachable / timeout / rtsp_error / invalid_data`, "killed by SIGKILL", "end of stream"
- [x] `StreamSupervisor`: reconcile level-triggered (API gọi `request_reconcile()`, chu kỳ 10 s), start lệch nhau 150 ms, worker chỉ rời dict khi đã dừng xong (sửa lỗi shutdown để lại ffmpeg mồ côi)
- [x] `StatusWriter`: queue + 1 task, upsert `camera_status` + insert `camera_events` khi đổi trạng thái; `last_frame_at` ghi khi chuyển trạng thái (không flush định kỳ — trạng thái live lấy từ RAM); log dạng `camera=N a -> b: lý do` (không dùng JSON: đủ đọc/grep)
- [x] API: status trong list/detail + `/status` + `/snapshot` (JPEG) + `/api/system/metrics` (psutil + cgroup; GPU "not used")
- [x] Test: 60 (unit + ffmpeg thật + supervisor + API), có test hồi quy chứng minh fail trên code cũ
- [x] `scripts/chaos.py`: 5 kịch bản (stop, pause, kill, freeze, bad-url) → `docs/results/chaos*.md`
- **DoD:** 8 camera CONNECTED, ingest fps ≈ cấu hình; mọi kịch bản lỗi tự hồi phục; `reconnect_count` + events đúng ✅

### Giai đoạn 3 — Stream lên web + Grid UI
- [x] WS stream (`app/streaming/viewer.py` + `app/api/live.py`): ảnh gửi **ngay khi ffmpeg ra ảnh**, người xem chậm hơn camera bỏ bớt ảnh (lịch gửi neo + nửa khung hình dung sai), người xem nghẽn nhận ảnh mới nhất, `{"fps": N}` có hiệu lực ngay ảnh kế tiếp, theo kịp worker bị thay; đóng 4404 khi camera không tồn tại
- [x] WS status: snapshot 1 Hz (cameras + metrics + `server_time`) + event đẩy ngay (supervisor có `subscribe()`); anyio task group cho mỗi kết nối
- [x] UI vanilla JS: layout 1×1…6×6 + phân trang; canvas + `createImageBitmap`, chỉ vẽ ảnh mới nhất; overlay tên, badge, in/out fps, latency (bù lệch đồng hồ), uptime, reconnects, CPU ffmpeg, lý do + đếm ngược retry; FPS từng ô (localStorage); WS tự reconnect; đóng stream khi tab ẩn; container query cho ô nhỏ
- [x] Header CPU/RAM/container/GPU/số kênh; panel event + toast **gộp theo nội dung** (sập cả server = 1 cảnh báo, không phải 8)
- [x] Verify: 2 người xem cùng camera 2 fps / 10 fps → nhận 1.99 / 9.95 fps, CPU ffmpeg không đổi; 8 người xem → 9.8–10 fps, p50 2–4 ms; Chrome headless (DevTools Protocol): pause rtsp-sim → cả 8 ô "Reconnecting" + 1 toast, unpause → xanh lại sau ~13 s (ảnh trong `docs/screenshots/`)
- **DoD:** 4+ ô live; đổi FPS từng ô; stop rtsp-sim → badge đổi ≤ 6 s rồi tự xanh ✅

### Giai đoạn 4 — Bonus + 32 kênh + công cụ đo
- [x] UI quản lý camera (dialog "Cameras": thêm/sửa/xoá/bật-tắt; URL có mật khẩu không bao giờ hiện/gửi lại; lỗi 409/422 hiện ngay) — kiểm tra bằng Chrome: thêm camera thứ 33 → "channel limit reached", sửa fps, xoá rồi thêm lại
- [x] Hot-apply make-before-break: ffmpeg mới chạy song song, người xem chuyển ngay khi có ảnh đầu (worker cũ dừng → `WorkerStopped` đánh thức người xem), giữ uptime; worker chờ/đang nghỉ không ghi trạng thái; `CONFIG_APPLIED` (took_s, seamless). Stack thật: 2.6/2.9 s, luôn "connected" (mục tiêu < 2 s chưa đạt — thời gian là ffmpeg mới kết nối + keyframe, nhưng không mất hình)
- [x] Alert: `INCIDENT_OPENED/RESOLVED` sau `ALERT_AFTER_S`=10 s (chớp tắt ngắn hơn chỉ vào log), webhook JSON (`ALERT_WEBHOOK_URL`, timeout 2 s, thử lại 1 lần) + `scripts/alert_sink.py`. Stack thật: tắt rtsp-sim 25 s → 32 incident mở + 32 đóng, sink nhận 64 lời gọi
- [x] `scripts/make_substreams.sh` (`make substreams`, chạy bằng image backend: 17 file trong 84 s) → `camNN_sub`; 32 camera; grid 6×6 trong Chrome
- [x] `backend/scripts/bench.py` (`make bench`, chạy trong mạng compose bằng image backend) → `docs/results/bench-*.md/.csv`. Biểu đồ: trong report (giai đoạn 5)
- [ ] *(Stretch)* VAAPI: chưa làm — GPU hiện "not used"; ghi vào Limitations (làm nếu còn thời gian)
- [x] Soak 12 h (`backend/scripts/soak.py`, container `soak`, 32 kênh sub, người xem 5 fps, đổi fps 10 phút/lần, tắt-bật camera 30 phút/lần) → `docs/results/soak.csv`, phân tích ở giai đoạn 5
- [x] UI: con trỏ pointer cho mọi nút và ô chọn; nút ⛶ hoặc nhấp đúp vào hình → camera đó toàn màn hình (Fullscreen API; trình duyệt không cho phép thì ô phủ kín cửa sổ, Esc để thoát). Kiểm tra bằng Chrome headless với chuột thật (DevTools `Input.dispatchMouseEvent`)
- **DoD:** 32 kênh hiển thị; có CSV ✅ (biểu đồ: giai đoạn 5)

### Giai đoạn 5 — Đo lường, tài liệu, demo, tái lập, nộp
- [ ] Phân tích soak: `scripts/analyze_soak.py` → `docs/results/soak.md` (xu hướng RAM MiB/h sau giờ đầu; mọi lần đổi fps đều liền mạch; mọi lần tắt-bật đều lên lại; không có sự cố ngoài kế hoạch) + câu trong report. Bản đầu chỉ đổi fps thật 16 lần rồi lặp lại giá trị cũ (đã sửa); bản chạy lại dừng sau 38 phút theo yêu cầu (không có sự cố ngoài kế hoạch, RAM không tăng dần). Report đang dùng 29 phút đã ghi trong `soak.csv`; chạy 12 h là tuỳ chọn (nếu chạy: `scripts/analyze_soak.py` rồi thay câu trong report)
- [ ] *(Tuỳ chọn)* glass-to-glass: kênh đồng hồ (`testsrc2` + drawtext `%T.%3N`, chạy bằng image backend vì có font; verify `%3N` trên FFmpeg của container) → 10 ảnh chụp, mean/p95
- [x] Report EN 2 trang A4 (`docs/REPORT.md` → `scripts/build_report.py` → `docs/REPORT.pdf`), biểu đồ benchmark (`scripts/plot_results.py`), sơ đồ kiến trúc; README (mục Documents); AI log #6; references (29 nguồn, đã kiểm từng link bằng curl); nháp AI retrospective (**phải tự viết lại**)
- [ ] Video demo 3–5 phút — kịch bản: `docs/DEMO.md`
- [ ] Bản sao sạch: tạo .zip mã nguồn (không kèm video, `.env`) → giải nén ra thư mục mới → `docker compose down -v` → làm đúng theo README → sửa chỗ thiếu → tạo .zip cuối → nộp

## 4. Đặc tả kỹ thuật

**Ingest** — đã chạy thử trên simulator:
```bash
ffmpeg -hide_banner -loglevel warning -nostdin \
  -rtsp_transport tcp -timeout 5000000 \
  -fflags nobuffer -flags low_delay -threads 1 \
  -i rtsp://rtsp-sim:8554/cam01 \
  -an -vf "fps=10,scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2" \
  -c:v mjpeg -q:v 5 -f image2pipe pipe:1
```

**API** (✅ = xong)

| Method | Path | Ghi chú |
|---|---|---|
| POST / GET | `/api/cameras` ✅ | tạo → worker start ngay (reconcile) / danh sách kèm status live |
| GET / PATCH / DELETE | `/api/cameras/{id}` ✅ | PATCH url/size/fps → ffmpeg mới thay ffmpeg cũ (make-before-break); DELETE → stop worker |
| GET | `/api/events`, `/api/cameras/{id}/events` ✅ | lịch sử, mới nhất trước |
| GET | `/api/health` ✅ | readiness |
| GET | `/api/cameras/{id}/status` ✅ | state, uptime_s, ingest_fps, reconnect_count, failed_attempts, next_retry_at, last_error, source_info, process (pid, cpu%, rss) |
| GET | `/api/cameras/{id}/snapshot` ✅ | JPEG mới nhất (header `X-Frame-Seq`, `X-Frame-Timestamp`) |
| GET | `/api/system/metrics` ✅ | CPU/RAM host, RAM container (cgroup), backend + ffmpeg, GPU (chưa dùng), số kênh theo state |
| WS | `/ws/cameras/{id}/stream?fps=N`, `/ws/status` ✅ | frame; status + alert |

**DB** (✅ migration `0001`): `cameras` (cấu hình mong muốn) · `camera_status` (trạng thái quan sát, FK CASCADE) · `camera_events` (log append-only, **không FK** để lịch sử sống sót khi xoá camera).

**State machine**
```
CONNECTING ─frame đầu─► CONNECTED ─(không frame > 5s | ffmpeg exit)─► DISCONNECTED
                           ▲                                             │ chờ backoff
                           └── frame đầu ≤ 15s ── RECONNECTING ◄─────────┘ 1,2,4…30s
                               (reconnect +1)      │ fail → DISCONNECTED
(mọi trạng thái) ─enabled=false / DELETE─► STOPPED
```

**WS protocol** (✅): server → client `struct.pack("<Id", seq, ts_ms)` (12 byte) + JPEG; client → server `{"fps": 5}`; latency = `Date.now() + clock_offset − ts_ms` sau khi vẽ (clock_offset từ `server_time` của `/ws/status`).

Vòng gửi cho một người xem (`app/streaming/viewer.py`, bản cuối sau khi đo):
```python
frame = await worker.wait_frame(last_seq)        # đánh thức khi ffmpeg ra ảnh mới (không queue)
period = 1 / pace.fps                            # đọc mỗi lần: đổi FPS có hiệu lực ngay
due = last_sent + period
if now + 0.5 / camera_fps < due:                 # sớm quá với người xem này → bỏ ảnh
    continue
await send(header + frame.jpeg)                  # gửi ngay khi có ảnh: không cộng thêm độ trễ
last_sent = due if now - due < period else now   # lịch neo; sau khoảng trống thì bắt đầu lại
```
Bản đầu (ngủ tới lượt rồi lấy ảnh mới nhất) giữ nhịp riêng của người xem → độ trễ cố định 21–83 ms tuỳ thời điểm kết nối; bản cuối: p50 2–4 ms.

## 5. Đo lường & kịch bản lỗi

| Run | Nguồn | N kênh | Mục đích |
|---|---|---|---|
| A | 1080p gốc 12–21 Mbps | 4 / 8 / 12 / 16 | điểm gãy CPU |
| B | sub-stream 360p | 16 / 32 | chứng minh 32 kênh |
| C *(stretch)* | 1080p + VAAPI | 8 / 16 / 32 | CPU vs GPU |
| D | soak 12 h | 32 (B), đổi fps + tắt-bật camera định kỳ | leak RAM, độ bền |

Mỗi run: warm-up 30 s, đo 120 s. Ghi: ingest fps từng kênh, fps tới client, latency p50/p95, CPU tổng + theo container (`docker stats`) + từng ffmpeg, RSS, RAM host, GPU%, kích thước JPEG. Bench bằng client headless (tách chi phí render browser); cắm sạc, chế độ Performance, đóng app nặng; lưu `lscpu`, `free -h`, version Docker/FFmpeg vào `docs/results/env.txt`.

| # | Cách tạo | Mô phỏng | Kỳ vọng |
|---|---|---|---|
| 1 | `docker compose stop rtsp-sim` | server chết | DISCONNECTED ≤ 6 s → RECONNECTING + backoff → `start` → CONNECTED, reconnect +1 |
| 2 | `docker compose pause rtsp-sim` | TCP mở nhưng không data | chỉ watchdog/`-timeout` bắt được — test giá trị nhất |
| 3 | `kill -9` một ffmpeg trong backend | decoder crash | phát hiện exit ngay, reconnect |
| 4 | `kill -STOP` một ffmpeg | decoder treo | SIGTERM vô hiệu với process bị STOP → sau 5 s leo thang SIGKILL → restart |
| 5 | URL `…/notexist` | cấu hình sai | RECONNECTING, `last_error` **400** (MediaMTX), backoff tăng tới trần, 1 event |
| 6 | PATCH fps/resolution khi đang xem | hot reconfig | áp dụng < 2 s, không mất hình |

Kết quả đo thật (1–5): `docs/results/chaos.md` (+ 2 lần chạy trước khi tinh chỉnh). Ghi chú: SIGKILL cũng cần cho ffmpeg đang bị chặn ở thao tác đọc mạng (kịch bản pause: 4/8 process bỏ qua SIGTERM).

## 6. Nộp bài

- **Report (EN, ≤ 2 trang):** phân tích vấn đề → kiến trúc → 5 quyết định + trade-off → kết quả đo (bảng + 1–2 biểu đồ + cấu hình máy) → vận hành & mở rộng (đứt stream, decoder treo, RAM tăng, nút thắt 8→80 kênh: 30–40%/kênh × 80 ≈ 24–32 core → **CPU decode là nút thắt đầu tiên**; tiếp theo ingest 80 × 12–21 Mbps ≈ 1–1.7 Gbps, băng thông JPEG ~2.5 Mbit/s/ô, event loop Python; giải pháp: HW decode, sub-stream, keyframe-only, chỉ decode kênh đang xem, WebRTC passthrough, shard nhiều node) → hạn chế & hướng cải thiện.
- **Video demo:** compose up → đăng ký camera qua Swagger → grid 4 ô, đổi FPS từng ô → pause rtsp-sim (badge + toast) → unpause (reconnect +1) → `kill -STOP` decoder → đổi resolution khi đang chạy → grid 32 kênh + metrics.
- **AI log:** `docs/AI_LOG.md` — mỗi mục: prompt, AI làm gì, **mình verify bằng lệnh/output nào**, mình sửa gì.

## 7. Rủi ro

| Rủi ro | Giảm thiểu |
|---|---|
| Lõi ingest trễ | Bản tối giản trước: 1 worker không watchdog → watchdog → reconnect |
| Laptop không gánh 32 kênh 1080p | Sub-stream 360p + mô hình capacity từ số đo, nói rõ trong report |
| CPU throttle / RAM chật | Cắm sạc, Performance, đóng app; ghi tần số CPU khi đo |
| VAAPI tốn thời gian | Timebox 3 h, fallback N/A |
| Người chấm dùng Mac/Windows | Không `network_mode: host`; image multi-arch (đã kiểm tra mediamtx: amd64/arm64/arm); GPU ở file override; README có lệnh thay Makefile |

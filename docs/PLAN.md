# Kế hoạch 5 ngày — B1: Hệ thống quản lý camera & streaming video

> Tài liệu làm việc (tiếng Việt). README, report và AI log để nộp viết bằng tiếng Anh.
> Stack: Python 3.13 · FastAPI · PostgreSQL 17 · Docker Compose · MediaMTX · FFmpeg.
> Cập nhật lần cuối: 30/11/2026 (cuối Ngày 1).

## Tiến độ

| Ngày | Ngày tháng | Mục tiêu | Trạng thái |
|---|---|---|---|
| 1 | T2 30/11 | RTSP giả lập, DB, CRUD API | ✅ code + test xong, đã kiểm chứng ngoài Docker · ⏳ chạy `docker compose up` sau khi có quyền Docker |
| 2 | T3 01/12 | Ingest worker, watchdog, reconnect, status | ☐ |
| 3 | T4 02/12 | Đưa stream lên web + Grid UI | ☐ |
| 4 | T5 03/12 | Bonus, 32 kênh, benchmark, soak | ☐ |
| 5 | T6 04/12 | Đo lường, tài liệu, demo, nộp | ☐ |

Dự phòng 05–07/12 (hạn 7 ngày): chỉ dùng lượt nộp lại duy nhất khi phát hiện lỗi tái lập.

## 0. Số liệu đo được (ảnh hưởng trực tiếp tới thiết kế)

| Hạng mục | Kết quả | Hệ quả |
|---|---|---|
| Máy | i7-1165G7 (4C/8T), RAM 14 GiB, Intel Iris Xe + MX330 (driver `nouveau`, không dùng được) | GPU dùng được = iGPU Intel (VAAPI) → stretch |
| Docker | 29.10.1 / Compose v5.8.1; user **chưa thuộc group `docker`** | `sudo usermod -aG docker $USER` rồi đăng nhập lại |
| 17 video B1 | H.264 High; đa số 1080p29.97 **12–21 Mbps**, clip 5–9 s, có audio AAC; GOP 1 s trừ `fall2` ≈ 10.4 s, `lpr` ≈ 4.2 s | Publisher bỏ audio (`-map 0:v:0`) |
| Chi phí 1 kênh (sofa.mp4 1080p 21 Mbps → fps 10 + scale 640×360 + MJPEG) | **28% 1 core với `-threads 1`**, 53% với threads auto | 1 thread/kênh, song song bằng nhiều process; laptop ~12–16 kênh 1080p gốc → 32 kênh cần sub-stream 360p hoặc VAAPI |
| FFmpeg RTSP | `-timeout` = socket I/O timeout (µs) (`ffmpeg -h demuxer=rtsp`) | `-timeout 5000000` |
| Frame đầu tiên (Ngày 1) | Kết nối mới: 1.3–2.3 s (GOP 1 s). `fall2`: **10.3 s** (reader lỡ keyframe đầu, chờ keyframe sau). Join giữa chừng `fall2`: 2.9–5.4 s | `FIRST_FRAME_TIMEOUT_S=15` (timeout 5 s sẽ báo lỗi giả) |
| Điểm nối vòng lặp (Ngày 1) | 3 luồng (có/không B-frame) đều 10.0–10.1 fps, khe lớn nhất 0.16 s trong 40 s | `STALL_TIMEOUT_S=5` không báo động giả |
| Kích thước JPEG 640×360 q5 (Ngày 1) | 29–32 KiB/frame → 10 fps ≈ 2.5 Mbit/s mỗi ô; 32 ô ≈ 79 Mbit/s mỗi người xem | Số liệu cho phần băng thông trong report |
| MediaMTX v1.21.4 (Ngày 1) | Bật sẵn server MoQ (tự sinh cert `auto.key`); Control API mặc định chỉ cho localhost | Tắt `moq`, `api`; gây lỗi bằng `docker compose pause/stop` |
| Giới hạn kênh (Ngày 1) | 10 POST đồng thời, MAX=3: có advisory lock → đúng 3; bỏ lock → **10** | Giữ `pg_advisory_xact_lock` (test `test_channel_limit_holds_under_concurrent_requests`) |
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

1. **1 camera = 1 process ffmpeg** (decode/scale/JPEG chạy bằng C, Python chỉ chuyển byte). Cô lập lỗi (decoder treo → `kill -9`; thread Python thì không kill được), đa nhân thật (không GIL), đo CPU/RAM theo PID. Loại: `cv2.VideoCapture` (khó đặt read-timeout, buffer nội bộ, treo không kill được), PyAV trong thread. Tham chiếu: Frigate NVR (open source) cũng chạy ffmpeg theo từng camera + watchdog — đọc source/docs trước khi trích dẫn.
2. **1 event loop asyncio** cho mọi I/O (pipe, WS, DB); việc nặng ở process con. **`--workers 1` bắt buộc** (N worker = N bộ ffmpeg trùng nhau). Scale-out = shard camera ra nhiều instance.
3. **FPS từng ô = encode 1 lần, fan-out N lần**: JPEG encode 1 lần/camera ở `camera.fps`; mỗi WS subscriber có rate limiter riêng + *latest-frame-wins* (không queue → RAM có trần, client chậm chỉ nhận ít frame hơn). Đổi FPS ô bằng `{"fps": N}`, không reconnect. Hai tầng: `camera.fps` = ngân sách xử lý server (DB, hot-restart ffmpeg); tile fps = ngân sách băng thông người xem (localStorage). Hạ FPS sau decode **không giảm chi phí decode** (P-frame phụ thuộc frame trước) — muốn giảm phải dùng `-skip_frame nokey` hoặc HW decode.
4. **Watchdog theo frame + state machine**: không frame trong `STALL_TIMEOUT` = sự cố; `-timeout` RTSP chống treo socket; exit code + 20 dòng stderr cuối → `last_error`; exponential backoff + jitter. **DB chỉ ghi khi đổi trạng thái**; metric tần suất cao (fps, latency) giữ trong RAM.
5. **WebSocket binary (header 16 byte + JPEG)**, không MJPEG-over-HTTP: browser chỉ mở ~6 kết nối HTTP/1.1 mỗi host (MDN) → lưới `<img>` multipart treo từ ô thứ 7.

## 2. Phạm vi

- **MUST** (đề bắt buộc): RTSP loop, CRUD + status API, ingest, watchdog/reconnect/log/uptime, grid ≥ 4 ô (thiết kế tới 32), FPS từng ô, trạng thái + FPS/latency từng kênh, CPU/GPU/RAM, đủ tài liệu nộp.
- **SHOULD** (bonus + điểm chất lượng): hot-apply config, incident event + alert, UI quản lý camera, công cụ benchmark + soak test, unit test + chaos script.
- **COULD** (nếu còn giờ): VAAPI + % GPU, chế độ keyframe-only, đo glass-to-glass, availability %, GitHub Actions CI.

## 3. Kế hoạch theo ngày

### Ngày 1 (30/11) — Nền móng: RTSP giả lập, DB, CRUD API
- [ ] `sudo usermod -aG docker $USER` → đăng xuất/đăng nhập → `docker ps` chạy được
- [ ] Trả lời ORBRO: dự kiến nộp **04/12/2026**
- [x] Skeleton repo, `.gitignore` (không commit video — tài liệu công ty, 419 MB)
- [x] `scripts/gen_mediamtx.py` → `rtsp-sim/mediamtx.yml` (cam01..cam32, `runOnDemand`, `moq/api` tắt)
- [x] Compose: `rtsp-sim` (mediamtx 1.21.4-ffmpeg), `db` (postgres 17.12-alpine + healthcheck), `backend` (python 3.13.18-slim-trixie + ffmpeg, `init: true`, user non-root, log rotation)
- [x] Kiểm tra loop của `fall2`/`lpr`: không cần chuẩn hoá (10 fps đều qua điểm nối)
- [x] Backend: FastAPI app factory + lifespan, pydantic-settings, SQLAlchemy 2.1 async + asyncpg, Alembic migration `0001` (3 bảng, `alembic check` sạch)
- [x] CRUD API + validation + mask password + audit events + Swagger; `scripts/seed.py`
- [x] 29 test (pytest + httpx, trên PostgreSQL thật) xanh; ruff sạch
- [ ] `docker compose up -d --build` → `make seed` → `make test` trong container
- **DoD:** `docker compose up -d` → 4 luồng RTSP phát được; CRUD qua Swagger; test xanh

### Ngày 2 (01/12) — Lõi ingest: worker, watchdog, reconnect, status *(ngày quan trọng nhất)*
- [ ] `CameraWorker`: `asyncio.create_subprocess_exec`, `MjpegSplitter` (`FFD8…FFD9`, xử lý frame bị cắt giữa 2 chunk, giới hạn buffer), slot frame + `asyncio.Condition`, FPS meter cửa sổ trượt, stderr ring buffer
- [ ] State machine + watchdog (tick 1 s): `STALL_TIMEOUT_S=5`, `FIRST_FRAME_TIMEOUT_S=15` (đo: fall2 10.3 s); stop = SIGTERM → 2 s → SIGKILL; backoff `min(30, 2^n)` s + full jitter, reset sau 60 s ổn định; phân loại `last_error` (refused / 404 / 401 / timeout / dữ liệu hỏng)
- [ ] `StreamSupervisor`: start lệch nhau ~150 ms, `apply()` khi CRUD, reconcile 10 s/lần, graceful shutdown
- [ ] Ghi DB qua queue + writer task: upsert `camera_status`, insert `camera_events` chỉ khi transition; `last_frame_at` flush 10 s/lần; log JSON (`camera_id`, `state`, `reason`)
- [ ] API status (gộp vào list/detail + `/api/cameras/{id}/status`); metrics: psutil (CPU/RAM host, memory cgroup, CPU/RSS từng ffmpeg); GPU tạm "N/A (software decode)"
- [ ] Chạy 6 kịch bản lỗi (mục 5), ghi thời gian phát hiện/hồi phục; unit test splitter/backoff/state machine
- **DoD:** 8 camera CONNECTED, ingest fps ≈ cấu hình; mọi kịch bản lỗi tự hồi phục; `reconnect_count` + events đúng

### Ngày 3 (02/12) — Stream lên web + Grid UI
- [ ] WS stream (vòng subscriber ở mục 4), nhận `{"fps": N}`, dọn task khi đóng
- [ ] WS status: snapshot 1 Hz + push event ngay
- [ ] UI vanilla JS (không build step): layout 2×2/3×3/4×4/6×6 + phân trang; `<img>` + blob URL (**`URL.revokeObjectURL`** để không leak) hoặc canvas + `createImageBitmap`; overlay tên, badge xanh/đỏ/vàng, fps in/out, latency, uptime, reconnects, CPU ffmpeg; dropdown FPS (localStorage); WS tự reconnect; dừng khi tab ẩn
- [ ] Header CPU/RAM/GPU/số kênh; panel event + toast
- [ ] Verify: cùng camera, ô A 2 fps / ô B 15 fps → fps out đúng từng ô, CPU server không đổi
- **DoD:** 4+ ô live; đổi FPS từng ô; stop rtsp-sim → badge đổi ≤ 6 s rồi tự xanh

### Ngày 4 (03/12) — Bonus + 32 kênh + công cụ đo
- [ ] UI quản lý camera (bảng + form thêm/sửa/xoá/bật-tắt)
- [ ] Hot-apply: PATCH fps/resolution/url → make-before-break → event `CONFIG_APPLIED` + thời gian áp dụng
- [ ] Alert: `INCIDENT_OPENED/RESOLVED` (debounce ≥ N s), toast UI, webhook tuỳ chọn (`ALERT_WEBHOOK_URL`, timeout 2 s) + endpoint sink để demo
- [ ] `scripts/make_substreams.sh` → bản 640×360 (GOP 1 s, ~800 kbps, không audio) ở `camXX_sub`; seed 32 camera; grid 6×6
- [ ] `scripts/bench.py` (N client WS headless → CSV) + `scripts/plot.py`; chạy ma trận đo (mục 5)
- [ ] *(Stretch, timebox 3 h)* VAAPI: `docker-compose.vaapi.yml` (`/dev/dri/renderD128`, `intel-media-va-driver`), `HWACCEL=vaapi`; GPU% từ delta `drm-engine-video`. Không xong → GPU "N/A" + ghi vào Limitations
- [ ] Tối: soak test qua đêm (16 kênh gốc hoặc 32 kênh sub, chaos 10 phút/lần)
- **DoD:** 32 kênh hiển thị; có CSV + biểu đồ; soak đang chạy

### Ngày 5 (04/12) — Đo lường, tài liệu, demo, tái lập, nộp
- [ ] Phân tích soak: độ dốc RSS (MB/h), số reconnect = số lỗi đã bơm, không kênh nào kẹt
- [ ] *(Tuỳ chọn)* glass-to-glass: kênh đồng hồ (`testsrc2` + drawtext `%T.%3N`, chạy bằng image backend vì có font; verify `%3N` trên FFmpeg của container) → 10 ảnh chụp, mean/p95
- [ ] Report (EN, ≤ 2 trang), README, AI log, AI retrospective (300–500 từ), references (URL + ngày truy cập)
- [ ] Video demo 3–5 phút
- [ ] Clone sạch → `docker compose down -v` → làm đúng theo README → sửa chỗ thiếu → tag `v1.0` → nộp

## 4. Đặc tả kỹ thuật

**Ingest (Ngày 2)** — đã chạy thử trên simulator ngày 30/11:
```bash
ffmpeg -hide_banner -loglevel warning -nostdin \
  -rtsp_transport tcp -timeout 5000000 \
  -fflags nobuffer -flags low_delay -threads 1 \
  -i rtsp://rtsp-sim:8554/cam01 \
  -an -vf "fps=10,scale=640:360:force_original_aspect_ratio=decrease:force_divisible_by=2" \
  -c:v mjpeg -q:v 5 -f image2pipe pipe:1
```

**API** (✅ = xong Ngày 1)

| Method | Path | Ghi chú |
|---|---|---|
| POST / GET | `/api/cameras` ✅ | tạo (→ start worker từ Ngày 2) / danh sách (+ status live từ Ngày 2) |
| GET / PATCH / DELETE | `/api/cameras/{id}` ✅ | PATCH → hot-apply (Ngày 4); DELETE → stop worker |
| GET | `/api/events`, `/api/cameras/{id}/events` ✅ | lịch sử, mới nhất trước |
| GET | `/api/health` ✅ | readiness |
| GET | `/api/cameras/{id}/status` | state, uptime_s, ingest_fps, last_frame_age_ms, reconnect_count, last_error, cpu% |
| GET | `/api/system/metrics` | CPU, RAM, GPU |
| WS | `/ws/cameras/{id}/stream?fps=N`, `/ws/status` | frame; status + alert |

**DB** (✅ migration `0001`): `cameras` (cấu hình mong muốn) · `camera_status` (trạng thái quan sát, FK CASCADE) · `camera_events` (log append-only, **không FK** để lịch sử sống sót khi xoá camera).

**State machine**
```
CONNECTING ─frame đầu─► CONNECTED ─(không frame > 5s | ffmpeg exit)─► DISCONNECTED
                           ▲                                             │ chờ backoff
                           └── frame đầu ≤ 15s ── RECONNECTING ◄─────────┘ 1,2,4…30s
                               (reconnect +1)      │ fail → DISCONNECTED
(mọi trạng thái) ─enabled=false / DELETE─► STOPPED
```

**WS protocol**: server → client `struct.pack("<IdI", seq, ts_ms, camera_id)` (16 byte) + JPEG; client → server `{"fps": 5}`; latency = `Date.now() − ts_ms` sau khi vẽ.
```python
async def pump(ws, worker, sub):                 # sub.period do task nhận message cập nhật
    last_seq, next_t = -1, time.monotonic()
    while True:
        await worker.wait_newer(last_seq)        # asyncio.Condition, không queue
        if (d := next_t - time.monotonic()) > 0:
            await asyncio.sleep(d)               # throttle theo FPS của ô
        f = worker.latest                        # latest-frame-wins
        await ws.send_bytes(HDR.pack(f.seq, f.ts_ms, worker.id) + f.jpeg)
        last_seq = f.seq
        next_t = max(next_t + sub.period, time.monotonic())
```

## 5. Đo lường & kịch bản lỗi

| Run | Nguồn | N kênh | Mục đích |
|---|---|---|---|
| A | 1080p gốc 12–21 Mbps | 4 / 8 / 12 / 16 | điểm gãy CPU |
| B | sub-stream 360p | 16 / 32 | chứng minh 32 kênh |
| C *(stretch)* | 1080p + VAAPI | 8 / 16 / 32 | CPU vs GPU |
| D | soak qua đêm | 16 (A) hoặc 32 (B) + chaos | leak RAM, độ bền |

Mỗi run: warm-up 30 s, đo 120 s. Ghi: ingest fps từng kênh, fps tới client, latency p50/p95, CPU tổng + theo container (`docker stats`) + từng ffmpeg, RSS, RAM host, GPU%, kích thước JPEG. Bench bằng client headless (tách chi phí render browser); cắm sạc, chế độ Performance, đóng app nặng; lưu `lscpu`, `free -h`, version Docker/FFmpeg vào `docs/results/env.txt`.

| # | Cách tạo | Mô phỏng | Kỳ vọng |
|---|---|---|---|
| 1 | `docker compose stop rtsp-sim` | server chết | DISCONNECTED ≤ 6 s → RECONNECTING + backoff → `start` → CONNECTED, reconnect +1 |
| 2 | `docker compose pause rtsp-sim` | TCP mở nhưng không data | chỉ watchdog/`-timeout` bắt được — test giá trị nhất |
| 3 | `kill -9` một ffmpeg trong backend | decoder crash | phát hiện exit ngay, reconnect |
| 4 | `kill -STOP` một ffmpeg | decoder treo | SIGTERM vô hiệu với process bị STOP → sau 5 s leo thang SIGKILL → restart |
| 5 | URL `…/notexist` | cấu hình sai | RECONNECTING, `last_error` 404, backoff tăng tới 30 s |
| 6 | PATCH fps/resolution khi đang xem | hot reconfig | áp dụng < 2 s, không mất hình |

## 6. Nộp bài

- **Report (EN, ≤ 2 trang):** phân tích vấn đề → kiến trúc → 5 quyết định + trade-off → kết quả đo (bảng + 1–2 biểu đồ + cấu hình máy) → vận hành & mở rộng (đứt stream, decoder treo, RAM tăng, nút thắt 8→80 kênh: 28%/kênh × 80 ≈ 22 core → **CPU decode là nút thắt đầu tiên**; tiếp theo ingest 80 × 12–21 Mbps ≈ 1–1.7 Gbps, băng thông JPEG ~2.5 Mbit/s/ô, event loop Python; giải pháp: HW decode, sub-stream, keyframe-only, chỉ decode kênh đang xem, WebRTC passthrough, shard nhiều node) → hạn chế & hướng cải thiện.
- **Video demo:** compose up → đăng ký camera qua Swagger → grid 4 ô, đổi FPS từng ô → pause rtsp-sim (badge + toast) → unpause (reconnect +1) → `kill -STOP` decoder → đổi resolution khi đang chạy → grid 32 kênh + metrics.
- **AI log:** `docs/AI_LOG.md` — mỗi mục: prompt, AI làm gì, **mình verify bằng lệnh/output nào**, mình sửa gì.

## 7. Rủi ro

| Rủi ro | Giảm thiểu |
|---|---|
| Ngày 2 trễ | Bản tối giản trước: 1 worker không watchdog → watchdog → reconnect |
| Laptop không gánh 32 kênh 1080p | Sub-stream 360p + mô hình capacity từ số đo, nói rõ trong report |
| CPU throttle / RAM chật | Cắm sạc, Performance, đóng app; ghi tần số CPU khi đo |
| VAAPI tốn thời gian | Timebox 3 h, fallback N/A |
| Người chấm dùng Mac/Windows | Không `network_mode: host`; image multi-arch (đã kiểm tra mediamtx: amd64/arm64/arm); GPU ở file override; README có lệnh thay Makefile |

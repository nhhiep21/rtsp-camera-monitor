> Run 1, before tuning: stable_after_s=60, backoff_max_s=30 (the backoff was not reset between incidents
> less than 60 s apart, so later recoveries waited for long backoff delays). See chaos-run2-backoff-max-30s.md and chaos.md.

# Fault injection, 2026-11-30 14:09 +07

`python3 scripts/chaos.py`. Times are min / median / max over the affected cameras;
rtsp-sim outages last 10 s. Detection is measured from the fault, recovery from
the fix (stop, pause) or from the fault (kill, freeze: the backend heals by itself).

| Scenario | Cameras | Detected after | Recovered after | Reconnects | Recorded error |
|---|---|---|---|---|---|
| RTSP server down: `docker compose stop rtsp-sim` | 8 | 0.5 / 0.5 / 0.5 s | 1.6 / 5.8 / 27.9 s | 8 | unreachable: Failed to resolve hostname rtsp-sim: Temporary failure in name resolution (x8) |
| server frozen, TCP stays open: `docker compose pause rtsp-sim` | 8 | 5.1 / 5.1 / 5.3 s | 1.5 / 6.7 / 24.2 s | 8 | stalled: no image for 5 s (x8) |
| decoder crash: `kill -KILL` one ffmpeg | 1 | 0.4 s | 19.6 s | 1 | ffmpeg exited (code -9):         cpb: bitrate max/min/avg: 0/0/200000 buffer size: 0 vbv_delay: N/A |
| decoder hang: `kill -STOP` one ffmpeg | 1 | 5.3 s | 26.0 s | 1 | stalled: no image for 5 s |
| wrong RTSP path registered | 1 | 0.2 s | n/a (stays down) | 5 failed attempts, 1 event logged | rtsp_error: Server returned 400 Bad Request |

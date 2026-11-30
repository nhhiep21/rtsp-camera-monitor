> Run 2: stable_after_s=10, backoff_max_s=30, scenarios 15 s apart. Fast-failing attempts
> (DNS error while rtsp-sim is stopped) push the backoff to 16-30 s within a 10 s outage.
> See chaos.md for run 3 (backoff_max_s=10).

# Fault injection, 2026-11-30 14:17 +07

`python3 scripts/chaos.py`. Times are min / median / max over the affected cameras;
rtsp-sim outages last 10 s, scenarios are 15 s apart. Detection is
measured from the fault, recovery from the fix (stop, pause) or from the fault (kill,
freeze: the backend heals by itself).

| Scenario | Cameras | Detected after | Recovered after | Reconnects | Recorded error |
|---|---|---|---|---|---|
| RTSP server down: `docker compose stop rtsp-sim` | 8 | 0.4 / 0.4 / 0.4 s | 1.7 / 12.2 / 22.9 s | 8 | unreachable: Failed to resolve hostname rtsp-sim: Temporary failure in name resolution (x8) |
| server frozen, TCP stays open: `docker compose pause rtsp-sim` | 8 | 5.2 / 5.2 / 5.2 s | 0.9 / 1.8 / 15.4 s | 8 | stalled: no image for 5 s (x8) |
| decoder crash: `kill -KILL` one ffmpeg | 1 | 0.4 s | 3.3 s | 1 | ffmpeg killed by SIGKILL |
| decoder hang: `kill -STOP` one ffmpeg | 1 | 5.3 s | 9.4 s | 1 | stalled: no image for 5 s |
| wrong RTSP path registered | 1 | 0.2 s | n/a (stays down) | 5 failed attempts, 1 event logged | rtsp_error: Server returned 400 Bad Request |

# Soak test, 2026-12-02 09:48 to 10:21 +07

`backend/scripts/soak.py`: every camera streams to one viewer for hours; one camera's fps
changes every 10 minutes and one camera is disabled for 20 s every 30 minutes. Resource
use from `soak.csv`, events from `/api/events` between 2026-12-02 02:48:31 and 2026-12-02 03:21:33 UTC.

| Measure | Result |
|---|---|
| Run | 0.6 h, 66 samples every 30 s; `python scripts/soak.py --hours 0.55 --out /results/soak.csv` |
| Cameras | 32 enabled, one viewer each |
| Container memory (cgroup) | 1512 MiB at the start, 1512–1540 MiB, 1537 MiB at the end; trend +50.2 MiB/h |
| Memory of the backend and its ffmpeg processes (RSS sum) | 2728 MiB at the start, 2728–2739 MiB, 2739 MiB at the end; trend +20.4 MiB/h |
| Images/s to all viewers | median 160.0, min 156.2 |
| Every enabled camera connected | in 64 of 66 samples; otherwise at most 1 not connected |
| ffmpeg processes | up to 1 more than the enabled cameras; 32 for 32 at the end |
| CPU, median | host 35 % of all threads; backend 211 % of a core, of which the API process 35 % |
| fps changes | 3 requested (3 by the run), 3 applied by restarting the camera's ffmpeg; streaming again after median 1.9 s, max 2.1 s |
| Restarts (disabled for 20 s) | 1 disabled (1 by the run), 1 streaming again after median 21.7 s, max 21.7 s |
| Unplanned events | STREAM_DOWN 0, CONNECT_FAILED 0 |

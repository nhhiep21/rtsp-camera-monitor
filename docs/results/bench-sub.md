# Benchmark: sub profile, one viewer per camera at 10 fps

2026-11-30 08:33, host with 8 logical CPUs and 14.8 GiB RAM; each row: 10 s warm-up, 30 s measured. CPU in % of one core except host CPU (% of all cores). `python scripts/bench.py --help` explains the method.

| N | connected | ingest fps min | ingest fps avg | delivered fps min | delivered fps avg | latency p50 ms | latency p95 ms | ffmpeg CPU/ch % | ffmpeg CPU total % | API process CPU % | host CPU % | container MiB | ffmpeg RSS/ch MiB | Mbit/s per viewer | reconnects |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 8 | 8 | 10.0 | 10.0 | 10.0 | 10.0 | 3 | 6 | 8.0 | 64 | 23.2 | 19 | 390 | 78.7 | 2.8 | 0 |
| 16 | 16 | 10.0 | 10.0 | 9.9 | 10.0 | 1 | 4 | 4.9 | 79 | 27.4 | 21 | 704 | 78.5 | 2.56 | 0 |
| 24 | 24 | 10.0 | 10.0 | 9.9 | 9.9 | 1 | 3 | 4.1 | 98 | 33.9 | 24 | 1013 | 79.0 | 2.66 | 0 |
| 32 | 32 | 10.0 | 10.0 | 9.8 | 9.9 | 2 | 4 | 4.6 | 147 | 48.8 | 34 | 1313 | 78.6 | 2.55 | 0 |

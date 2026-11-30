# Benchmark: main profile, one viewer per camera at 10 fps

2026-11-30 08:30, host with 8 logical CPUs and 14.8 GiB RAM; each row: 10 s warm-up, 30 s measured. CPU in % of one core except host CPU (% of all cores). `python scripts/bench.py --help` explains the method.

| N | connected | ingest fps min | ingest fps avg | delivered fps min | delivered fps avg | latency p50 ms | latency p95 ms | ffmpeg CPU/ch % | ffmpeg CPU total % | API process CPU % | host CPU % | container MiB | ffmpeg RSS/ch MiB | Mbit/s per viewer | reconnects |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 4 | 4 | 10.0 | 10.0 | 10.0 | 10.0 | 2 | 2 | 29.1 | 116 | 6.8 | 22 | 404 | 120.9 | 2.34 | 0 |
| 8 | 8 | 10.0 | 10.0 | 9.9 | 9.9 | 2 | 4 | 34.2 | 274 | 18.0 | 46 | 633 | 109.3 | 2.88 | 0 |
| 12 | 12 | 9.9 | 10.0 | 9.7 | 9.8 | 2 | 6 | 38.0 | 456 | 27.9 | 74 | 879 | 106.3 | 2.58 | 0 |
| 16 | 16 | 7.5 | 9.5 | 4.9 | 6.3 | 27 | 116 | 40.7 | 650 | 27.5 | 100 | 1244 | 108.6 | 1.63 | 0 |

#!/usr/bin/env python3
"""Benchmark: N cameras streaming with one viewer each; delivery and resource use measured.

Runs in the compose network with the backend image, which has `websockets` (`make bench`):

    docker compose run --rm --no-deps --user "$(id -u):$(id -g)" \
      -v "$(pwd)/docs/results:/results" backend \
      python scripts/bench.py --profile sub --channels 8,16,24,32 --out /results/bench-sub.md

For each N it enables cameras cam01..camN (registering the missing ones) on the chosen
profile (main: the original 1080p videos, sub: their 640x360 copies), waits until they
stream, then keeps one WebSocket viewer per camera at --fps while sampling /api/cameras and
/api/system/metrics every 2 s. Writes a Markdown table and a CSV next to it.
"""

import argparse
import asyncio
import csv
import json
import statistics
import struct
import time
import urllib.request
from pathlib import Path

from websockets.asyncio.client import connect

HEADER = struct.Struct("<Id")  # seq, timestamp in ms: see app/streaming/viewer.py
COLUMNS = [
    ("channels", "N"), ("connected", "connected"),
    ("ingest_fps_min", "ingest fps min"), ("ingest_fps_avg", "ingest fps avg"),
    ("delivered_fps_min", "delivered fps min"), ("delivered_fps_avg", "delivered fps avg"),
    ("latency_p50_ms", "latency p50 ms"), ("latency_p95_ms", "latency p95 ms"),
    ("ffmpeg_cpu_per_channel", "ffmpeg CPU/ch %"), ("ffmpeg_cpu_total", "ffmpeg CPU total %"),
    ("python_cpu", "API process CPU %"), ("host_cpu", "host CPU %"),
    ("container_mem_mib", "container MiB"), ("ffmpeg_rss_mib", "ffmpeg RSS/ch MiB"),
    ("mbit_per_viewer", "Mbit/s per viewer"), ("reconnects", "reconnects"),
]


class Api:
    def __init__(self, base: str) -> None:
        self.base = base

    def call(self, method: str, path: str, body: dict | None = None):
        request = urllib.request.Request(
            self.base + path,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
        return json.loads(raw) if raw else None


def configure(api: Api, wanted: int, suffix: str) -> list[int]:
    """cam01..cam{wanted} enabled on the profile (registered if missing); every other camera
    disabled, so that nothing else streams during the measurement. Returns the enabled ids."""
    cameras = {c["name"]: c for c in api.call("GET", "/api/cameras")}
    names = [f"cam{n:02d}" for n in range(1, wanted + 1)]
    for name, camera in cameras.items():
        if name not in names and camera["enabled"]:
            api.call("PATCH", f"/api/cameras/{camera['id']}", {"enabled": False})
    enabled = []
    for name in names:
        settings = {"rtsp_url": f"rtsp://rtsp-sim:8554/{name}{suffix}", "enabled": True}
        camera = cameras.get(name)
        if camera is None:
            camera = api.call("POST", "/api/cameras", {"name": name, **settings})
        elif camera["rtsp_url"] != settings["rtsp_url"] or not camera["enabled"]:
            api.call("PATCH", f"/api/cameras/{camera['id']}", settings)
        enabled.append(camera["id"])
    return enabled


def wait_connected(api: Api, ids: list[int], timeout_s: float) -> int:
    deadline = time.monotonic() + timeout_s
    while True:
        cameras = api.call("GET", "/api/cameras")
        states = {c["id"]: (c["status"] or {}).get("state") for c in cameras}
        connected = sum(states.get(i) == "connected" for i in ids)
        if connected == len(ids) or time.monotonic() > deadline:
            return connected
        time.sleep(1)


async def viewer(ws_base: str, camera_id: int, fps: int, stop: asyncio.Event, out: dict) -> None:
    arrivals, latencies, size = [], [], 0
    url = f"{ws_base}/ws/cameras/{camera_id}/stream?fps={fps}"
    try:
        async with connect(url, max_size=None) as ws:
            while not stop.is_set():
                try:
                    message = await asyncio.wait_for(ws.recv(), timeout=1)
                except TimeoutError:
                    continue
                arrivals.append(time.monotonic())
                latencies.append(time.time() * 1000 - HEADER.unpack_from(message)[1])
                size += len(message)
    except Exception as exc:  # a lost viewer shows up as low delivered fps, not as a crash
        print(f"viewer of camera {camera_id}: {exc!r}", flush=True)
    out[camera_id] = (arrivals, latencies, size)


async def sampler(api: Api, ids: list[int], stop: asyncio.Event, samples: list) -> None:
    while not stop.is_set():
        cameras = await asyncio.to_thread(api.call, "GET", "/api/cameras")
        metrics = await asyncio.to_thread(api.call, "GET", "/api/system/metrics")
        samples.append(({c["id"]: c["status"] for c in cameras if c["id"] in ids}, metrics))
        await asyncio.sleep(2)


def summarize(n: int, connected: int, ids: list[int], views: dict, samples: list,
              reconnects: int, seconds: float) -> dict:
    ingest = {
        i: statistics.mean((s.get(i) or {}).get("ingest_fps") or 0 for s, _ in samples)
        for i in ids
    }
    delivered = {i: len(views[i][0]) / seconds for i in ids}
    latencies = sorted(lat for i in ids for lat in views[i][1])
    ffmpeg_cpu, ffmpeg_rss, python_cpu = [], [], []
    for statuses, metrics in samples[1:]:  # the first CPU sample of a new process reads 0
        processes = [s["process"] for s in statuses.values() if s and s.get("process")]
        ffmpeg_cpu.append(sum(p["cpu_percent"] for p in processes))
        ffmpeg_rss.extend(p["rss_bytes"] for p in processes)
        python_cpu.append(metrics["backend"]["api_cpu_percent"])
    metrics = [m for _, m in samples]
    return {
        "channels": n,
        "connected": connected,
        "ingest_fps_min": round(min(ingest.values()), 1),
        "ingest_fps_avg": round(statistics.mean(ingest.values()), 1),
        "delivered_fps_min": round(min(delivered.values()), 1),
        "delivered_fps_avg": round(statistics.mean(delivered.values()), 1),
        "latency_p50_ms": round(latencies[len(latencies) // 2]) if latencies else None,
        "latency_p95_ms": round(latencies[int(len(latencies) * 0.95)]) if latencies else None,
        "ffmpeg_cpu_per_channel": round(statistics.mean(ffmpeg_cpu) / n, 1),
        "ffmpeg_cpu_total": round(statistics.mean(ffmpeg_cpu)),
        "python_cpu": round(statistics.mean(python_cpu), 1),
        "host_cpu": round(statistics.mean(m["host"]["cpu_percent"] for m in metrics)),
        "container_mem_mib": round(max(m["container"]["memory_used_bytes"] or 0
                                       for m in metrics) / 2**20),
        "ffmpeg_rss_mib": round(statistics.mean(ffmpeg_rss) / 2**20, 1) if ffmpeg_rss else None,
        "mbit_per_viewer": round(statistics.mean(views[i][2] for i in ids) * 8 / seconds / 1e6, 2),
        "reconnects": reconnects,
    }


async def measure(api: Api, ws_base: str, ids: list[int], fps: int, warmup_s: float,
                  measure_s: float) -> tuple[dict, list, float]:
    await asyncio.sleep(warmup_s)  # ingest FPS and CPU readings settle
    stop, views, samples = asyncio.Event(), {}, []
    tasks = [asyncio.create_task(viewer(ws_base, i, fps, stop, views)) for i in ids]
    tasks.append(asyncio.create_task(sampler(api, ids, stop, samples)))
    started = time.monotonic()
    await asyncio.sleep(measure_s)
    stop.set()
    await asyncio.gather(*tasks)
    return views, samples, time.monotonic() - started


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://backend:8000")
    parser.add_argument("--profile", choices=["main", "sub"], default="sub")
    parser.add_argument("--channels", default="8,16,24,32", help="comma-separated N values")
    parser.add_argument("--fps", type=int, default=10, help="rate of each viewer")
    parser.add_argument("--warmup", type=float, default=10.0)
    parser.add_argument("--measure", type=float, default=30.0)
    parser.add_argument("--out", type=Path, default=Path("bench.md"))
    args = parser.parse_args()

    api = Api(args.api)
    ws_base = args.api.replace("http", "ws", 1)
    suffix = "" if args.profile == "main" else "_sub"
    counts = [int(n) for n in args.channels.split(",")]
    rows = []
    for n in counts:
        ids = configure(api, n, suffix)
        connected = wait_connected(api, ids, timeout_s=120)
        before = sum((c["status"] or {}).get("reconnect_count", 0)
                     for c in api.call("GET", "/api/cameras") if c["id"] in ids)
        views, samples, seconds = asyncio.run(
            measure(api, ws_base, ids, args.fps, args.warmup, args.measure))
        after = sum((c["status"] or {}).get("reconnect_count", 0)
                    for c in api.call("GET", "/api/cameras") if c["id"] in ids)
        row = summarize(n, connected, ids, views, samples, after - before, seconds)
        rows.append(row)
        print(json.dumps(row), flush=True)

    metrics = api.call("GET", "/api/system/metrics")
    lines = [
        f"# Benchmark: {args.profile} profile, one viewer per camera at {args.fps} fps",
        "",
        f"{time.strftime('%Y-%m-%d %H:%M')}, host with {metrics['host']['cpu_count']} logical "
        f"CPUs and {metrics['host']['memory_total_bytes'] / 2**30:.1f} GiB RAM; each row: "
        f"{args.warmup:g} s warm-up, {args.measure:g} s measured. CPU in % of one core except "
        "host CPU (% of all cores). `python scripts/bench.py --help` explains the method.",
        "",
        "| " + " | ".join(title for _, title in COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
    ]
    lines += ["| " + " | ".join(str(row[key]) for key, _ in COLUMNS) + " |" for row in rows]
    args.out.write_text("\n".join(lines) + "\n")
    with args.out.with_suffix(".csv").open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=[key for key, _ in COLUMNS])
        writer.writeheader()
        writer.writerows(rows)
    print("\n".join(lines))


if __name__ == "__main__":
    main()

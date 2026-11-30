#!/usr/bin/env python3
"""Soak test: hours of streaming with one viewer per camera, regular settings changes and
camera restarts, and resource use sampled every 30 s into a CSV. Memory that keeps growing
over hours is a leak; reconnects that keep growing without faults are a bug.

Runs detached in the compose network with the backend image:

    docker compose run -d --name soak --no-deps --user "$(id -u):$(id -g)" \
      -v "$(pwd)/docs/results:/results" backend \
      python scripts/soak.py --hours 12 --out /results/soak.csv

`docker ps` lists it as unhealthy: it inherits the backend's healthcheck, which polls an API
this container does not run. `docker rm -f soak` stops it early.

Every 10 minutes one camera gets a new fps (make-before-break takeover), every 30 minutes
another one is disabled for 20 s: the code paths that start and stop processes.
"""

import argparse
import asyncio
import csv
import time
from collections import Counter
from pathlib import Path

from bench import Api  # same folder
from websockets.asyncio.client import connect

FIELDS = [
    "minutes", "enabled", "connected", "reconnects", "delivered_fps", "host_cpu", "api_cpu",
    "backend_cpu", "backend_rss_mib", "container_mib", "ffmpeg_processes",
]


async def watch(ws_base: str, camera_id: int, fps: int, received: Counter) -> None:
    """A viewer that only counts images, and comes back when its camera does."""
    while True:
        try:
            async with connect(f"{ws_base}/ws/cameras/{camera_id}/stream?fps={fps}",
                               max_size=None) as ws:
                async for _ in ws:
                    received[camera_id] += 1
        except Exception:  # camera disabled for a while, backend restarted, ...
            await asyncio.sleep(2)


async def disrupt(api: Api, ids: list[int]) -> None:
    for tick in range(1, 1_000_000):
        await asyncio.sleep(600)
        camera_id = ids[tick % len(ids)]
        camera = await asyncio.to_thread(api.call, "GET", f"/api/cameras/{camera_id}")
        fps = 8 if camera["fps"] == 10 else 10  # always a real change, so always a takeover
        await asyncio.to_thread(api.call, "PATCH", f"/api/cameras/{camera_id}", {"fps": fps})
        print(f"{time.strftime('%H:%M:%S')} camera {camera_id}: fps {fps}", flush=True)
        if tick % 3 == 0:
            other = ids[(tick * 7) % len(ids)]
            await asyncio.to_thread(api.call, "PATCH", f"/api/cameras/{other}", {"enabled": False})
            await asyncio.sleep(20)
            await asyncio.to_thread(api.call, "PATCH", f"/api/cameras/{other}", {"enabled": True})
            print(f"{time.strftime('%H:%M:%S')} camera {other}: restarted", flush=True)


async def sample(api: Api, received: Counter, out: Path, hours: float) -> None:
    started = time.monotonic()
    with out.open("w", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=FIELDS)
        writer.writeheader()
        last_total, last_time = 0, started
        while time.monotonic() - started < hours * 3600:
            await asyncio.sleep(30)
            cameras = await asyncio.to_thread(api.call, "GET", "/api/cameras")
            metrics = await asyncio.to_thread(api.call, "GET", "/api/system/metrics")
            now, total = time.monotonic(), sum(received.values())
            enabled = [c for c in cameras if c["enabled"]]
            writer.writerow({
                "minutes": round((now - started) / 60, 1),
                "enabled": len(enabled),
                "connected": sum((c["status"] or {}).get("state") == "connected" for c in enabled),
                "reconnects": sum((c["status"] or {}).get("reconnect_count", 0) for c in enabled),
                "delivered_fps": round((total - last_total) / (now - last_time), 1),
                "host_cpu": metrics["host"]["cpu_percent"],
                "api_cpu": metrics["backend"]["api_cpu_percent"],
                "backend_cpu": metrics["backend"]["cpu_percent"],
                "backend_rss_mib": round(metrics["backend"]["rss_bytes"] / 2**20),
                "container_mib": round((metrics["container"]["memory_used_bytes"] or 0) / 2**20),
                "ffmpeg_processes": metrics["backend"]["ffmpeg_processes"],
            })
            file.flush()
            last_total, last_time = total, now


async def run(args: argparse.Namespace) -> None:
    api = Api(args.api)
    ws_base = args.api.replace("http", "ws", 1)
    ids = [c["id"] for c in api.call("GET", "/api/cameras") if c["enabled"]]
    received: Counter = Counter()
    background = [asyncio.create_task(watch(ws_base, i, args.fps, received)) for i in ids]
    background.append(asyncio.create_task(disrupt(api, ids)))
    print(f"soak: {len(ids)} cameras, {args.hours} h, viewers at {args.fps} fps", flush=True)
    await sample(api, received, args.out, args.hours)
    for task in background:
        task.cancel()
    await asyncio.gather(*background, return_exceptions=True)
    print("soak: done", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--api", default="http://backend:8000")
    parser.add_argument("--hours", type=float, default=12.0)
    parser.add_argument("--fps", type=int, default=5, help="rate of each viewer")
    parser.add_argument("--out", type=Path, default=Path("soak.csv"))
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()

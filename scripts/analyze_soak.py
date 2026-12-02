#!/usr/bin/env python3
"""Soak test summary: resource use from docs/results/soak.csv, events from the backend's log.

    python3 scripts/analyze_soak.py         # the hours the `soak` container ran
    python3 scripts/analyze_soak.py --since 2026-11-30T09:21:32Z --until 2026-11-30T21:22:00Z

Writes docs/results/soak.md. The run injects no faults: it only changes one camera's fps every
10 minutes and restarts one camera every 30 (backend/scripts/soak.py). Memory that keeps
growing is a leak; a stream that goes down or a failed connection during the run is a fault
that nobody caused.
"""

import argparse
import csv
import json
import re
import statistics
import subprocess
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "docs" / "results"
WARMUP_MIN = 60  # left out of the memory trend: startup and first allocations
UNPLANNED = ("STREAM_DOWN", "CONNECT_FAILED")


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value))  # Docker: nanoseconds


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def container_run(name: str) -> tuple[datetime, datetime, str, Counter]:
    """Start, end (now while running), command and printed actions of the soak container."""
    started, finished = map(parse_time, docker(
        "inspect", name, "--format", "{{.State.StartedAt}} {{.State.FinishedAt}}").split())
    command = " ".join(json.loads(docker("inspect", name, "--format", "{{json .Config.Cmd}}")))
    # soak.py prints "HH:MM:SS camera N: fps X" and "HH:MM:SS camera N: restarted"
    actions = Counter("restart" if line.endswith("restarted") else "fps"
                      for line in docker("logs", name).splitlines() if " camera " in line)
    return started, finished if finished > started else datetime.now(UTC), command, actions


def load(path: Path) -> list[dict[str, float]]:
    with path.open() as file:
        return [{key: float(value) for key, value in row.items()} for row in csv.DictReader(file)]


def events(api: str, since: datetime, until: datetime) -> list[dict]:
    with urllib.request.urlopen(f"{api}/api/events?limit=1000", timeout=10) as response:
        found = json.load(response)  # newest first
    window = [e for e in found if since <= parse_time(e["ts"]) <= until]
    if len(found) == 1000 and window and window[-1] is found[-1]:
        raise SystemExit("more than 1000 events in the run: the oldest ones were not fetched")
    return window[::-1]


def back_after(log: list[dict], reason: str) -> list[float]:
    """Seconds from each "stream stopped: <reason>" to the next STREAM_UP of that camera."""
    times, stopped_at = [], {}
    for e in log:  # oldest first
        if e["type"] == "STREAM_STOPPED" and e["message"] == f"stream stopped: {reason}":
            stopped_at[e["camera_id"]] = parse_time(e["ts"])
        elif e["type"] == "STREAM_UP" and e["camera_id"] in stopped_at:
            times.append((parse_time(e["ts"]) - stopped_at.pop(e["camera_id"])).total_seconds())
    return times


def spread(values: list[float]) -> str:
    return f"median {statistics.median(values):.1f} s, max {max(values):.1f} s" if values else "–"


def memory(rows: list[dict[str, float]], key: str) -> str:
    steady = [r for r in rows if r["minutes"] >= WARMUP_MIN]
    if len(steady) < 10:  # a short run: no warm-up to leave out
        steady = rows
    slope, _ = statistics.linear_regression([r["minutes"] / 60 for r in steady],
                                            [r[key] for r in steady])
    values = [r[key] for r in rows]
    return (f"{values[0]:.0f} MiB at the start, {min(values):.0f}–{max(values):.0f} MiB, "
            f"{values[-1]:.0f} MiB at the end; trend {slope:+.1f} MiB/h"
            f"{' after the first hour' if steady is not rows else ''}")


def median(rows: list[dict[str, float]], key: str) -> float:
    return statistics.median(r[key] for r in rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--csv", type=Path, default=RESULTS / "soak.csv")
    parser.add_argument("--out", type=Path, default=RESULTS / "soak.md")
    parser.add_argument("--api", default="http://localhost:8000")
    parser.add_argument("--container", default="soak")
    parser.add_argument("--since", type=parse_time, help="start of the run (default: container)")
    parser.add_argument("--until", type=parse_time, help="end of the run (default: container)")
    args = parser.parse_args()

    command, actions = "", None
    since, until = args.since, args.until
    if since is None or until is None:
        started, finished, command, actions = container_run(args.container)
        since, until = since or started, until or finished
    rows = load(args.csv)
    if len(rows) < 2:
        raise SystemExit(f"{args.csv}: fewer than 2 samples, nothing to analyse yet")
    log = events(args.api, since, until)
    counts = Counter(e["type"] for e in log)

    updates = [e["data"] or {} for e in log if e["type"] == "CAMERA_UPDATED"]
    fps_changes = sum("fps" in data for data in updates)
    disabled = sum(data.get("enabled", {}).get("new") is False for data in updates)
    restarted = back_after(log, "new settings")
    re_enabled = back_after(log, "camera disabled")
    unplanned = [e for e in log if e["type"] in UNPLANNED]
    by_run = ((lambda kind: f" ({actions[kind]} by the run)") if actions is not None
              else (lambda kind: ""))

    connected = sum(r["connected"] == r["enabled"] for r in rows)
    missing = max(r["enabled"] - r["connected"] for r in rows)
    extra = max(r["ffmpeg_processes"] - r["enabled"] for r in rows)
    end = rows[-1]
    table = [
        ("Run", f"{end['minutes'] / 60:.1f} h, {len(rows)} samples every 30 s"
                + (f"; `{command}`" if command else "")),
        ("Cameras", f"{max(r['enabled'] for r in rows):.0f} enabled, one viewer each"),
        ("Container memory (cgroup)", memory(rows, "container_mib")),
        ("Memory of the backend and its ffmpeg processes (RSS sum)",
         memory(rows, "backend_rss_mib")),
        ("Images/s to all viewers", f"median {median(rows, 'delivered_fps'):.1f}, "
                                    f"min {min(r['delivered_fps'] for r in rows):.1f}"),
        ("Every enabled camera connected", f"in {connected} of {len(rows)} samples"
         + (f"; otherwise at most {missing:.0f} not connected" if missing else "")),
        ("ffmpeg processes", (f"up to {extra:.0f} more than the enabled cameras" if extra > 0
                              else "never more than the enabled cameras")
         + f"; {end['ffmpeg_processes']:.0f} for {end['enabled']:.0f} at the end"),
        ("CPU, median", f"host {median(rows, 'host_cpu'):.0f} % of all threads; backend "
                        f"{median(rows, 'backend_cpu'):.0f} % of a core, of which the API "
                        f"process {median(rows, 'api_cpu'):.0f} %"),
        ("fps changes", f"{fps_changes} requested{by_run('fps')}, {len(restarted)} applied by "
                        "restarting the camera's ffmpeg; streaming again after "
                        + spread(restarted)),
        ("Restarts (disabled for 20 s)",
         f"{disabled} disabled{by_run('restart')}, {len(re_enabled)} streaming again after "
         f"{spread(re_enabled)}"),
        ("Unplanned events", ", ".join(f"{kind} {counts[kind]}" for kind in UNPLANNED)),
    ]
    span = f"{since.astimezone():%Y-%m-%d %H:%M} to " + (
        f"{until.astimezone():%H:%M %Z}" if since.date() == until.date()
        else f"{until.astimezone():%Y-%m-%d %H:%M %Z}")
    lines = [
        f"# Soak test, {span}",
        "",
        "`backend/scripts/soak.py`: every camera streams to one viewer for hours; one camera's fps",
        "changes every 10 minutes and one camera is disabled for 20 s every 30 minutes. Resource",
        f"use from `soak.csv`, events from `/api/events` between {since:%Y-%m-%d %H:%M:%S} and "
        f"{until:%Y-%m-%d %H:%M:%S} UTC.",
        "",
        "| Measure | Result |",
        "|---|---|",
        *(f"| {name} | {value} |" for name, value in table),
    ]
    if unplanned:
        lines += ["", "Unplanned events:", ""]
        lines += [f"- {e['ts']} camera {e['camera_id']}: {e['type']}, {e['message']}"
                  for e in unplanned]
    report = "\n".join(lines) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report)
    print(report)


if __name__ == "__main__":
    main()

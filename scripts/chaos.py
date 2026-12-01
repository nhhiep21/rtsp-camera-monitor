#!/usr/bin/env python3
"""Fault injection against the running stack: break streams, measure detection and recovery.

Needs the stack running (`docker compose up -d`) with cameras registered (`make seed`).
Prints a Markdown table and writes it to docs/results/chaos.md.

    python3 scripts/chaos.py                    # every scenario
    python3 scripts/chaos.py pause freeze       # some of them
"""

import argparse
import json
import statistics
import subprocess
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "http://localhost:8000"
POLL_S = 0.2
OUTAGE_S = 10.0  # how long rtsp-sim stays broken
TIMEOUT_S = 120.0


def api(method: str, path: str, body: dict | None = None):
    request = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode() if body is not None else None,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        raw = response.read()
    return json.loads(raw) if raw else None


def cameras() -> dict[int, dict]:
    return {c["id"]: c for c in api("GET", "/api/cameras") if c["enabled"]}


def state(camera: dict) -> str | None:
    return (camera.get("status") or {}).get("state")


def connected(camera: dict) -> bool:
    return state(camera) == "connected"


def compose(*args: str, check: bool = True) -> None:
    subprocess.run(["docker", "compose", *args], cwd=ROOT, check=check, capture_output=True)


def wait_all(ids: list[int], predicate: Callable[[dict], bool], since: float) -> dict[int, float]:
    """Seconds from `since` until predicate(camera) is true, for each camera."""
    done: dict[int, float] = {}
    while len(done) < len(ids):
        if time.monotonic() - since > TIMEOUT_S:
            raise TimeoutError(f"cameras {sorted(set(ids) - done.keys())} did not get there")
        current = cameras()
        for camera_id in ids:
            if camera_id not in done and predicate(current[camera_id]):
                done[camera_id] = time.monotonic() - since
        time.sleep(POLL_S)
    return done


def spread(seconds: dict[int, float]) -> str:
    values = list(seconds.values())
    if len(values) == 1:
        return f"{values[0]:.1f} s"
    return f"{min(values):.1f} / {statistics.median(values):.1f} / {max(values):.1f} s"


def reconnects(before: dict[int, dict], ids: list[int]) -> int:
    after = cameras()
    return sum(
        after[i]["status"]["reconnect_count"] - before[i]["status"]["reconnect_count"] for i in ids
    )


def errors(ids: list[int]) -> str:
    current = cameras()
    counts = Counter(current[i]["status"]["last_error"] for i in ids)
    return "; ".join(f"{error} (x{n})" if n > 1 else str(error) for error, n in counts.items())


def require_connected() -> dict[int, dict]:
    current = cameras()
    if not current or not all(connected(c) for c in current.values()):
        raise SystemExit("every enabled camera must be connected before a scenario starts")
    return current


def outage(break_args: tuple[str, ...], fix_args: tuple[str, ...]) -> dict:
    before = require_connected()
    ids = sorted(before)
    broken_at = time.monotonic()
    compose(*break_args)
    detected = wait_all(ids, lambda c: not connected(c), broken_at)
    time.sleep(max(0.0, OUTAGE_S - (time.monotonic() - broken_at)))
    seen = errors(ids)
    fixed_at = time.monotonic()
    compose(*fix_args)
    recovered = wait_all(ids, connected, fixed_at)
    return {"cameras": len(ids), "detected": spread(detected), "recovered": spread(recovered),
            "reconnects": reconnects(before, ids), "error": seen}


def signal_decoder(signal_name: str) -> dict:
    before = require_connected()
    target = min(before)  # cam01: a 1 s keyframe interval, so recovery is not keyframe-bound
    pid = before[target]["status"]["process"]["pid"]
    hit_at = time.monotonic()
    try:
        compose("exec", "-T", "backend", "kill", f"-{signal_name}", str(pid))
        detected = wait_all([target], lambda c: not connected(c), hit_at)
        seen = errors([target])
        recovered = wait_all([target], connected, hit_at)
    finally:
        compose("exec", "-T", "backend", "kill", "-CONT", str(pid), check=False)
    return {"cameras": 1, "detected": spread(detected), "recovered": spread(recovered),
            "reconnects": reconnects(before, [target]), "error": seen}


def bad_url() -> dict:
    created_at = time.monotonic()
    try:
        camera = api("POST", "/api/cameras",
                     {"name": "chaos-bad-url", "rtsp_url": "rtsp://rtsp-sim:8554/does-not-exist"})
    except urllib.error.HTTPError as err:
        if err.code != 409:
            raise
        # e.g. MAX_CHANNELS (32) cameras already registered: no room for a test camera
        return {"cameras": 0, "detected": "skipped", "recovered": "-", "reconnects": "-",
                "error": f"no test camera: {json.load(err)['detail']}"}
    try:
        first = wait_all([camera["id"]], lambda c: (c.get("status") or {}).get("last_error")
                         is not None, created_at)
        time.sleep(15)  # watch the backoff
        status = api("GET", f"/api/cameras/{camera['id']}/status")
        events = api("GET", f"/api/cameras/{camera['id']}/events")
    finally:
        api("DELETE", f"/api/cameras/{camera['id']}")
    logged = sum(e["type"] == "CONNECT_FAILED" for e in events)
    return {"cameras": 1, "detected": spread(first), "recovered": "n/a (stays down)",
            "reconnects": f"{status['failed_attempts']} failed attempts, {logged} event logged",
            "error": status["last_error"]}


SCENARIOS: dict[str, tuple[str, Callable[[], dict]]] = {
    "stop": ("RTSP server down: `docker compose stop rtsp-sim`",
             lambda: outage(("stop", "rtsp-sim"), ("start", "rtsp-sim"))),
    "pause": ("server frozen, TCP stays open: `docker compose pause rtsp-sim`",
              lambda: outage(("pause", "rtsp-sim"), ("unpause", "rtsp-sim"))),
    "kill": ("decoder crash: `kill -KILL` one ffmpeg", lambda: signal_decoder("KILL")),
    "freeze": ("decoder hang: `kill -STOP` one ffmpeg", lambda: signal_decoder("STOP")),
    "bad-url": ("wrong RTSP path registered", bad_url),
    "reconfig": ("new fps and size while streaming: `PATCH /api/cameras/{id}`",
                 lambda: reconfigure()),
}


def last_event_id(camera_id: int) -> int:
    events = api("GET", f"/api/cameras/{camera_id}/events?limit=1")
    return events[0]["id"] if events else 0


def wait_applied(camera_id: int, after_id: int, states: set[str]) -> dict:
    """Poll until a CONFIG_APPLIED newer than after_id; collect the states seen meanwhile."""
    started = time.monotonic()
    while time.monotonic() - started < TIMEOUT_S:
        states.add(state(cameras()[camera_id]))
        for event in api("GET", f"/api/cameras/{camera_id}/events?limit=5"):
            if event["type"] == "CONFIG_APPLIED" and event["id"] > after_id:
                return event
        time.sleep(POLL_S)
    raise TimeoutError("the new settings were not applied")


def reconfigure() -> dict:
    """Change the fps and output size of a streaming camera, then change them back; the
    stream must stay connected (make-before-break)."""
    before = require_connected()
    target = min(before)
    original = {key: before[target][key] for key in ("fps", "width", "height")}
    changed = {"fps": 5, "width": 960, "height": 540} if original["fps"] != 5 else {
        "fps": 10, "width": 640, "height": 360}
    states: set[str] = set()
    applied = []
    for settings in (changed, original):
        after_id = last_event_id(target)
        api("PATCH", f"/api/cameras/{target}", settings)
        applied.append(wait_applied(target, after_id, states))
    took = " / ".join(f"{event['data']['took_s']:.1f} s" for event in applied)
    seamless = all(event["data"]["seamless"] for event in applied)
    return {"cameras": 1, "detected": "n/a", "recovered": f"live after {took} (there and back)",
            "reconnects": reconnects(before, [target]),
            "error": f"states seen: {', '.join(sorted(states))}; seamless: {seamless}"}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("scenarios", nargs="*", metavar="scenario",
                        help=f"any of: {', '.join(SCENARIOS)} (default: all)")
    parser.add_argument("--out", type=Path, default=ROOT / "docs" / "results" / "chaos.md")
    parser.add_argument("--gap", type=float, default=15.0,
                        help="seconds between scenarios; more than STABLE_AFTER_S (10 s) keeps "
                             "the incidents independent, less shows the backoff carrying over")
    args = parser.parse_args()
    if unknown := set(args.scenarios) - SCENARIOS.keys():
        parser.error(f"unknown scenario: {', '.join(sorted(unknown))}")

    rows = []
    for name in args.scenarios or list(SCENARIOS):
        description, run = SCENARIOS[name]
        print(f"-> {name}: {description}", flush=True)
        result = run()
        print(f"   {result}", flush=True)
        rows.append((description, result))
        time.sleep(args.gap)

    lines = [
        f"# Fault injection, {datetime.now().astimezone():%Y-%m-%d %H:%M %Z}",
        "",
        "`python3 scripts/chaos.py`. Times are min / median / max over the affected cameras;",
        f"rtsp-sim outages last {OUTAGE_S:g} s, scenarios are {args.gap:g} s apart. Detection is",
        "measured from the fault, recovery from the fix (stop, pause) or from the fault (kill,",
        "freeze: the backend heals by itself).",
        "",
        "| Scenario | Cameras | Detected after | Recovered after | Reconnects | Recorded error |",
        "|---|---|---|---|---|---|",
    ]
    lines += [
        f"| {d} | {r['cameras']} | {r['detected']} | {r['recovered']} | {r['reconnects']} "
        f"| {r['error']} |"
        for d, r in rows
    ]
    report = "\n".join(lines) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(report)
    print("\n" + report)


if __name__ == "__main__":
    main()

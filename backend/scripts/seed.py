#!/usr/bin/env python3
"""Register simulated cameras through the REST API (standard library only).

Inside the stack:  docker compose exec backend python scripts/seed.py --count 4
From the host:     python3 backend/scripts/seed.py --count 4
"""

import argparse
import json
import sys
import urllib.error
import urllib.request


def post_json(url: str, payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as err:
        body = err.read().decode(errors="replace")
        try:
            return err.code, json.loads(body)
        except ValueError:
            return err.code, {"detail": body}


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--api", default="http://localhost:8000", help="backend base URL")
    parser.add_argument("--rtsp-base", default="rtsp://rtsp-sim:8554",
                        help="simulator URL as seen from the backend container")
    parser.add_argument("--count", type=int, default=4)
    parser.add_argument("--start", type=int, default=1, help="number of the first camera")
    parser.add_argument("--fps", type=int, default=10)
    parser.add_argument("--suffix", default="",
                        help='"_sub" for the 640x360 sub-streams (scripts/make_substreams.sh)')
    args = parser.parse_args()

    failed = 0
    for n in range(args.start, args.start + args.count):
        name = f"cam{n:02d}"
        url = f"{args.rtsp_base}/{name}{args.suffix}"
        payload = {"name": name, "rtsp_url": url, "fps": args.fps}
        code, body = post_json(f"{args.api}/api/cameras", payload)
        if code == 201:
            print(f"created  {name}  id={body['id']}  {body['rtsp_url']}")
        elif code == 409:
            print(f"skipped  {name}  ({body['detail']})")
        else:
            failed += 1
            print(f"FAILED   {name}  HTTP {code}: {body}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

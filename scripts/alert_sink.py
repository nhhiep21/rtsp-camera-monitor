#!/usr/bin/env python3
"""Print the alerts the backend POSTs: a stand-in for Slack, PagerDuty or any webhook.

    python3 scripts/alert_sink.py                                   # listens on port 9099
    ALERT_WEBHOOK_URL=http://host.docker.internal:9099/alerts docker compose up -d backend
"""

import argparse
import json
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        print(f"{datetime.now():%H:%M:%S} {json.dumps(json.loads(body))}", flush=True)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *args) -> None:  # one line per alert is enough
        pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=9099)
    port = parser.parse_args().port
    print(f"waiting for alerts on port {port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()


if __name__ == "__main__":
    main()

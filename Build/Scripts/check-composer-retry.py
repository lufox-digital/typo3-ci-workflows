#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run composer_retry against a local server that answers 429 first.

The stand-in composer downloads from that server with curl and reports a
failure in Composer's own words; sleep is replaced by a log. Every workflow
that defines COMPOSER_RETRY must carry the same function.
"""
from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

from workflow_expressions import load_workflow

STUBS = r"""
composer() {
  local code
  code=$(curl -gs -o /dev/null -w '%{http_code}' "$URL")
  if [[ "$code" == 200 ]]; then echo installed; return 0; fi
  echo "    Failed to download demo/demo from dist: The \"$URL\" file could not be downloaded (HTTP/2 $code )"
  return 100
}
sleep() { printf '%s\n' "$1" >> "$SLEEPS"; }
"""


class Server(BaseHTTPRequestHandler):
    answers: list[tuple[int, str | None]] = []
    retry_after: str | None = None
    lookups = 0

    def do_GET(self):
        status, Server.retry_after = Server.answers.pop(0)
        self.send_response(status)
        self.end_headers()

    def do_HEAD(self):
        Server.lookups += 1
        self.send_response(429)
        if Server.retry_after is not None:
            self.send_header("Retry-After", Server.retry_after)
        self.end_headers()

    def log_message(self, *args):
        """Write no request log: it would hide the result of the check."""


def main() -> int:
    copies = {}
    for path in sorted(Path(sys.argv[1]).glob("*.yml")):
        if "composer_retry()" in path.read_text():
            copies[path.name] = load_workflow(path)["env"]["COMPOSER_RETRY"]
    assert len(copies) >= 8, f"only {sorted(copies)} define composer_retry"
    function = copies["ci.yml"]
    for name, copy in copies.items():
        assert copy == function, f"{name} carries a different composer_retry"

    server = HTTPServer(("127.0.0.1", 0), Server)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ok, busy, broken = (200, None), (429, None), (502, None)
    cases = {
        "first attempt": ([ok], 0, []),
        "429 without a header": ([busy, busy, ok], 0, ["60", "120"]),
        "429 with Retry-After": ([(429, "42"), ok], 0, ["43"]),
        "Retry-After with a leading zero": ([(429, "08"), ok], 0, ["9"]),
        "Retry-After of zero": ([(429, "0"), ok], 0, ["1"]),
        "Retry-After beyond an integer": ([(429, "9223372036854775808"), ok], 0, ["60"]),
        "Retry-After above the limit": ([(429, "3600"), ok], 0, ["180"]),
        "Retry-After as a date": ([(429, "Sat, 26 Dec 2026 01:00:00 GMT"), ok], 0, ["60"]),
        "429 three times": ([busy, busy, busy], 100, ["60", "120"]),
        "another network error": ([broken, broken, ok], 0, ["5", "10"]),
    }
    for label, (answers, status, sleeps) in cases.items():
        with tempfile.TemporaryDirectory() as temporary:
            log = Path(temporary, "sleeps")
            log.touch()
            Server.answers, Server.lookups = list(answers), 0
            env = {"PATH": os.environ["PATH"], "SLEEPS": str(log), "NO_PROXY": "*",
                   "URL": f"http://127.0.0.1:{server.server_port}/demo[1-3].zip"}
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", STUBS + function + "composer_retry install"],
                                    env=env, text=True, capture_output=True, timeout=60, check=False)
            assert result.returncode == status, f"{label}: exit {result.returncode}: {result.stdout}{result.stderr}"
            assert log.read_text().split() == sleeps, f"{label}: slept {log.read_text().split()}, expected {sleeps}"
            throttled = sum(code == 429 for code, _ in answers[:2])
            assert Server.lookups == throttled, f"{label}: {Server.lookups} HEAD requests for {throttled} throttled downloads"
            assert not Server.answers, f"{label}: {len(Server.answers)} answers were not requested"
    print(f"composer_retry: {len(copies)} equal copies, {len(cases)} cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

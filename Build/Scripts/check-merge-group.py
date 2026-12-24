#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the step that ends the jobs of a dropped merge group, with a stand-in gh.

Every heavy job of ci.yml and e2e.yml must carry the same step, as its first.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from workflow_expressions import evaluate, load_workflow

JOBS = {"ci.yml": ("phpstan", "unit-tests", "acceptance-tests", "functional-tests", "functional-tests-sqlite",
                   "compact-tests"),
        "e2e.yml": ("e2e",)}
STEP = "Stop if the merge queue dropped this group"
SHA, OTHER = "a" * 40, "b" * 40
GROUP = "gh-readonly-queue/main/pr-7-" + "c" * 40
REF_CALL = f"api repos/owner/repo/git/ref/heads/{GROUP} --jq .object.sha"
COMPARE_CALL = f"api repos/owner/repo/compare/{SHA}...release/1.x?per_page=1 --jq .status"
# Answer number n is what the n-th call of gh returns: a status and its output,
# with the error text on stderr as gh prints it.
STUBS = r"""gh() {
  printf '%s\n' "$*" >> "$CALLS"
  local answer
  answer=$(jq -c --argjson n "$(wc -l < "$CALLS")" '.[$n - 1]' <<< "$ANSWERS")
  jq -r '.out' <<< "$answer"
  jq -r '.err' <<< "$answer" >&2
  return "$(jq -r '.status' <<< "$answer")"
}
sleep() { printf 'sleep %s\n' "$*" >> "$SLEEPS"; }
"""


def ok(text: str) -> dict:
    return {"status": 0, "out": text, "err": ""}


def error(code: int, message: str) -> dict:
    return {"status": 1, "out": json.dumps({"message": message, "status": str(code)}), "err": f"gh: {message} (HTTP {code})"}


GONE = error(404, "Not Found")
LIMIT = error(403, "API rate limit exceeded for installation")
OFFLINE = {"status": 1, "out": "", "err": "error connecting to api.github.com"}


def main() -> int:
    directory = Path(sys.argv[1])
    steps = {}
    for name, jobs in JOBS.items():
        workflow = load_workflow(directory / name)
        for job in jobs:
            first = workflow["jobs"][job]["steps"][0]
            assert first.get("name") == STEP, f"{name} {job}: the first step is {first.get('name', first.get('uses'))!r}"
            assert workflow["jobs"][job]["permissions"]["contents"] == "read", f"{name} {job} cannot read the refs"
            steps[f"{name} {job}"] = first
    step = steps["ci.yml phpstan"]
    for name, other in steps.items():
        assert other == step, f"{name} carries a different copy of the step"

    context = {"github": {"token": "token", "repository": "owner/repo", "sha": SHA, "ref_name": GROUP,
                          "event": {"merge_group": {"base_ref": "refs/heads/release/1.x"}}}}
    for event in ("merge_group", "pull_request", "push", "schedule", "workflow_dispatch"):
        context["github"]["event_name"] = event
        assert evaluate(step["if"], context) == (event == "merge_group"), f"the step on {event}"

    def run(label: str, status: int, answers: list[dict], sleeps: int = 0):
        with tempfile.TemporaryDirectory() as temporary:
            calls, waits = Path(temporary, "calls"), Path(temporary, "sleeps")
            calls.touch()
            waits.touch()
            env = {name: evaluate(value, context) for name, value in step["env"].items()}
            env.update(PATH=os.environ["PATH"], CALLS=str(calls), SLEEPS=str(waits), ANSWERS=json.dumps(answers))
            result = subprocess.run(["bash", "-eo", "pipefail", "-c", STUBS + step["run"]], env=env, text=True,
                                    capture_output=True, timeout=30)
            assert result.returncode == status, f"{label}: exit {result.returncode}, expected {status}: {result.stdout}{result.stderr}"
            assert ("::error::This merge group left the merge queue" in result.stdout) == bool(status), f"{label}: {result.stdout}"
            assert calls.read_text().splitlines() == [REF_CALL, COMPARE_CALL, REF_CALL, COMPARE_CALL][:len(answers)], label
            assert waits.read_text().splitlines() == ["sleep 10"] * sleeps, f"{label}: {waits.read_text()!r}"

    cases = {
        "the group is in the queue": (0, [ok(SHA)]),
        "merged, branch deleted": (0, [GONE, ok("identical")]),
        "merged, more commits since": (0, [GONE, ok("ahead")]),
        "dropped": (1, [GONE, ok("behind"), GONE, ok("behind")], 1),
        "dropped, target branch moved on": (1, [GONE, ok("diverged"), GONE, ok("diverged")], 1),
        "rebuilt with another commit": (1, [ok(OTHER), ok("diverged"), ok(OTHER), ok("diverged")], 1),
        "branch visible at the second read": (0, [GONE, ok("behind"), ok(SHA)], 1),
        "merge visible at the second read": (0, [GONE, ok("behind"), GONE, ok("identical")], 1),
        "second read fails": (0, [GONE, ok("behind"), LIMIT], 1),
        "ref: rate limit": (0, [LIMIT]),
        "ref: no connection": (0, [OFFLINE]),
        "ref: no commit id": (0, [ok("null")]),
        "compare: not found": (0, [GONE, GONE]),
        "compare: rate limit": (0, [GONE, LIMIT]),
        "compare: unknown status": (0, [GONE, ok("null")]),
    }
    for label, arguments in cases.items():
        run(label, *arguments)
    print(f"Merge group check: {len(steps)} equal copies, {len(cases)} cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

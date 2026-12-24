#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Evaluate the job conditions of the reusable workflows for each event.

The push that the merge queue makes to the default branch repeats a tree its
merge_group run has tested. This states which jobs skip that push, which must
not, and that every other event still runs them.
"""
from __future__ import annotations

from pathlib import Path
import sys

from workflow_expressions import evaluate, load_workflow

QUEUE_BOT = "github-merge-queue[bot]"
QUEUE_PUSH = ("push", QUEUE_BOT)
OTHER_EVENTS = (("push", "someone"), ("push", "renovate[bot]"), ("pull_request", "someone"),
                ("pull_request", QUEUE_BOT), ("merge_group", QUEUE_BOT), ("schedule", "someone"),
                ("workflow_dispatch", "someone"))
ENABLED = {"run-mutation-tests": True}
SKIP_QUEUE_PUSH = {"security": ["composer-audit"], "license-check": ["php-licenses"],
                   "fuzz": ["fuzz-tests", "mutation-testing"]}
# Opengrep uploads its SARIF on push only. Release checks read the push runs of
# ci.yml and docs.yml by commit and need them to end in success, not skipped.
RUN_ON_QUEUE_PUSH = {"security": ["opengrep"], "ci": ["preflight", "gate"], "docs": ["render"], "e2e": ["preflight"]}


def main() -> int:
    directory = Path(sys.argv[1])
    workflows = {name: load_workflow(directory / f"{name}.yml") for name in ("security", "license-check", "fuzz", "e2e", "ci", "docs")}
    cases = 0

    def expect(name: str, job: str, event: tuple, expected: bool, inputs: dict | None = None, needs: dict | None = None):
        nonlocal cases
        defaults = {key: item.get("default", "") for key, item in workflows[name]["on"]["workflow_call"]["inputs"].items()}
        context = {"github": {"event_name": event[0], "actor": event[1]},
                   "inputs": {**defaults, **(ENABLED if inputs is None else inputs)},
                   "needs": needs or {}}
        actual = bool(evaluate(workflows[name]["jobs"][job].get("if", "always()"), context))
        assert actual == expected, f"{name}.yml {job} on {event}, inputs {inputs}, needs {needs}: runs={actual}, expected {expected}"
        cases += 1

    for name, jobs in SKIP_QUEUE_PUSH.items():
        for job in jobs:
            assert "needs" not in workflows[name]["jobs"][job], f"{name}.yml {job} waits for another job"
            expect(name, job, QUEUE_PUSH, False)
            for event in OTHER_EVENTS:
                expect(name, job, event, True)
    for name, jobs in RUN_ON_QUEUE_PUSH.items():
        for job in jobs:
            expect(name, job, QUEUE_PUSH, True)
    for event in OTHER_EVENTS:
        expect("security", "opengrep", event, True)
        expect("security", "opengrep", event, False, {"skip-opengrep": True})
        expect("security", "composer-audit", event, False, {"skip-composer-audit": True})
        expect("fuzz", "mutation-testing", event, False, {})

    # The fuzz job reports on every pull request, with or without a suite; only
    # its later steps depend on the detection.
    steps = workflows["fuzz"]["jobs"]["fuzz-tests"]["steps"]
    names = [step["name"] for step in steps]
    detected = names.index("Detect a fuzz testsuite")
    assert names[:detected] == ["Harden Runner", "Checkout"] and names[-1] == "Run Fuzz Tests", names
    assert workflows["fuzz"]["jobs"]["fuzz-tests"]["name"] == "Fuzz Tests", "rulesets and callers know the job by this name"
    for index, step in enumerate(steps):
        for wanted, found, expected in ((False, "false", False), (False, "true", True), (True, "false", True)):
            context = {"inputs": {"run-fuzz-tests": wanted}, "steps": {"detect": {"outputs": {"has-fuzz": found}}}}
            runs = bool(evaluate(step.get("if", "always()"), context))
            assert runs == (expected or index <= detected), f"fuzz step {step['name']}: runs={runs} for {context}"
            cases += 1

    # E2E: the preflight runs only where it has something to decide.
    assert workflows["e2e"]["jobs"]["preflight"]["name"] == "Preflight (event gate)", "a ruleset requires this name"
    for event in OTHER_EVENTS:
        expect("e2e", "preflight", event, event[0] == "push", {})
        expect("e2e", "preflight", event, True, {"skip-paths": "*.md"})
    for result, run, expected in (("skipped", "", True), ("success", "true", True), ("success", "false", False),
                                  ("failure", "", False), ("cancelled", "", False)):
        expect("e2e", "e2e", ("pull_request", "someone"), expected, {},
               {"preflight": {"result": result, "outputs": {"run": run}}})
    condition = workflows["e2e"]["jobs"]["e2e"]["if"]
    assert "cancelled()" in condition, "without a status function GitHub adds success() and skips the job after a skipped preflight"
    assert not evaluate(condition, {"needs": {"preflight": {"result": "skipped"}}}, cancelled=True), "a cancelled run starts no E2E job"

    print(f"Event conditions: {cases} cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

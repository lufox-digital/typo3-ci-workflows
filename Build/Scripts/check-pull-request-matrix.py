#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run ci.yml's preflight planners with a stand-in gh and count the cells of each job.

The cells are computed from the jobs' own strategy.matrix, so a job that does
not read the reduced plan fails here as well as a wrong plan.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from workflow_expressions import evaluate, load_workflow

PLANNERS = ("compact", "server", "bounds")
STANDARD = ("phpstan", "unit-tests", "acceptance-tests", "functional-tests", "functional-tests-sqlite")
QUEUE = {"type": "merge_queue", "parameters": {}}
PHP = ["8.2", "8.3", "8.4", "8.5"]
TYPO3 = ["^13.4", "^14.3"]
BOTH_ENDS = [("8.2", "^13.4"), ("8.5", "^14.3")]
ROWS = [{"php": "8.4", "typo3": "^14.3", "db": "mysql", "image": "mysql:8"},
        {"php": "8.4", "typo3": "^14.3", "db": "mariadb", "image": "mariadb:11"},
        {"php": "8.4", "typo3": "^14.3", "db": "postgres", "image": "postgres:16"}]
# What the notice says when nothing is left out.
KEPT_FULL = "full matrix"
GH = r"""gh() {
  printf '%s\n' "$*" >> "$CALLS"
  local answer=$RULES
  [[ "$2" != */branches/* || "$2" == */rules/branches/* ]] || answer=$BRANCH
  [[ "$answer" != unreadable ]] || return 1
  printf '%s' "$answer"
}
"""


def required(*contexts: str) -> dict:
    return {"type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": name} for name in contexts]}}


def classic(*contexts: str) -> dict:
    return {"name": "main", "protected": True, "protection": {
        "enabled": bool(contexts), "required_status_checks": {
            "enforcement_level": "everyone" if contexts else "off", "contexts": list(contexts),
            "checks": [{"context": name, "app_id": 15368} for name in contexts]}}}


GOOD_RULES = [QUEUE, required("ci / All CI checks", "e2e / E2E (TYPO3 ^13.4.21, fsc)")]


def text(value) -> str:
    return str(value).lower() if isinstance(value, bool) else str(value)


class Plan:
    """Run the planner steps for one caller and keep the preflight outputs."""

    def __init__(self, workflow: dict, rules=GOOD_RULES, branch=classic(), event="pull_request", base="main", pin=None,
                 **inputs):
        defaults = {name: item.get("default", "") for name, item in workflow["on"]["workflow_call"]["inputs"].items()}
        given = {name.replace("_", "-"): value for name, value in inputs.items()}
        assert given.keys() <= defaults.keys(), given
        self.context = {
            "inputs": {**defaults, "php-versions": json.dumps(PHP), "typo3-versions": json.dumps(TYPO3),
                       "run-functional-tests": True, **given},
            "github": {"event_name": event, "repository": "owner/repo", "token": "token",
                       "event": {"pull_request": {"base": {"ref": base}}} if event == "pull_request" else {}},
            "steps": {"gate": {"outputs": pin or {}}},
        }
        self.workflow, self.status, self.log = workflow, 0, ""
        with tempfile.TemporaryDirectory() as directory:
            calls = Path(directory, "calls")
            calls.touch()
            for step in workflow["jobs"]["preflight"]["steps"]:
                if step.get("id") not in PLANNERS or not evaluate(step.get("if", "always()"), self.context):
                    continue
                output = Path(directory, step["id"])
                output.touch()
                env = {name: text(evaluate(value, self.context)) for name, value in step["env"].items()}
                env.update(PATH=os.environ["PATH"], GITHUB_OUTPUT=str(output), CALLS=str(calls),
                           RULES=rules if isinstance(rules, str) else json.dumps(rules),
                           BRANCH=branch if isinstance(branch, str) else json.dumps(branch))
                result = subprocess.run(["bash", "-eo", "pipefail", "-c", GH + step["run"]], env=env,
                                        text=True, capture_output=True, timeout=30)
                self.status, self.log = result.returncode, self.log + result.stdout + result.stderr
                if self.status:
                    return
                self.context["steps"][step["id"]] = {
                    "outputs": dict(line.split("=", 1) for line in output.read_text().splitlines())}
            self.calls = calls.read_text().splitlines()
        self.outputs = {name: evaluate(value, self.context)
                        for name, value in workflow["jobs"]["preflight"]["outputs"].items()}
        self.context["needs"] = {"preflight": {"outputs": self.outputs}}

    def cells(self, job: str) -> list[tuple]:
        """Expand a job's matrix as GitHub does: the product, minus the excludes."""
        matrix = self.workflow["jobs"][job]["strategy"]["matrix"]
        matrix = ({key: evaluate(value, self.context) for key, value in matrix.items()}
                  if isinstance(matrix, dict) else evaluate(matrix, self.context))
        if "include" in matrix:
            return sorted((row["php"], row["typo3"]) for row in matrix["include"])
        product = [{"php": php, "typo3": typo3} for php in matrix["php"] for typo3 in matrix["typo3"]]
        return sorted((cell["php"], cell["typo3"]) for cell in product
                      if not any(all(cell[key] == value for key, value in entry.items()) for entry in matrix["exclude"]))


def main() -> int:
    workflow = load_workflow(Path(sys.argv[1]))
    cases = 0

    def check(label: str, expected: list[tuple], jobs=STANDARD, **arguments) -> Plan:
        nonlocal cases
        plan = Plan(workflow, **arguments)
        assert plan.status == 0, f"{label}: {plan.log}"
        for job in jobs:
            actual = plan.cells(job)
            assert actual == sorted(expected), f"{label}: {job} runs {actual}, expected {sorted(expected)}"
        cases += 1
        return plan

    every = [(php, typo3) for php in PHP for typo3 in TYPO3]
    bounds = {"pull_request_matrix": "bounds"}
    full = {"pull_request_matrix": "full"}

    check("default", BOTH_ENDS)
    # full asks the API nothing and leaves every matrix alone.
    plan = check("full", every, **full)
    assert plan.calls == [] and "bounds" not in plan.context["steps"], "full must not run the reduction"
    assert plan.outputs["server-matrix"] == json.dumps(
        {"php": PHP, "typo3": TYPO3, "exclude": []}, separators=(",", ":")), "full server matrix changed"

    plan = check("bounds", BOTH_ENDS, **bounds)
    assert plan.calls == ["api repos/owner/repo/rules/branches/main?per_page=100",
                          "api repos/owner/repo/branches/main"], plan.calls
    assert "PHP 8.2/TYPO3 ^13.4, PHP 8.5/TYPO3 ^14.3" in plan.log, plan.log
    plan = check("base branch with a slash", BOTH_ENDS, base="release/1.x", **bounds)
    assert plan.calls == ["api repos/owner/repo/rules/branches/release%2F1.x?per_page=100",
                          "api repos/owner/repo/branches/release%2F1.x"], plan.calls
    check("classic protection without a PHP cell", BOTH_ENDS,
          branch=classic("security / Composer Audit", "e2e / E2E (TYPO3 ^13.4.21, fsc)"), **bounds)

    for event in ("merge_group", "push", "schedule", "workflow_dispatch"):
        assert check(f"bounds on {event}", every, event=event, **bounds).calls == [], event

    for label, rules in {
        "API error": "unreadable",
        "no JSON": "<html>",
        "error object": {"message": "Not Found"},
        "no rules": [],
        "no queue": [GOOD_RULES[1]],
        "no required contexts": [QUEUE],
        "no aggregate": [QUEUE, required("ci / Preflight (event gate)")],
        "required PHPStan cell": [*GOOD_RULES, required("ci / PHPStan (8.4, ^14.3)")],
        "required compact cell": [*GOOD_RULES, required("ci / Tests (PHP 8.4, TYPO3 ^14.3)")],
        "required lint cell": [*GOOD_RULES, required("ci / Lint (8.2)")],
        "required PHPStan cell with a patch version": [*GOOD_RULES, required("ci / PHPStan (8.4.1, ^14.3)")],
        "required compact cell with a patch version": [*GOOD_RULES, required("ci / Tests (PHP 8.4.1, TYPO3 ^14.3)")],
        "a full page of rules": GOOD_RULES + [{"type": "deletion"}] * 98,
    }.items():
        assert KEPT_FULL in check(label, every, rules=rules, **bounds).log, label

    # The rules endpoint does not list what classic branch protection requires.
    for label, branch in {
        "API error": "unreadable",
        "no JSON": "<html>",
        "empty answer": "",
        "error object": {"message": "Not Found"},
        "no protection in the answer": {"name": "main", "protected": True},
        "required PHPStan cell": classic("ci / PHPStan (8.4, ^14.3)"),
        "required compact cell": classic("security / Composer Audit", "ci / Tests (PHP 8.4, TYPO3 ^14.3)"),
    }.items():
        assert KEPT_FULL in check(f"classic protection: {label}", every, branch=branch, **bounds).log, label

    three = {"typo3_versions": '["^14.3","^12.4","^13.4"]', **bounds}
    check("a TYPO3 major in between keeps its highest cell",
          [("8.2", "^12.4"), ("8.5", "^13.4"), ("8.5", "^14.3")], **three)
    check("PHP versions in numeric order", [("8.2", "^13.4"), ("8.10", "^13.4")],
          php_versions='["8.10","8.9","8.2"]', typo3_versions='["^13.4"]', **bounds)
    check("TYPO3 versions in numeric order", [("8.2", "^9.5"), ("8.3", "^10.4"), ("8.3", "^12.4")],
          php_versions='["8.2","8.3"]', typo3_versions='["^12.4","^9.5","^10.4"]', **bounds)
    check("excluded corners", [("8.3", "^13.4"), ("8.4", "^14.3")],
          matrix_exclude='[{"php":"8.2"},{"php":"8.5","typo3":"^14.3"}]', **bounds)
    plan = check("two cells", [("8.2", "^13.4"), ("8.2", "^14.3")], php_versions='["8.2"]', **bounds)
    assert plan.outputs["bounds-exclude"] == "" and KEPT_FULL in plan.log, "two cells are the full matrix"
    check("a version without a number", [(php, typo3) for php in PHP for typo3 in ("^13.4", "dev-main")],
          typo3_versions='["^13.4","dev-main"]', **bounds)

    # The harden-runner pin reduction applies where bounds does not.
    pin = {"pin-versions": '["8.2","8.4"]'}
    pinned = [(php, typo3) for php in ("8.2", "8.4") for typo3 in TYPO3]
    check("pin reduction of the full matrix", pinned, jobs=("unit-tests",), pin=pin, **full)
    check("bounds before the pin reduction", BOTH_ENDS, jobs=("unit-tests",), pin=pin, **bounds)

    # Explicit database rows are other engines, not neighbouring versions.
    rows = [(row["php"], row["typo3"]) for row in ROWS]
    plan = check("database rows", rows, jobs=("functional-tests",), functional_db_matrix=json.dumps(ROWS), **bounds)
    assert json.loads(plan.outputs["server-matrix"]) == {"include": ROWS}, "the gate expects the declared rows"
    assert plan.cells("functional-tests-sqlite") == BOTH_ENDS, "the SQLite primary beside database rows"

    compact = {"compact_jobs": True, "jobs": ("compact-tests",)}
    check("compact full", every, **compact, **full)
    plan = check("compact bounds", BOTH_ENDS, **compact, **bounds)
    assert plan.cells("phpstan") == BOTH_ENDS, "PHPStan in compact mode"
    ordered = {"typo3_versions": '["^12.4","^13.4","^14.3"]'}
    three_plan = check("compact with a TYPO3 major in between",
                       [("8.2", "^12.4"), ("8.5", "^13.4"), ("8.5", "^14.3")], **compact, **bounds, **ordered)
    primary = {"php_versions": '["8.3","8.2","8.4","8.5"]', "typo3_versions": '["^14.3","^13.4"]'}
    primary_plan = check("compact keeps the primary cell", [*BOTH_ENDS, ("8.3", "^14.3")],
                         **compact, **bounds, **primary)

    # One cell of each PHP version left runs its syntax check, also where the
    # full matrix gives that check to a cell that is left out. Every other
    # field is the one of the full matrix.
    for label, reduced, inputs in (("two TYPO3 versions", plan, {}),
                                   ("three TYPO3 versions", three_plan, ordered),
                                   ("another primary PHP", primary_plan, primary)):
        before = json.loads(Plan(workflow, compact_jobs=True, **full, **inputs).outputs["compact-matrix"])
        after = json.loads(reduced.outputs["compact-matrix"])
        linted = [cell["php"] for cell in after if cell["lint"]]
        assert sorted(linted) == sorted({cell["php"] for cell in after}), \
            f"compact lint cells, {label}: PHP {linted} of {after}"
        fields = [{**cell, "lint": None} for cell in before]
        assert all({**cell, "lint": None} in fields for cell in after), f"a kept compact cell lost a field, {label}"
        cases += 1

    for mode in ("", "Bounds", "lowest"):
        for event in ("pull_request", "merge_group"):
            plan = Plan(workflow, pull_request_matrix=mode, event=event)
            assert plan.status == 1 and "::error::pull-request-matrix must be" in plan.log, (mode, event, plan.log)
            cases += 1

    print(f"Pull request matrix: {cases} cases passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

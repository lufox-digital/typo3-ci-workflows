#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compare what the texts on skipped matrix jobs say with the names the jobs report.

GitHub does not expand a skipped matrix job: it reports one check without the
matrix values. The texts said that such a job satisfies a ruleset that requires
its cells. Measured on a pull request of t3x-nr-llm at 45b949e8, whose
preflight skipped a call of ci.yml: the ruleset required MISSING, the call
reported REPORTED and GATE.
"""
from __future__ import annotations

from pathlib import Path
import re
import sys

from workflow_expressions import load_workflow

MISSING, REPORTED, GATE = "Functional Tests (8.4, ^14.3)", "Functional Tests", "All CI checks"
WRONG = re.compile(r"`?skipped`?,?( which)? satisfies the ruleset")


def main() -> int:
    root = Path(__file__).resolve().parents[2]
    texts = {"README.md, Path gating": (root / "README.md").read_text().split("### Path gating\n", 1)[1].split("\n---\n", 1)[0]}
    for name in ("ci", "e2e"):
        workflow = load_workflow(root / f".github/workflows/{name}.yml")
        jobs = workflow["jobs"]
        assert any("matrix" in job.get("strategy", {}) for job in jobs.values()), f"{name}.yml has no matrix job"
        for option, definition in workflow["on"]["workflow_call"]["inputs"].items():
            if option in ("skip-paths", "skip-runner-pin-only"):
                texts[f"{name}.yml, {option}"] = definition["description"]
        if name == "ci":
            names = {job.get("name", key) for key, job in jobs.items()}
            assert REPORTED in names and MISSING not in names, "ci.yml: the skipped job reports another name"
            assert GATE in names and jobs["gate"]["if"] == "${{ always() }}" and "strategy" not in jobs["gate"], f"ci.yml: {GATE} does not report on every run"
        else:
            assert not any(job.get("name") == "All E2E checks" for job in jobs.values()), "e2e.yml has a gate job now, correct its texts"
    assert len(texts) == 4, sorted(texts)
    for place, text in texts.items():
        text = " ".join(text.replace("\n>", "\n").split())
        assert not WRONG.search(text), f"{place}: says that a skipped matrix job satisfies the ruleset"
        assert "without the matrix values" in text, f"{place}: does not say which name a skipped matrix job reports"
        assert GATE in text or place.startswith("e2e.yml") and "fixed name" in text, f"{place}: does not say what to require instead"
    print(f"{len(texts)} texts name the check to require when a matrix is skipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

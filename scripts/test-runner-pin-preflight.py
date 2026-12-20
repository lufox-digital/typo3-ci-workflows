"""Exercise the actual preflight shell with a stubbed compare API."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

workflow = Path(__file__).resolve().parents[1] / ".github/workflows/ci.yml"
gate = (
    workflow.read_text()
    .split("      - id: gate\n", 1)[1]
    .split("        run: |\n", 1)[1]
)
script = ""
for line in gate.splitlines():
    if line.strip() and not line.startswith("          "):
        break
    script += line[10:] + "\n"

old = "        uses: step-security/harden-runner@" + "a" * 40 + " # v2.23.0"
new = old.replace("a" * 40, "b" * 40).replace("23", "24")
patch = f"@@ -1 +1 @@\n-{old}\n+{new}"
pin = {
    "filename": ".github/workflows/checks.yml",
    "status": "modified",
    "additions": 1,
    "deletions": 1,
    "patch": patch,
}


def check(
    expected,
    files,
    enabled="true",
    event="pull_request",
    php="",
    cells=None,
    reduced=None,
    versions=None,
    expected_versions=None,
    coverage=False,
    exclusions=(),
):
    with tempfile.NamedTemporaryFile() as output:
        env = dict(
            os.environ,
            GITHUB_OUTPUT=output.name,
            SKIP_RUNNER_PIN=enabled,
            PIN_PHP=php,
            STANDARD_VERSIONS=json.dumps(versions) if versions is not None else "",
            COVERAGE=json.dumps(coverage),
            EXCLUSIONS=json.dumps(exclusions),
            COMPACT_MATRIX=json.dumps(cells),
            EVENT=event,
            REF_NAME="feature",
            DEFAULT_BRANCH="main",
            SKIP_PATHS="",
            PR_BASE_SHA="base",
            PR_HEAD_SHA="head",
            REPO="test/test",
            RESPONSE=json.dumps({"files": files}),
        )
        subprocess.run(
            ["bash", "-c", 'gh() { echo "$RESPONSE"; }\n' + script], check=True, env=env
        )
        values = dict(
            line.split("=", 1) for line in output.read().decode().splitlines()
        )
        assert json.loads(values.get("pin-versions", "null")) == expected_versions, (
            values
        )
        assert values["run"] == expected, files
        assert json.loads(values.get("pin-matrix", "null")) == reduced, values


check("false", [pin])
check("false", [dict(pin, additions=2, deletions=2, patch=patch + "\n" + patch)])
check("true", [pin], enabled="false")
check("true", [pin], event="merge_group")
check("true", [])
check("true", [pin, {"filename": "src/example.php"}])
for change in (
    {"status": "renamed"},
    {"additions": 2},
    {"patch": None},
    {"filename": ".github/workflows/ci.yml"},
    {"patch": patch + " extra"},
    {"patch": patch.replace("\n+", "\n context\n+")},
    {"patch": patch.replace("step-security", "another-owner")},
):
    check("true", [dict(pin, **change)])

matrix = [
    {
        "php": version,
        "typo3": core,
        "primary": version == "8.2" and core == "^13.4",
        "functional_coverage": version == "8.4",
    }
    for version in ("8.2", "8.3", "8.4", "8.5", "8.6")
    for core in ("^13.4", "^14.3")
]
compact = {"enabled": "false", "php": "8.4", "cells": matrix}
keep = matrix[:2] + matrix[4:6]
check("true", [pin], **compact, reduced=keep)
check("true", [pin], **compact, event="merge_group")
check("true", [pin, {"filename": "composer.json"}], **compact)
check("true", [dict(pin, patch=patch.replace("b" * 40, "a" * 40))], **compact)
check("true", [pin], enabled="false", php="8.1", cells=matrix)
check("true", [pin], enabled="false", php="8.4", cells=matrix[:5] + matrix[6:])
check("true", [pin], enabled="false", php="8.3", cells=matrix, reduced=matrix[:6])

standard = {
    "enabled": "false",
    "php": "8.4",
    "versions": ["8.2", "8.3", "8.4", "8.5", "8.6"],
}
check("true", [pin], **standard, expected_versions=["8.2", "8.4"])
check("true", [pin], **standard, event="merge_group")
check("true", [pin], **standard, event="push")
check("true", [pin], **standard, coverage=True)
check("true", [pin], **standard, exclusions=[{"php": "8.4"}])
check("true", [pin, {"filename": "composer.lock"}], **standard)
check("true", [pin], **dict(standard, php="8.1"))
check("true", [pin], **dict(standard, php="8.2"))

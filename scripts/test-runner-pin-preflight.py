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


def check(expected, files, enabled="true", event="pull_request"):
    with tempfile.NamedTemporaryFile() as output:
        env = dict(
            os.environ,
            GITHUB_OUTPUT=output.name,
            SKIP_RUNNER_PIN=enabled,
            EVENT=event,
            SKIP_PATHS="",
            PR_BASE_SHA="base",
            PR_HEAD_SHA="head",
            REPO="test/test",
            RESPONSE=json.dumps({"files": files}),
        )
        subprocess.run(
            ["bash", "-c", 'gh() { echo "$RESPONSE"; }\n' + script], check=True, env=env
        )
        assert output.read().decode().strip() == f"run={expected}", files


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

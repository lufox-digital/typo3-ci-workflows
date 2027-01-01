#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Prepare immutable vendor inputs, then test collection without network/uploads.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW="$(realpath "${1:-.github/workflows/ci.yml}")"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# The commit under test is the one the workflow pins, so an update of the action
# is tested with its own files. Every step has to pin the same commit; a tag or
# a short hash counts as another pin and fails the pattern.
ACTION_COMMIT="$(yq -r '.jobs[].steps[]?.uses | select(. != null) | select(test("^codecov/codecov-action@"))' "$WORKFLOW" | sort -u | cut -d@ -f2)"
if [[ ! "$ACTION_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
    echo "::error::$WORKFLOW does not pin codecov-action to exactly one commit" >&2
    exit 1
fi

# Prepared resources support an entirely offline local run:
# CODECOV_FIXTURE_PYTHON is a Python with codecov-cli, whose version and SHA256
# bytes the fixture always verifies, and CODECOV_FIXTURE_ACTION_REPO is a clone of
# codecov-action that holds the pinned commit.
FIXTURE_PYTHON="${CODECOV_FIXTURE_PYTHON:-}"
ACTION_REPO="${CODECOV_FIXTURE_ACTION_REPO:-}"
if [[ -z "$FIXTURE_PYTHON" ]]; then
    python3 -m venv "$TMP/venv"
    FIXTURE_PYTHON="$TMP/venv/bin/python"
    "$FIXTURE_PYTHON" -m pip install --disable-pip-version-check --no-cache-dir 'codecov-cli==11.3.2'
fi
if [[ -z "$ACTION_REPO" ]]; then
    ACTION_REPO="$TMP/vendor"
    git init --quiet "$ACTION_REPO"
    git -C "$ACTION_REPO" -c protocol.allow=never -c protocol.https.allow=always \
        fetch --quiet --depth 1 https://github.com/codecov/codecov-action.git "$ACTION_COMMIT"
fi
# The files come out of the commit itself, and git names a commit by the hash of
# its content, so they cannot belong to another version.
ACTION_DIR="$TMP/action"
mkdir -p "$ACTION_DIR"
for path in action.yml dist/codecov.sh; do
    git -C "$ACTION_REPO" show "$ACTION_COMMIT:$path" > "$ACTION_DIR/$(basename "$path")"
done

"$FIXTURE_PYTHON" "$SCRIPT_DIR/check-codecov-collection.py" \
    --workflow "$WORKFLOW" --wrapper "$ACTION_DIR/codecov.sh" --action "$ACTION_DIR/action.yml" \
    --action-commit "$ACTION_COMMIT"

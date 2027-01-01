#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Prepare immutable vendor inputs, then test collection without network/uploads.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
WORKFLOW="$(realpath "${1:-.github/workflows/ci.yml}")"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# The commit under test is the one the workflow pins, so an update of the action
# is tested with its own files. All uploads have to pin the same commit.
ACTION_COMMIT="$(grep -oE 'codecov/codecov-action@[0-9a-f]{40}' "$WORKFLOW" | sort -u | cut -d@ -f2)"
if [[ ! "$ACTION_COMMIT" =~ ^[0-9a-f]{40}$ ]]; then
    echo "::error::$WORKFLOW does not pin codecov-action to exactly one commit" >&2
    exit 1
fi

# Prepared resources support an entirely offline local run. The Python fixture
# always verifies the collector package version and its SHA256 bytes.
FIXTURE_PYTHON="${CODECOV_FIXTURE_PYTHON:-}"
ACTION_DIR="${CODECOV_FIXTURE_ACTION_DIR:-}"
if [[ -z "$FIXTURE_PYTHON" ]]; then
    python3 -m venv "$TMP/venv"
    FIXTURE_PYTHON="$TMP/venv/bin/python"
    "$FIXTURE_PYTHON" -m pip install --disable-pip-version-check --no-cache-dir 'codecov-cli==11.3.2'
fi
if [[ -z "$ACTION_DIR" ]]; then
    ACTION_DIR="$TMP/action"
    mkdir -p "$ACTION_DIR"
    # git checks every object it receives against its hash, so the files are the
    # ones of the pinned commit.
    git init --quiet "$TMP/vendor"
    git -C "$TMP/vendor" -c protocol.allow=never -c protocol.https.allow=always \
        fetch --quiet --depth 1 https://github.com/codecov/codecov-action.git "$ACTION_COMMIT"
    for path in action.yml dist/codecov.sh; do
        git -C "$TMP/vendor" show "$ACTION_COMMIT:$path" > "$ACTION_DIR/$(basename "$path")"
    done
fi

"$FIXTURE_PYTHON" "$SCRIPT_DIR/check-codecov-collection.py" \
    --workflow "$WORKFLOW" --wrapper "$ACTION_DIR/codecov.sh" --action "$ACTION_DIR/action.yml" \
    --action-commit "$ACTION_COMMIT"

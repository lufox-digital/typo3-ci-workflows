#!/usr/bin/env bash
#
# The input image-processor promises a program to the functional tests. Two
# things have to hold: every job that runs them has the step in front of them,
# and the step says CI_IMAGE_PROCESSOR=true only when the program is there. A
# test reads that variable and fails instead of skipping.
#
# The step's own bash runs here, with stand-ins for sudo and gm.
#
# Usage: check-image-processor.sh [path/to/ci.yml]

set -uo pipefail

WORKFLOW="${1:-.github/workflows/ci.yml}"
[[ -f "${WORKFLOW}" ]] || { printf 'not found: %s\n' "${WORKFLOW}" >&2; exit 2; }

STEP='Install GraphicsMagick'
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
FAILED=0

fail() { printf '  FAIL: %s\n' "${1}" >&2; FAILED=1; return 0; }
pass() { printf '  ok: %s\n' "${1}"; return 0; }

printf 'Image processor (%s)\n' "${WORKFLOW}"
yq -o json '.' "${WORKFLOW}" > "${TMP}/ci.json"

if [[ "$(jq -r '.on.workflow_call.inputs["image-processor"].default' "${TMP}/ci.json")" == false ]]; then
    pass 'the input is off by default'
else
    fail 'the input has to be off by default'
fi

jobs="$(jq -r '.jobs | to_entries[] | select(any(.value.steps[]?; .name == "Run functional tests")) | .key' "${TMP}/ci.json")"
[[ -n "${jobs}" ]] || fail 'no job runs functional tests: this check looks for the wrong step name'
while IFS= read -r job; do
    [[ -n "${job}" ]] || continue
    if jq -e --arg j "${job}" --arg s "${STEP}" '
        .jobs[$j].steps
        | (map(.name) | index($s)) as $install
        | $install != null
          and $install < (map(.name) | index("Run functional tests"))
          and (.[$install].if | contains("inputs.image-processor"))
          and (.[$install]["continue-on-error"] // false) == false
        ' "${TMP}/ci.json" > /dev/null; then
        pass "${job}: the step stands in front of the tests"
    else
        fail "${job}: '${STEP}' is missing, stands behind the tests, or does not ask for the input"
    fi
done <<< "${jobs}"

if [[ "$(jq -r --arg s "${STEP}" '[.jobs[].steps[]? | select(.name == $s) | .run] | unique | length' "${TMP}/ci.json")" == 1 ]]; then
    pass 'every job runs the same command'
else
    fail 'the jobs run different commands'
fi

jq -r --arg s "${STEP}" '[.jobs[].steps[]? | select(.name == $s) | .run][0]' "${TMP}/ci.json" > "${TMP}/step.sh"

# The program has a fixed path, because TYPO3 reads it from there.
run_step() { # <exit code of apt-get> <program: yes|no> -> exit code of the step
    local bin="${TMP}/bin" root="${TMP}/root"
    rm -rf "${bin}" "${root}"; mkdir -p "${bin}" "${root}"; : > "${TMP}/env"
    printf '#!/usr/bin/env bash\nexit %s\n' "${1}" > "${bin}/sudo"
    chmod +x "${bin}/sudo"
    if [[ "${2}" == yes ]]; then
        printf '#!/usr/bin/env bash\necho "GraphicsMagick 1.3"\n' > "${root}/gm"
        chmod +x "${root}/gm"; cp "${root}/gm" "${bin}/gm"
    fi
    sed "s#/usr/bin/gm#${root}/gm#g" "${TMP}/step.sh" > "${TMP}/run.sh"
    PATH="${bin}:/usr/bin:/bin" GITHUB_ENV="${TMP}/env" bash -e "${TMP}/run.sh" > "${TMP}/out" 2>&1
}

expect() { # <name> <apt exit code> <program> <expected: works|fails>
    local status=0 says=no
    run_step "${2}" "${3}" || status=$?
    grep -qx 'CI_IMAGE_PROCESSOR=true' "${TMP}/env" && says=yes
    if [[ "${4}" == works && "${status}" -eq 0 && "${says}" == yes ]] \
        || [[ "${4}" == fails && "${status}" -ne 0 && "${says}" == no ]]; then
        pass "${1}"
    else
        fail "${1}: exit ${status}, variable written: ${says}"
    fi
}

expect 'an installed program is announced' 0 yes works
expect 'a failed installation fails the job and announces nothing' 100 no fails
expect 'a missing program fails the job, also when apt-get reports success' 0 no fails

exit "${FAILED}"

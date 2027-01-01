#!/usr/bin/env bash
#
# The release gate waits for other workflows and has to say which one it waited
# for when the time is over. That works only while the limit of its job is above
# every wait that the step accepts: GitHub cancels a job at its limit, and a
# cancelled job prints no error.
#
# The step's own bash runs here, with stand-ins for gh, date and sleep: sleep
# moves the clock that date reads.
#
# Usage: check-release-gate.sh [path/to/release-gate.yml]

set -uo pipefail

WORKFLOW="${1:-.github/workflows/release-gate.yml}"
[[ -f "${WORKFLOW}" ]] || { printf 'not found: %s\n' "${WORKFLOW}" >&2; exit 2; }

STEP='Wait for the required workflows'
TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT
FAILED=0
CASES=0

check() { # <name> <expected> <actual>
    CASES=$((CASES + 1))
    if [[ "${2}" == "${3}" ]]; then
        printf '  ok: %s\n' "${1}"
    else
        printf '  FAIL: %s: expected "%s", got "%s"\n' "${1}" "${2}" "${3}" >&2
        FAILED=1
    fi
}

printf 'Release gate (%s)\n' "${WORKFLOW}"
yq -o json '.' "${WORKFLOW}" > "${TMP}/wf.json"
jq -r --arg s "${STEP}" '[.jobs[].steps[]? | select(.name == $s) | .run][0] // empty' "${TMP}/wf.json" > "${TMP}/step.sh"
[[ -s "${TMP}/step.sh" ]] || { printf '  FAIL: no step "%s"\n' "${STEP}" >&2; exit 1; }

input() { jq -r --arg i "${1}" '.on.workflow_call.inputs[$i].default' "${TMP}/wf.json"; }
# What GitHub makes of the limit of the job for a given timeout-minutes.
job_limit() {
    local limit
    limit="$(jq -r '.jobs.gate["timeout-minutes"]' "${TMP}/wf.json")"
    [[ "${limit}" == *inputs.timeout-minutes* ]] && limit="${1}"
    printf '%s' "${limit}"
}

mkdir "${TMP}/bin"
cat > "${TMP}/bin/date" << 'STUB'
#!/usr/bin/env bash
cat "${CLOCK}"
STUB
cat > "${TMP}/bin/sleep" << 'STUB'
#!/usr/bin/env bash
echo $(( $(cat "${CLOCK}") + ${1%%.*} )) > "${CLOCK}"
STUB
# The run is finished from DONE_AT on; each call takes one second.
cat > "${TMP}/bin/gh" << 'STUB'
#!/usr/bin/env bash
now=$(cat "${CLOCK}")
echo $(( now + 1 )) > "${CLOCK}"
echo "${now}" >> "${CALLS}"
if (( now >= DONE_AT )); then
    echo '{"status":"completed","conclusion":"success","html_url":"https://x/runs/1"}'
else
    echo '{"status":"in_progress","conclusion":null,"html_url":"https://x/runs/1"}'
fi
STUB
chmod +x "${TMP}"/bin/*

# run <finished at, seconds after the start> [timeout] [interval]; GitHub runs a
# step without a shell key with "bash -e".
run() {
    echo 1000 > "${TMP}/clock"; : > "${TMP}/calls"
    OUT="$(PATH="${TMP}/bin:${PATH}" CLOCK="${TMP}/clock" CALLS="${TMP}/calls" DONE_AT=$(( 1000 + ${1} )) \
        REQUIRED_WORKFLOWS=ci.yml SHA_INPUT=0123456789012345678901234567890123456789 GITHUB_REPOSITORY=o/r \
        CALLER_WORKFLOW_REF=o/r/.github/workflows/release.yml@refs/tags/v1 GITHUB_STEP_SUMMARY=/dev/null \
        GRACE_SECONDS="$(input grace-seconds)" TIMEOUT_MINUTES="${2:-$(input timeout-minutes)}" \
        POLL_INTERVAL="${3:-$(input poll-interval-seconds)}" bash -e "${TMP}/step.sh" 2>&1)"
    RC=$?
    TOOK=$(( $(cat "${TMP}/clock") - 1000 ))
}
says() { grep -cF -- "${1}" <<< "${OUT}"; }
in_time() { (( TOOK <= $(job_limit "${1}") * 60 - 120 )) && echo yes || echo "no, ${TOOK}s"; }

run 0
check 'finished already: green' '0 1' "${RC} $(wc -l < "${TMP}/calls" | tr -d ' ')"
run 3600
check 'finished after an hour: green' 0 "${RC}"
run 999999
check 'never finished: red' 1 "${RC}"
check 'the error is printed once' 1 "$(says '::error::Timed out after 120 minutes')"
check 'two minutes before the job limit or earlier' yes "$(in_time "$(input timeout-minutes)")"
run 999999 355
check 'the longest wait ends with the error' '1 1' "${RC} $(says '::error::Timed out after 355 minutes')"
check 'and before the job limit' yes "$(in_time 355)"
run 999999 355 7200
check 'also with a long time between two polls' yes "$(in_time 355)"
run 999999 1 0.5
check 'a fraction of a second between two polls still works' '1 1' "${RC} $(says '::error::Timed out after 1 minutes')"
run 0 356
check 'a wait that the job cannot cover is refused' 1 "${RC}"
check 'before the first call' 0 "$(wc -l < "${TMP}/calls" | tr -d ' ')"
check 'and the limit is named' 1 "$(says 'can be at most 355')"

printf '%s cases\n' "${CASES}"
exit "${FAILED}"

#!/usr/bin/env bash
#
# The job that waits for Packagist had one input for its own limit and for the
# limit of its loop. The job started first, so it was always cancelled before
# the loop could print its error. A copy in the cache of Packagist also lives
# longer than the loop ran.
#
# The step's own bash runs here, with stand-ins for curl, date and sleep: sleep
# moves the clock that date reads.
#
# Usage: check-packagist-wait.sh [path/to/publish-to-packagist.yml]

set -uo pipefail

WORKFLOW="${1:-.github/workflows/publish-to-packagist.yml}"
[[ -f "${WORKFLOW}" ]] || { printf 'not found: %s\n' "${WORKFLOW}" >&2; exit 2; }

STEP='Poll Packagist until version visible'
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

printf 'Waiting for Packagist (%s)\n' "${WORKFLOW}"
yq -o json '.' "${WORKFLOW}" > "${TMP}/wf.json"
jq -r --arg s "${STEP}" '[.jobs[].steps[]? | select(.name == $s) | .run][0] // empty' "${TMP}/wf.json" > "${TMP}/step.sh"
[[ -s "${TMP}/step.sh" ]] || { printf '  FAIL: no step "%s"\n' "${STEP}" >&2; exit 1; }

input() { jq -r --arg i "${1}" '.on.workflow_call.inputs[$i].default' "${TMP}/wf.json"; }
# shellcheck disable=SC2016  # an expression of the workflow, not of this script
check 'the job limit has an input of its own' '${{ inputs.job-timeout-minutes }}' "$(jq -r '.jobs.verify["timeout-minutes"]' "${TMP}/wf.json")"

mkdir "${TMP}/bin"
cat > "${TMP}/bin/date" << 'STUB'
#!/usr/bin/env bash
cat "${CLOCK}"
STUB
cat > "${TMP}/bin/sleep" << 'STUB'
#!/usr/bin/env bash
echo $(( $(cat "${CLOCK}") + ${1%%.*} )) > "${CLOCK}"
STUB
# The version is listed from LISTED_AT on; each call takes one second.
cat > "${TMP}/bin/curl" << 'STUB'
#!/usr/bin/env bash
now=$(cat "${CLOCK}")
echo $(( now + 1 )) > "${CLOCK}"
echo "${now}" >> "${CALLS}"
# The cache in front: a copy lives for 900 seconds.
if [[ -n "${CACHE:-}" ]]; then
    fetched=$(cat "${CACHE}" 2> /dev/null || echo -9999)
    if (( now - fetched >= 900 )); then echo "${now}" > "${CACHE}"; fetched="${now}"; fi
    now="${fetched}"
fi
while (( $# )); do
    [[ "${1}" == -D ]] && printf 'HTTP/2 200\r\nLast-Modified: Fri, 01 Jan 2027 00:00:00 GMT\r\n\r\n' > "${2}"
    shift
done
[[ "${ANSWER:-}" == none ]] && { echo 'curl: (28) timed out' >&2; exit 28; }
new=''
(( now >= LISTED_AT )) && new='{"version":"v1.2.3"},'
echo "{\"packages\":{\"o/p\":[${new}{\"version\":\"v1.2.2\"}]}}"
STUB
chmod +x "${TMP}"/bin/*

# run <listed at, seconds after the start> [timeout] [job timeout]; GitHub runs
# a step without a shell key with "bash -e".
run() {
    echo 1000 > "${TMP}/clock"; : > "${TMP}/calls"; rm -f "${TMP}/copy"
    OUT="$(PATH="${TMP}/bin:${PATH}" CLOCK="${TMP}/clock" CALLS="${TMP}/calls" LISTED_AT=$(( 1000 + ${1} )) \
        CACHE="${CACHED:+${TMP}/copy}" \
        PACKAGE=o/p VERSION=1.2.3 TIMEOUT_MINUTES="${2:-$(input timeout-minutes)}" \
        JOB_TIMEOUT_MINUTES="${3:-$(input job-timeout-minutes)}" POLL_INTERVAL="${4:-$(input poll-interval-seconds)}" \
        bash -e "${TMP}/step.sh" 2>&1)"
    RC=$?
    TOOK=$(( $(cat "${TMP}/clock") - 1000 ))
}
says() { grep -cF -- "${1}" <<< "${OUT}"; }

run 0
check 'listed at once: green' 0 "${RC}"
check 'one call' 1 "$(wc -l < "${TMP}/calls" | tr -d ' ')"
run 120
check 'listed after two minutes: green' 0 "${RC}"
check 'without the notice' 0 "$(says '::notice::')"
CACHED=1
for listed in 1 100 179 590; do
    run "${listed}"
    check "a cache, listed ${listed}s after the first poll: green" 0 "${RC}"
done
check 'the notice says why it waits' 1 "$(says 'old copy of its cache')"
# The worst copy: a poll every 16 seconds (15 and one for the call) replaces the
# first copy after 912 seconds, one second before the version is there.
run 913 20 40
check 'a copy that was fetched late and just before the version: green' 0 "${RC}"
CACHED=''
run 999999
check 'never listed: red' 1 "${RC}"
check 'the error is printed once' 1 "$(says '::error::Timed out waiting for Packagist to list 1.2.3')"
check 'with the age of the answer' 1 "$(says 'was modified: Fri, 01 Jan 2027 00:00:00 GMT')"
in_time() { (( TOOK <= ${1} * 60 - 120 )) && echo yes || echo "no, ${TOOK}s"; }
check 'two minutes before the job limit or earlier' yes "$(in_time "$(input job-timeout-minutes)")"
run 999999 27 46 300
check 'also with a long time between two polls' yes "$(in_time 46)"
run 999999 10 29 1800
check 'and with one that is longer than the wait' yes "$(in_time 29)"
run 3 10 29 0.5
check 'a fraction of a second between two polls works' '0 1' "${RC} $(says 'retrying in 0.5s' | sed 's/^[1-9].*/1/')"
ANSWER=none; export ANSWER
run 0
unset ANSWER
check 'no answer at all: red, not green' 1 "${RC}"
check 'and the error is printed' 1 "$(says '::error::Timed out')"
run 0 12 30
check 'a job limit below the wait is refused' 1 "${RC}"
check 'before the first call' 0 "$(wc -l < "${TMP}/calls" | tr -d ' ')"
check 'and the number is named' 1 "$(says 'has to be at least 31')"

printf '%s cases\n' "${CASES}"
exit "${FAILED}"

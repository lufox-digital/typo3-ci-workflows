#!/usr/bin/env bash
#
# Checks that `runTests.sh -t <version>` switches the whole TYPO3 set.
# `composer update typo3/cms-core` keeps the packages that require core at their
# locked version, so `-t 13.4` on a TYPO3 14 lock failed to resolve, and
# without a composer.lock composer refuses the partial update. The autoloader
# needs a composer process of its own, because the update replaces the plugin
# that writes it.
#
# The runner is executed against a fixture extension, with a stand-in `docker`
# first on PATH that records the calls and starts nothing.
#
# Usage: check-runner-typo3-switch.sh [path/to/runTests.sh]

set -uo pipefail

RUNNER="${1:-assets/Build/Scripts/runTests.sh}"
[[ -f "${RUNNER}" ]] || { printf 'not found: %s\n' "${RUNNER}" >&2; exit 2; }
RUNNER="$(realpath "${RUNNER}")"

TMP="$(mktemp -d)"
trap 'rm -rf "${TMP}"' EXIT

FAILED=0
fail() { printf '  FAIL: %s\n' "${1}" >&2; FAILED=1; return 0; }
pass() { printf '  ok: %s\n' "${1}"; return 0; }

mkdir -p "${TMP}/bin" "${TMP}/ext/Build/Scripts"
cat > "${TMP}/bin/docker" <<'STUB'
#!/usr/bin/env bash
printf '%s\n' "$*" >> "${STUB_LOG}"
exit 0
STUB
chmod +x "${TMP}/bin/docker"
printf '{"name":"netresearch/fixture-switch","require":{"php":"^8.2"},"extra":{"typo3/cms":{"extension-key":"fixture"}}}\n' \
    > "${TMP}/ext/composer.json"
printf 'suite_ok() { return 0; }\n' > "${TMP}/ext/Build/Scripts/runTests.conf"

# $1 log file, rest: runner arguments
run() {
    local log="${1}"
    shift
    : > "${log}"
    (
        cd "${TMP}/ext" || exit 1
        PATH="${TMP}/bin:${PATH}" STUB_LOG="${log}" "${RUNNER}" -b docker "$@" </dev/null >/dev/null 2>&1
    )
}

LOG="${TMP}/switch.log"
run "${LOG}" -s ok -t 13.4 || fail "-t 13.4: exit $?"

mapfile -t steps < <(sed -n 's/^run .* composer \(require\|update\|dump-autoload\)\( .*\)\{0,1\}$/\1\2/p' "${LOG}")
if [[ "${#steps[@]}" -ne 3 ]]; then
    fail "expected require, update and dump-autoload, got ${#steps[@]} composer calls: ${steps[*]:-none}"
else
    [[ "${steps[0]}" == "require "*"typo3/cms-core:^13.4" ]] \
        && pass "the constraint is required" || fail "first call: ${steps[0]}"
    [[ "${steps[1]}" == "update "*"--with-all-dependencies"* && "${steps[1]}" != *typo3/* ]] \
        && pass "the update names no package" || fail "second call: ${steps[1]}"
    [[ "${steps[1]}" == *"--no-autoloader"* && "${steps[2]}" == "dump-autoload"* ]] \
        && pass "a separate process dumps the autoloader" || fail "third call: ${steps[2]}"
fi

run "${TMP}/plain.log" -s ok || fail "without -t: exit $?"
if grep -q ' composer ' "${TMP}/plain.log"; then
    fail "without -t the runner changes the installed packages"
else
    pass "without -t nothing is installed"
fi

exit "${FAILED}"

#!/usr/bin/env bash
#
# Runs the step "Check ext_conf_template.txt for cut descriptions" (ci.yml)
# against fixtures. TYPO3 splits the comment of a setting at every ";" and
# shows only the parts with the key cat, type or label. The step must name each
# text that is lost, with its line, and pass every template that loses none.
# The compact job must run the same command.
#
# Usage: check-setting-descriptions.sh ci.yml

set -uo pipefail

[[ $# -eq 1 && -f "$1" ]] || { printf 'usage: %s ci.yml\n' "$0" >&2; exit 2; }
WORKFLOW="$1"
NAME='Check ext_conf_template.txt for cut descriptions'

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
CASES=0
FAILED=0

yq -o json '.jobs' "$WORKFLOW" \
    | jq -r --arg name "$NAME" '[.[].steps[]? | select(.name == $name) | .run] | if length == 1 then .[0] else error("expected one step, found \(length)") end' \
    > "$TMP/step.sh"
[[ -s "$TMP/step.sh" ]] || { printf '%s: no single step named %s\n' "$WORKFLOW" "$NAME" >&2; exit 2; }

# expect NAME STATUS [NEEDLE]: runs the step on the template from stdin.
expect() {
    local name="$1" status="$2" needle="$3" got=0 out
    CASES=$((CASES + 1))
    mkdir -p "$TMP/case"
    cat > "$TMP/case/ext_conf_template.txt"
    out="$(cd "$TMP/case" && bash -euo pipefail "$TMP/step.sh" 2>&1)" || got=$?
    if [[ "$got" == "$status" && "$out" == *"$needle"* ]]; then
        printf '  ok: %s\n' "$name"
    else
        printf '  FAIL: %s: exit %s, expected %s with "%s" in: %s\n' "$name" "$got" "$status" "$needle" "$out" >&2
        FAILED=1
    fi
    return 0
}

expect 'a complete description' 0 'OK' <<'TXT'
# cat=basic; type=string; label=Folder: where the images are, for example fileadmin/team/
folder = fileadmin/
TXT

expect 'no space, another order and an empty last part' 0 'OK' <<'TXT'
#label=Folder;cat=basic;type=options[One=1,Two=2];
folder = 1
TXT

expect 'a semicolon in the description' 1 'file=ext_conf_template.txt,line=4::TYPO3 does not show this text' <<'TXT'
# cat=basic; type=string; label=First
first = 1

# cat=basic; type=string; label=Second: this is shown; this is lost
second = 2
TXT

expect 'the lost text is named, also with a percent sign' 1 '95%25 is lost' <<'TXT'
# cat=basic; type=string; label=Quality; 95% is lost
quality = 95
TXT

expect 'a second description replaces nothing' 1 'label=second' <<'TXT'
# cat=basic; type=string; label=first; label=second
value = 1
TXT

expect 'each cut description is reported' 1 'line=3::' <<'TXT'
# cat=basic; type=string; label=One; lost
one = 1
# cat=basic; type=string; label=Two; lost
two = 2
TXT

expect 'the other comment sign' 1 'line=1::' <<'TXT'
// cat=basic; type=string; label=One; lost
one = 1
TXT

expect 'a setting in a block' 1 'line=2::' <<'TXT'
group {
  # cat=basic; type=string; label=One; lost
  one = 1
}
TXT

expect 'a comment without a setting below it' 0 'OK' <<'TXT'
# A note about the file; it is not shown.

# cat=basic; type=string; label=One
one = 1

# label=Old setting; removed in version 2
TXT

CASES=$((CASES + 1))
rm -f "$TMP/case/ext_conf_template.txt"
if out="$(cd "$TMP/case" && bash -euo pipefail "$TMP/step.sh" 2>&1)" && [[ "$out" == *'skipping check'* ]]; then
    printf '  ok: no template\n'
else
    printf '  FAIL: no template: %s\n' "$out" >&2
    FAILED=1
fi

# The compact job gets the command through a variable. Its value has to be the
# step's, and the script of the job has to run it.
CASES=$((CASES + 1))
if yq -o json 'explode(.) | .jobs."compact-tests".steps[] | select(.id == "metadata")' "$WORKFLOW" \
    | jq -e --rawfile step "$TMP/step.sh" '(.env.SETTING_DESCRIPTIONS_COMMAND + "\n" == $step or .env.SETTING_DESCRIPTIONS_COMMAND == $step)
        and (.run | contains("bash -euo pipefail -c \"$SETTING_DESCRIPTIONS_COMMAND\""))' > /dev/null; then
    printf '  ok: the compact job runs the same command\n'
else
    printf '  FAIL: the compact job does not run the command\n' >&2
    FAILED=1
fi

printf '%s cases, %s\n' "$CASES" "$([[ "$FAILED" == 0 ]] && echo 'all passed' || echo 'with failures')"
exit "$FAILED"

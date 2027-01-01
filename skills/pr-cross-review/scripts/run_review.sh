#!/usr/bin/env bash
# Launch another coding agent non-interactively to review a pull request of the
# current checkout's repository, and confirm that it posted the review comment.
#
# Usage:
#   run_review.sh <pr-number> --author <agent> [--reviewer <agent>]
#                 [--extra-review] [options] [-- <extra instructions>]
#
#   <agent>: claude | codex | copilot
#
#   --author <agent>     The agent asking for the review (required)
#   --extra-review       Run one user-approved review beyond MAX_REVIEWS
#
# Every other option (--reviewer, --model, --effort, ...) goes to the
# run-reviewer skill, which launches the reviewer and holds the defaults.
# --model / --effort, when omitted, come from this skill's settings for the
# reviewer, or from run-reviewer's when those are `inherit`.
# Anything after a literal `--` is appended to the review prompt.
#
# In a Claude Code cloud session (CLAUDE_CODE_REMOTE=true), no reviewer runs
# here: cloud_review.sh has Codex review the PR elsewhere and reports the result
# the same way. Only --author claude and --extra-review are available there.
#
# A failure ends with two lines on stdout, `review-failure: <kind>` and
# `review-next: <instruction>`, except the reviewer's usage limit (exit 75) and
# a stop by INT or TERM.

set -euo pipefail

# report_failure <kind> -- the kind depends only on how far the run got:
# not-started (before the reviewer was launched), not-posted (the reviewer ended
# normally and posted nothing), or other (any other failure after the launch).
report_failure() {
    local next
    case "$1" in
        not-started) next="No review was posted, and none is counted. If the error shows your own slip (a wrong option or PR number, commits you did not push, or --extra-review left out for an extra review the user already approved), correct it and run the script again without asking. Otherwise, or when the same failure comes back, report it and do not run the script again. Raising the limit in the settings, or adding --extra-review without an approval, is never a correction." ;;
        not-posted) next="No review was posted, and none is counted. Run the script again on the same head with the same arguments, including --extra-review, at most once per head. If the review is not posted again, report it and do not run the script again. Never take an unposted body as the result of the review, and never post it by hand." ;;
        *) next="Report the failure, and do not run the script again." ;;
    esac
    printf 'review-failure: %s\nreview-next: %s\n' "$1" "$next"
}

# stop <status> -- end the run below after INT or TERM, without a failure kind.
stop() {
    trap '' INT TERM
    if [ -n "${!:-}" ]; then
        kill -TERM "$!" 2>/dev/null || true
        wait "$!" 2>/dev/null || true
        # What it was waiting for, which would keep the caller's pipes open.
        # Repeated until the group is empty: on Windows, a child that is just
        # being started can miss the signal.
        for _ in {1..50}; do
            kill -TERM -- "-$!" 2>/dev/null || break
            sleep 0.1
        done
    fi
    exit "$1"
}

# The script itself only runs the rest of this file and reports a failure. The
# rest runs in the background with `wait`, so that a signal stops it at once at
# any point: bash delays a trap until a foreground command ends. Job control
# gives it its own process group, for stop.
if [ "${#BASH_SOURCE[@]}" -eq 1 ]; then
    failure_kind_file=""
    trap 'rm -f -- ${failure_kind_file:+"$failure_kind_file"} || true' EXIT
    trap 'stop 130' INT
    trap 'stop 143' TERM
    failure_kind_file=$(mktemp) || { report_failure not-started; exit 1; }
    echo not-started >"$failure_kind_file"
    status=0
    set -m
    # shellcheck source=/dev/null
    (set +m; source "${BASH_SOURCE[0]}" "$@") </dev/null &
    set +m
    wait "$!" || status=$?
    case "$status" in
        0 | 75) ;;
        *) report_failure "$(cat -- "$failure_kind_file")" ;;
    esac
    exit "$status"
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

if [ "$#" -lt 1 ]; then
    die "usage: $0 <pr-number> --author <claude|codex|copilot> [options] [-- <extra instructions>]"
fi

pr_number=$1
shift
require_positive_int "<pr-number>" "$pr_number"

load_config REVIEW_LANGUAGE MAX_REVIEWS REVIEW_BODY_DIR REVIEW_BODY_NOT_IGNORED \
    CODEX_MODEL CODEX_EFFORT CLAUDE_MODEL CLAUDE_EFFORT COPILOT_MODEL COPILOT_EFFORT

if [ "${CLAUDE_CODE_REMOTE:-}" = "true" ]; then
    source "${script_dir}/cloud_review.sh"
    run_cloud_review "$pr_number" "$@"
fi

extra_review="false"
extra_instructions=""
reviewer_args=()

while [ "$#" -gt 0 ]; do
    case "$1" in
        --extra-review)
            extra_review="true"
            shift
            ;;
        # run-reviewer options this script sets itself.
        --check | --prompt-file | --output-file | --log-file)
            die "unknown option: $1"
            ;;
        --)
            shift
            extra_instructions="$*"
            break
            ;;
        *)
            reviewer_args+=("$1")
            shift
            ;;
    esac
done

run_reviewer_dir="${HOME}/.agents/skills/run-reviewer/scripts"
run_reviewer_script="${run_reviewer_dir}/run_reviewer.sh"
[ -f "$run_reviewer_script" ] || die "run-reviewer skill not found: ${run_reviewer_script}"

# Validate the launch before any GitHub lookup, and learn what will run.
launch_info=$(bash "$run_reviewer_script" --check ${reviewer_args[@]+"${reviewer_args[@]}"}) || exit $?
read_launch_info "$launch_info"
# This skill's model and effort for that reviewer, then validate them too.
if add_configured_launch_options "$reviewer"; then
    launch_info=$(bash "$run_reviewer_script" --check "${reviewer_args[@]}") || exit $?
    read_launch_info "$launch_info"
fi

prepare_body_file "$pr_number" "$reviewer"
repo=$(gh api --method GET "repos/{owner}/{repo}" --jq .full_name)
prepare_review_context "$repo" "$pr_number" "$reviewer" "$extra_review"
fetch_review_context "$repo" "$pr_number"
build_review_prompt "$repo" "$pr_number" "$reviewer" "$extra_instructions" "$sandbox"
export_review_environment "$model" "$effort"

log_file=""
prompt_file=""
runner_pid=""
cleanup() {
    # TERM makes run_reviewer.sh stop the reviewer and its child processes.
    if [ -n "$runner_pid" ] && kill -0 "$runner_pid" 2>/dev/null; then
        kill -TERM "$runner_pid" 2>/dev/null || true
        wait "$runner_pid" 2>/dev/null || true
    fi
    rm -f -- ${log_file:+"$log_file"} ${prompt_file:+"$prompt_file"}
}
# A failing cleanup must not change the exit status.
trap 'cleanup || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

log_file=$(mktemp)
prompt_file=$(mktemp)
# The prompt goes through a file, not the command line, because the review
# context can exceed the Windows command-line limit (32,767 characters).
printf '%s\n' "$REVIEW_PROMPT" >"$prompt_file"

# In the background with `wait`, so that the traps above run at once: bash
# delays a trap until a foreground command ends.
echo other >"$failure_kind_file"
bash "$run_reviewer_script" ${reviewer_args[@]+"${reviewer_args[@]}"} \
    --prompt-file "$prompt_file" --log-file "$log_file" </dev/null &
runner_pid=$!
status=0
wait "$runner_pid" || status=$?
runner_pid=""
# run_reviewer.sh has already explained its failure.
[ "$status" -eq 0 ] || exit "$status"

report_posted_review "$repo" "$pr_number" "$reviewer" || status=$?
case "$status" in
    0)
        remove_body_file || true
        exit 0
        ;;
    1) echo not-posted >"$failure_kind_file" ;;
    # Posted, but without a valid count line.
    3) status=1 ;;
esac

# The reviewer ended normally, but no valid review was found: its log may say why.
diagnosis=0
quota_report=$(bash "${run_reviewer_dir}/diagnose_log.sh" "$reviewer" "$log_file") || diagnosis=$?
if [ "$status" -eq 1 ] && [ "$diagnosis" -eq 75 ]; then
    printf '%s\n' "$quota_report"
    exit 75
fi
exit "$status"

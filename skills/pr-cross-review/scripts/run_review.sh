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
# Anything after a literal `--` is appended to the review prompt.

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

if [ "$#" -lt 1 ]; then
    die "usage: $0 <pr-number> --author <claude|codex|copilot> [options] [-- <extra instructions>]"
fi

pr_number=$1
shift
require_positive_int "<pr-number>" "$pr_number"

load_config REVIEW_LANGUAGE MAX_REVIEWS REVIEW_BODY_DIR REVIEW_BODY_NOT_IGNORED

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
reviewer=""
model=""
effort=""
sandbox=""
launch_info=$(bash "$run_reviewer_script" --check ${reviewer_args[@]+"${reviewer_args[@]}"}) || exit $?
while IFS= read -r line; do
    case "$line" in
        "reviewer: "*) reviewer=${line#*: } ;;
        "model: "*) model=${line#*: } ;;
        "effort: "*) effort=${line#*: } ;;
        "sandbox: "*) sandbox=${line#*: } ;;
    esac
done <<<"$launch_info"

prepare_body_file "$pr_number" "$reviewer"
repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner)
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
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

log_file=$(mktemp)
prompt_file=$(mktemp)
# The prompt goes through a file, not the command line, because the review
# context can exceed the Windows command-line limit (32,767 characters).
printf '%s\n' "$REVIEW_PROMPT" >"$prompt_file"

# In the background with `wait`, so that the traps above run at once: bash
# delays a trap until a foreground command ends.
bash "$run_reviewer_script" ${reviewer_args[@]+"${reviewer_args[@]}"} \
    --prompt-file "$prompt_file" --log-file "$log_file" </dev/null &
runner_pid=$!
status=0
wait "$runner_pid" || status=$?
runner_pid=""
# run_reviewer.sh has already explained its failure.
[ "$status" -eq 0 ] || exit "$status"

report_posted_review "$repo" "$pr_number" "$reviewer" || status=$?
if [ "$status" -eq 0 ]; then
    remove_body_file
    exit 0
fi

# The reviewer ended normally, but no valid review was found: its log may say why.
diagnosis=0
quota_report=$(bash "${run_reviewer_dir}/diagnose_log.sh" "$reviewer" "$log_file") || diagnosis=$?
if [ "$status" -eq 1 ] && [ "$diagnosis" -eq 75 ]; then
    printf '%s\n' "$quota_report"
    exit 75
fi
exit "$status"

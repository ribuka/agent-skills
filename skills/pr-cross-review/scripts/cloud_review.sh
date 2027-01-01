#!/usr/bin/env bash
# The review in a Claude Code cloud session, which has no reviewer CLI: start
# the relay workflow, which has Codex review the pull request elsewhere, and
# wait for the comment that brings the result.
#
# Sourced by run_review.sh after common.sh. Call run_cloud_review; it never
# returns. The relay cannot tell what happens after it: a review brings the
# usual comment, a failure a comment with the request ID, and a request the
# other side refuses (or cannot run) brings nothing, so the wait has a deadline.

cloud_workflow="review.yml"
cloud_poll_seconds=15
# How long a run of the relay may take to show up in its list of runs.
cloud_start_seconds=120
cloud_max_gh_failures=10

# A hanging call must not outlast the deadline. --foreground keeps gh in the
# process group that run_review.sh stops.
gh() {
    timeout --foreground -k 5 60 gh "$@"
}

# parse_cloud_options <option>... -- sets cloud_extra_review, and rejects every
# option the relay cannot pass on.
parse_cloud_options() {
    local author=""
    cloud_extra_review="false"
    while [ "$#" -gt 0 ]; do
        case "$1" in
            --author)
                [ "$#" -ge 2 ] || die "--author requires a value"
                author=$2
                shift 2
                ;;
            --extra-review)
                cloud_extra_review="true"
                shift
                ;;
            --) die "-- <extra instructions> is not available in a cloud session; only --author claude and --extra-review are" ;;
            *) die "$1 is not available in a cloud session; only --author claude and --extra-review are" ;;
        esac
    done
    [ -n "$author" ] || die "--author is required"
    [ "$author" = "claude" ] || die "--author must be claude in a cloud session, got: ${author}"
}

# The request is saved before it is sent, so that a run that was stopped can be
# continued instead of starting a second review.
save_cloud_request() {
    mkdir -p -- "$(dirname -- "$cloud_request_file")" || return 1
    printf '%s=%s\n' request_id "$cloud_request_id" run_id "$cloud_run_id" started_at "$cloud_started_at" \
        head "$cloud_head" extra_review "$cloud_extra_review" known_ids "$cloud_known_ids" \
        >"${cloud_request_file}.new" || return 1
    mv -f -- "${cloud_request_file}.new" "$cloud_request_file"
}

# load_cloud_request <head> -- set the cloud_* variables from the saved request.
# Returns 1 when there is none that this run can continue.
load_cloud_request() {
    local key value
    local -A saved=()
    [ -f "$cloud_request_file" ] || return 1
    while IFS='=' read -r key value; do
        [ -z "$key" ] || saved[$key]=$value
    done <"$cloud_request_file"
    [[ "${saved[request_id]:-}" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] || return 1
    [[ "${saved[run_id]-none}" =~ ^[0-9]*$ ]] || return 1
    [[ "${saved[started_at]:-}" =~ ^[1-9][0-9]{0,11}$ ]] || return 1
    [[ "${saved[known_ids]-none}" =~ ^[0-9\ ]*$ ]] || return 1
    [ "${saved[head]:-}" = "$1" ] && [ "${saved[extra_review]:-}" = "$cloud_extra_review" ] || return 1
    [ "$(date +%s)" -lt $((saved[started_at] + CLOUD_REVIEW_TIMEOUT_SECONDS)) ] || return 1
    cloud_request_id=${saved[request_id]}
    cloud_run_id=${saved[run_id]}
    cloud_started_at=${saved[started_at]}
    cloud_head=$1
    cloud_known_ids=${saved[known_ids]}
}

# finish_cloud_review <status> [failure-kind] -- the request has its result.
# shellcheck disable=SC2154 # failure_kind_file is set by run_review.sh
finish_cloud_review() {
    rm -f -- "$cloud_request_file" || true
    [ -z "${2:-}" ] || echo "$2" >"$failure_kind_file"
    exit "$1"
}

# start_cloud_review <repo> <pr-number> -- send the saved request, once. When it
# stays unknown whether the relay started, cloud_run_id stays empty.
start_cloud_review() {
    local response refusal
    local status=0
    response=$(
        gh api --method POST "repos/${CLOUD_REVIEW_RELAY_REPO}/actions/workflows/${cloud_workflow}/dispatches" \
            -f ref=main -F return_run_details=true \
            -f "inputs[request_id]=${cloud_request_id}" -f "inputs[repo]=$1" \
            -f "inputs[pr]=$2" -f "inputs[extra_review]=${cloud_extra_review}" --jq .workflow_run_id 2>&1
    ) || status=$?
    if [ "$status" -eq 0 ]; then
        cloud_run_id=$(grep -Ex '[0-9]+' <<<"$response" | tail -n 1) || cloud_run_id=""
        [ -z "$cloud_run_id" ] || save_cloud_request || true
    # gh prints this right after the JSON body, without a line break.
    elif refusal=$(grep -Eo 'gh: [^{}]*HTTP 4[0-9][0-9]\)?$' <<<"$response"); then
        printf '%s\n' "$refusal" >&2
        echo "error: the relay ${CLOUD_REVIEW_RELAY_REPO} refused the review request" >&2
        finish_cloud_review 1 not-started
    fi
    if [ -z "$cloud_run_id" ]; then
        echo "warning: cannot tell whether the relay started; looking for its run" >&2
    fi
}

# new_cloud_review <history> <sha> -- print `<url> TAB <findings>` of the latest
# Codex review of that commit that was not there before the request.
new_cloud_review() {
    awk -F '\t' -v known=" ${cloud_known_ids} " -v sha="${2,,}" '
        $4 == "Codex" && tolower($3) == sha && !index(known, " " $1 " ") { found = $2 "\t" $5 }
        END { if (found) print found }' <<<"$1"
}

# has_new_cloud_review <history> -- whether there is one of any commit.
has_new_cloud_review() {
    awk -F '\t' -v known=" ${cloud_known_ids} " '
        $4 == "Codex" && !index(known, " " $1 " ") { found = 1 } END { exit !found }' <<<"$1"
}

# report_cloud_failure <comment-body> -- end the run as the run of this script
# that the comment reports ended.
report_cloud_failure() {
    local line
    local kind="other"
    local status=1
    local has_error="false"
    local exhausted="" detected="" reset=""
    if [[ "$1" =~ request-id=${cloud_request_id}\ exit=([1-9][0-9]{0,2})\  ]] && [ "${BASH_REMATCH[1]}" -le 255 ]; then
        status=${BASH_REMATCH[1]}
    fi
    while IFS= read -r line; do
        line=${line%$'\r'}
        case "$line" in
            "error:"*)
                printf '%s\n' "$line" >&2
                has_error="true"
                ;;
            "review-failure: not-started" | "review-failure: not-posted") kind=${line#*: } ;;
            "reviewer-quota-exhausted: "*) exhausted=$line ;;
            "reviewer-quota-detected-at: "*) detected=$line ;;
            "reviewer-quota-reset: "*) reset=$line ;;
        esac
    done <<<"$1"
    if [ "$status" -eq 75 ]; then
        if [ -n "$exhausted" ] && [ -n "$detected" ] && [ -n "$reset" ]; then
            printf '%s\n' "$exhausted" "$detected" "$reset"
            finish_cloud_review 75
        fi
        status=1
    fi
    [ "$has_error" = "true" ] || echo "error: the review failed without giving a reason" >&2
    finish_cloud_review "$status" "$kind"
}

# check_cloud_review <repo> <pr-number> -- look once, and end the run when there
# is a result. Returns 0 while there is none, 1 when a lookup failed.
check_cloud_review() {
    local repo=$1
    local pr_number=$2
    local history review head notice run
    local comments_endpoint="repos/${repo}/issues/${pr_number}/comments"

    history=$(list_review_history "$repo" "$pr_number") || return 1
    review=$(new_cloud_review "$history" "$cloud_head")
    if [ -z "$review" ] && has_new_cloud_review "$history"; then
        # The reviewer takes the head at its own start, which can be a later one.
        head=$(gh api --method GET "repos/${repo}/pulls/${pr_number}" --jq .head.sha) || return 1
        review=$(new_cloud_review "$history" "$head")
    fi
    if [ -n "$review" ]; then
        if ! [[ "${review#*$'\t'}" =~ ^must=[0-9]+\ optional=[0-9]+$ ]]; then
            echo "error: posted review comment has no valid review-findings footer" >&2
            finish_cloud_review 1 other
        fi
        echo "review-posted: ${review%%$'\t'*}"
        echo "review-count: $(awk 'NF { count++ } END { print count + 0 }' <<<"$history")/${MAX_REVIEWS}"
        echo "review-findings: ${review#*$'\t'}"
        finish_cloud_review 0
    fi

    notice=$(
        gh api --method GET --paginate "$comments_endpoint" \
            --jq ".[] | .body // \"\" | select(contains(\"<!-- codex-review-cloud: request-id=${cloud_request_id} exit=\"))"
    ) || return 1
    [ -z "$notice" ] || report_cloud_failure "$notice"

    [ "$cloud_relay_succeeded" = "false" ] || return 0
    if [ -z "$cloud_run_id" ]; then
        cloud_run_id=$(
            gh api --method GET "repos/${CLOUD_REVIEW_RELAY_REPO}/actions/workflows/${cloud_workflow}/runs" \
                -f event=workflow_dispatch -f per_page=100 \
                --jq "[.workflow_runs[] | select(.display_title | endswith(\"${cloud_request_id}\")) | .id][0] // empty"
        ) || { cloud_run_id=""; return 1; }
        if [ -z "$cloud_run_id" ]; then
            [ "$(date +%s)" -ge "$cloud_start_deadline" ] || return 0
            echo "error: the relay ${CLOUD_REVIEW_RELAY_REPO} did not start the review" >&2
            finish_cloud_review 1 not-started
        fi
        save_cloud_request || true
    fi
    run=$(
        gh api --method GET "repos/${CLOUD_REVIEW_RELAY_REPO}/actions/runs/${cloud_run_id}" \
            --jq '.status + " " + (.conclusion // "")'
    ) || return 1
    case "$run" in
        "completed success") cloud_relay_succeeded="true" ;;
        "completed "*)
            echo "error: the relay failed (${run#* }): $(cloud_run_url)" >&2
            finish_cloud_review 1 other
            ;;
    esac
}

cloud_run_url() {
    echo "https://github.com/${CLOUD_REVIEW_RELAY_REPO}/actions/runs/${cloud_run_id}"
}

# run_cloud_review <pr-number> <option>...
run_cloud_review() {
    local pr_number=$1
    local repo pull state same_repo head git_dir hex remaining
    local failures=0
    shift
    parse_cloud_options "$@"
    load_config CLOUD_REVIEW_RELAY_REPO CLOUD_REVIEW_TIMEOUT_SECONDS
    [[ "$CLOUD_REVIEW_RELAY_REPO" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9._-]+$ ]] \
        || die "CLOUD_REVIEW_RELAY_REPO must be <owner>/<repo>, got: ${CLOUD_REVIEW_RELAY_REPO}"
    [[ "$CLOUD_REVIEW_TIMEOUT_SECONDS" =~ ^[1-9][0-9]{0,8}$ ]] \
        || die "CLOUD_REVIEW_TIMEOUT_SECONDS must be a positive integer, got: ${CLOUD_REVIEW_TIMEOUT_SECONDS}"

    if ! repo=$(gh api --method GET "repos/{owner}/{repo}" --jq .full_name); then
        echo "error: failed to resolve the repository of the current checkout" >&2
        exit 2
    fi
    if ! pull=$(
        gh api --method GET "repos/${repo}/pulls/${pr_number}" \
            --jq '"\(.state) \(.head.repo != null and .head.repo.id == .base.repo.id) \(.head.sha)"'
    ); then
        echo "error: failed to query PR #${pr_number}" >&2
        exit 2
    fi
    read -r state same_repo head <<<"$pull"
    # Nobody would report that the review was refused.
    [ "$state" = "open" ] || die "PR #${pr_number} is not open; a cloud session cannot have it reviewed"
    [ "$same_repo" = "true" ] || die "PR #${pr_number} comes from a fork; a cloud session cannot have it reviewed"

    git_dir=$(git rev-parse --absolute-git-dir) || die "not inside a git repository"
    cloud_request_file="${git_dir}/pr-cross-review/pr-${pr_number}.request"
    cloud_relay_succeeded="false"
    if load_cloud_request "$head"; then
        echo other >"$failure_kind_file"
        echo "info: an earlier run already requested this review; waiting for its result" >&2
    else
        # Before the checks below can end the run: the head may come back later.
        rm -f -- "$cloud_request_file"
        prepare_review_context "$repo" "$pr_number" codex "$cloud_extra_review"
        hex=$(od -An -v -N16 -tx1 /dev/urandom | tr -d ' \n')
        cloud_request_id="${hex:0:8}-${hex:8:4}-${hex:12:4}-${hex:16:4}-${hex:20:12}"
        cloud_run_id=""
        cloud_started_at=$(date +%s)
        cloud_head=$REVIEW_HEAD_COMMIT
        cloud_known_ids=${REVIEW_COMMENT_IDS_BEFORE//$'\n'/ }
        save_cloud_request || die "cannot write ${cloud_request_file}"
        echo other >"$failure_kind_file"
        start_cloud_review "$repo" "$pr_number"
    fi

    cloud_start_deadline=$(($(date +%s) + cloud_start_seconds))
    while remaining=$((cloud_started_at + CLOUD_REVIEW_TIMEOUT_SECONDS - $(date +%s))) && [ "$remaining" -gt 0 ]; do
        if check_cloud_review "$repo" "$pr_number"; then
            failures=0
        else
            failures=$((failures + 1))
            if [ "$failures" -ge "$cloud_max_gh_failures" ]; then
                # The request stays saved: the review may still be running.
                echo "error: GitHub lookups failed ${failures} times in a row while waiting for the review of PR #${pr_number}" >&2
                exit 2
            fi
        fi
        sleep "$((remaining < cloud_poll_seconds ? remaining : cloud_poll_seconds))"
    done
    echo "error: no result of the review within ${CLOUD_REVIEW_TIMEOUT_SECONDS} seconds${cloud_run_id:+ (relay: $(cloud_run_url))}. The other side may not accept this repository or the author of the PR, may be down, or may still have other reviews to do first. A review can still be posted later; review_status.sh shows it." >&2
    finish_cloud_review 124 other
}

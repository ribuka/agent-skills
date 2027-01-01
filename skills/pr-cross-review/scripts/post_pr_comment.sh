#!/usr/bin/env bash
# Post one issue-level comment to a pull request of the current checkout's
# repository, at most once per review run.
#
# This is a deliberately narrow wrapper around one `gh api` call, handed to the
# reviewer agent that run_review.sh launches,
# instead of raw `gh`/network access. Compared to calling `gh` directly, it:
#   - always targets the current checkout's own repository (derived from
#     its git remote by `gh`), so it cannot be pointed at an unrelated repository;
#   - only ever runs one write action, creating a comment -- it has no
#     code path for editing/deleting comments, merging, closing, or
#     changing labels/reviewers;
#   - refuses to run unless the target PR actually exists in this repo;
#   - appends a fixed provenance footer itself, so the footer cannot be
#     omitted or altered by whatever produced the comment body;
#   - when REVIEW_BODY_PATH_ENFORCED=true (the effective setting), only accepts the body
#     file the parent review wrapper assigned (PR_CROSS_REVIEW_BODY_FILE), so
#     the body cannot end up somewhere git would pick it up;
#   - records the PR head commit captured by the parent review wrapper
#     (PR_CROSS_REVIEW_REVIEWED_COMMIT), which the wrapper later reads back to
#     count reviews and narrow re-reviews;
#   - records the reviewer model and reasoning effort the parent review
#     wrapper launched the reviewer with (PR_CROSS_REVIEW_REVIEWER_MODEL,
#     PR_CROSS_REVIEW_REVIEWER_EFFORT);
#   - posts at most one review per run: when the PR already has a review
#     comment of this agent that was not there before the run
#     (PR_CROSS_REVIEW_COMMENT_IDS_BEFORE), it prints that comment's URL and
#     posts nothing, so running it again cannot create a duplicate. When it
#     cannot check this, it does not post.
#
# Usage:
#   post_pr_comment.sh <pr-number> <body-file> <claude|codex|copilot>
#
# <body-file> is the path to a text file containing the Markdown comment
# body. Use "-" to read the body from stdin instead (rejected while
# REVIEW_BODY_PATH_ENFORCED=true).

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"
load_config REVIEW_BODY_PATH_ENFORCED
require_choice REVIEW_BODY_PATH_ENFORCED "$REVIEW_BODY_PATH_ENFORCED" true false

if [ "$#" -ne 3 ]; then
    echo "usage: $0 <pr-number> <body-file> <claude|codex|copilot>" >&2
    exit 1
fi

pr_number=$1
body_file=$2
agent=$3

if ! [[ "$pr_number" =~ ^[0-9]+$ ]]; then
    echo "error: <pr-number> must be a positive integer, got: $pr_number" >&2
    exit 1
fi

if [ "$body_file" != "-" ] && [ ! -f "$body_file" ]; then
    echo "error: body file not found: $body_file" >&2
    exit 1
fi

if [ "$REVIEW_BODY_PATH_ENFORCED" = "true" ]; then
    expected_body_file=${PR_CROSS_REVIEW_BODY_FILE:-}
    if [ -z "$expected_body_file" ]; then
        echo "error: PR_CROSS_REVIEW_BODY_FILE must be set while REVIEW_BODY_PATH_ENFORCED=true" >&2
        exit 1
    fi
    # -ef compares the files themselves, so C:/..., /c/... and relative
    # spellings of the same path all match.
    if [ "$body_file" = "-" ] || ! [ "$body_file" -ef "$expected_body_file" ]; then
        echo "error: the body file must be ${expected_body_file}, got: ${body_file}" >&2
        exit 1
    fi
fi

case "$agent" in
    codex) agent_label="Codex" ;;
    claude) agent_label="Claude" ;;
    copilot) agent_label="Copilot" ;;
    *)
        echo "error: <agent> must be 'claude', 'codex', or 'copilot', got: $agent" >&2
        exit 1
        ;;
esac

reviewed_commit=${PR_CROSS_REVIEW_REVIEWED_COMMIT:-}
if ! [[ "$reviewed_commit" =~ ^[0-9a-fA-F]{40}$ ]]; then
    echo "error: PR_CROSS_REVIEW_REVIEWED_COMMIT must be set to the 40-character PR head commit" >&2
    exit 1
fi

reviewer_model=${PR_CROSS_REVIEW_REVIEWER_MODEL:-}
reviewer_effort=${PR_CROSS_REVIEW_REVIEWER_EFFORT:-}
if ! [[ "$reviewer_model" =~ ^[^[:space:]]+$ && "$reviewer_effort" =~ ^[^[:space:]]+$ ]]; then
    echo "error: PR_CROSS_REVIEW_REVIEWER_MODEL and PR_CROSS_REVIEW_REVIEWER_EFFORT must be set without whitespace" >&2
    exit 1
fi

comment_ids_before=${PR_CROSS_REVIEW_COMMENT_IDS_BEFORE:-}
if ! [[ "$comment_ids_before" =~ ^(none|[0-9]+(\ [0-9]+)*)$ ]]; then
    echo 'error: PR_CROSS_REVIEW_COMMENT_IDS_BEFORE must be "none" or space-separated comment IDs' >&2
    exit 1
fi

comment_file=$(mktemp)
trap 'rm -f "$comment_file"' EXIT

if [ "$body_file" = "-" ]; then
    cat >"$comment_file"
else
    cat "$body_file" >"$comment_file"
fi

findings_line=$(awk '{ sub(/\r$/, "") } /[^[:space:]]/ { last=$0 } END { print last }' "$comment_file")
if ! [[ "$findings_line" =~ ^review-findings:\ must=[0-9]+\ optional=[0-9]+$ ]]; then
    echo 'error: review body must end with "review-findings: must=<n> optional=<n>"' >&2
    exit 1
fi

repo=$(gh api --method GET "repos/{owner}/{repo}" --jq .full_name)
# Verify that the PR exists in this repository before posting.
gh api --method GET "repos/${repo}/pulls/${pr_number}" --jq .html_url >/dev/null

# The footer format is parsed by list_review_history in common.sh; keep both in sync.
printf '\n\n_Reviewed by %s. Posted via pr-cross-review skill._\n' "$agent_label" >>"$comment_file"
printf 'Reviewer model: %s\n' "$reviewer_model" >>"$comment_file"
printf 'Reasoning effort: %s\n' "$reviewer_effort" >>"$comment_file"
printf 'Reviewed commit: %s\n' "$reviewed_commit" >>"$comment_file"
printf '%s\n' "$findings_line" >>"$comment_file"

# Checked right before posting, so that a retry after a post that did go
# through ends here.
lookup_status=0
posted=$(find_new_review_comments "$repo" "$pr_number" "$agent" "${comment_ids_before// /$'\n'}") || lookup_status=$?
case "$lookup_status" in
    0)
        latest=${posted##*$'\n'}
        echo "info: this run's review is already posted; not posting again" >&2
        printf '%s\n' "${latest%%$'\t'*}"
        exit 0
        ;;
    1) ;;
    *) exit "$lookup_status" ;;
esac

GH_APP_PROFILE="$agent" gh api --method POST "repos/${repo}/issues/${pr_number}/comments" \
    -F body=@"$comment_file" --jq .html_url

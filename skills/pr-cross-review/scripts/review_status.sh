#!/usr/bin/env bash
# Print the cross-review status of a pull request of the current checkout's
# repository without reading the comment bodies into the caller's context.
#
# Usage:
#   review_status.sh <pr-number> [--from <sha>] [--mechanical <before>..<after>]...
#
#   --from <sha>                   judge the head from this commit instead of the
#                                  one the latest cross-review saw
#   --mechanical <before>..<after> the heads before and after a rebase whose
#                                  conflicts were resolved mechanically; <after>
#                                  counts as reviewed when <before> does. Repeat
#                                  it for several rebases, oldest first
#   Every SHA is a full 40-character one.
#
# Output (stdout):
#   review-count: <count>/<max>    cross-reviews on the PR and MAX_REVIEWS
#   review-extra: <count>          reviews beyond MAX_REVIEWS (each one ran with
#                                  --extra-review after user approval)
#   review-latest: <comment-url>   the latest cross-review comment, or `none`
#   review-latest-commit: <sha>    the commit the latest cross-review saw (its
#                                  `Reviewed commit:` footer), or `none`
#   review-latest-findings: must=<n> optional=<n>, `none` without a review,
#                           or `unknown` for historical reviews without counts
#   review-head: <sha>             the current head of the PR, judged below
#   review-head-content: <value>   whether the head has reviewed content:
#     same                the reviewed commit itself
#     clean-sync          the reviewed content with only the base branch taken in
#     changed             anything else
#     unknown (<reason>)  cannot be judged
#     none                no cross-review, and no --from

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

usage="usage: $0 <pr-number> [--from <sha>] [--mechanical <before>..<after>]..."
sha_pattern='[0-9a-fA-F]{40}'

[ "$#" -ge 1 ] || die "$usage"
pr_number=$1
shift
require_positive_int "<pr-number>" "$pr_number"

from_commit=""
mechanical=()
while [ "$#" -gt 0 ]; do
    [ "$#" -ge 2 ] || die "$usage"
    case "$1" in
        --from)
            [ -z "$from_commit" ] || die "--from can be given only once"
            [[ "$2" =~ ^${sha_pattern}$ ]] || die "--from needs a full 40-character SHA, got: $2"
            from_commit=${2,,}
            ;;
        --mechanical)
            [[ "$2" =~ ^${sha_pattern}\.\.${sha_pattern}$ ]] \
                || die "--mechanical needs <before>..<after> with full 40-character SHAs, got: $2"
            mechanical+=("${2,,}")
            ;;
        *) die "$usage" ;;
    esac
    shift 2
done

load_config MAX_REVIEWS

if ! repo=$(gh repo view --json nameWithOwner --jq .nameWithOwner); then
    echo "error: failed to resolve the repository of the current checkout" >&2
    exit 2
fi
if ! review_history=$(list_review_history "$repo" "$pr_number"); then
    echo "error: failed to query review history for PR #${pr_number}" >&2
    exit 2
fi

if ! pr_head=$(
    gh pr view "$pr_number" --repo "$repo" --json headRefOid,baseRefName \
        --jq '.headRefOid + " " + .baseRefName'
) || ! [[ "$pr_head" =~ ^${sha_pattern}\ .+$ ]]; then
    echo "error: failed to query the head of PR #${pr_number}" >&2
    exit 2
fi
read -r head_commit base_name <<<"$pr_head"

review_count=$(
    printf '%s\n' "$review_history" | awk 'NF { count++ } END { print count + 0 }'
)
latest_url=$(
    printf '%s\n' "$review_history" | awk -F '\t' 'NF { url=$2 } END { print url }'
)
latest_commit=$(
    printf '%s\n' "$review_history" | awk -F '\t' 'NF { commit=$3 } END { print commit }'
)
latest_findings=$(
    printf '%s\n' "$review_history" | awk -F '\t' 'NF { findings=$5 } END { print findings }'
)

start_commit=${from_commit:-${latest_commit,,}}
head_content="none"
if [ -n "$start_commit" ]; then
    head_content=$(
        judge_head_content "$base_name" "$head_commit" "$start_commit" ${mechanical[@]+"${mechanical[@]}"}
    )
fi

echo "review-count: ${review_count}/${MAX_REVIEWS}"
echo "review-extra: $((review_count > MAX_REVIEWS ? review_count - MAX_REVIEWS : 0))"
echo "review-latest: ${latest_url:-none}"
echo "review-latest-commit: ${latest_commit:-none}"
echo "review-latest-findings: ${latest_findings:-none}"
echo "review-head: ${head_commit}"
echo "review-head-content: ${head_content}"

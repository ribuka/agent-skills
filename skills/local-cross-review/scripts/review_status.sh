#!/usr/bin/env bash
# Print the review state of the current branch without running a review.
#
# Usage:
#   review_status.sh [--base <branch>]
#
# Output (the latest-* lines are `none` without a review in this cycle):
#   review-count: <count>/<MAX_REVIEWS>
#   review-latest: <path from the repository root>
#   review-latest-commit: <sha>
#   review-latest-findings: must=<n> optional=<n>
#   review-unreviewed-changes: <yes|no>

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

load_config MAX_REVIEWS REVIEW_DIR BASE_BRANCH

base=$BASE_BRANCH
while [ "$#" -gt 0 ]; do
    case "$1" in
        --base)
            require_value "$@"
            base=$2
            shift 2
            ;;
        *) die "usage: $0 [--base <branch>]" ;;
    esac
done

resolve_branch "$base"
load_review_history

unreviewed=yes
if [ -n "$LATEST_REVIEW" ] && ! has_changes "$LATEST_COMMIT" "$HEAD_COMMIT"; then
    unreviewed=no
fi

echo "review-count: ${REVIEW_COUNT}/${MAX_REVIEWS}"
echo "review-latest: ${LATEST_REVIEW:-none}"
echo "review-latest-commit: ${LATEST_COMMIT:-none}"
echo "review-latest-findings: ${LATEST_FINDINGS:-none}"
echo "review-unreviewed-changes: ${unreviewed}"

#!/usr/bin/env bash
# Explain a reviewer that exited successfully without the result its caller
# expected: dump the tail of its log, and tell whether it hit its usage limit.
#
# Usage:
#   diagnose_log.sh <claude|codex|copilot> <log-file>
#
# <log-file> is the file given to run_reviewer.sh as --log-file. Prints the tail
# to stderr. When the reviewer stopped on its usage limit, prints the
# `reviewer-quota-*` lines to stdout and exits 75; otherwise, and always for
# copilot, exits 0.

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

if [ "$#" -ne 2 ]; then
    die "usage: $0 <claude|codex|copilot> <log-file>"
fi
require_choice "<reviewer>" "$1" "${review_agents[@]}"
[ -f "$2" ] && [ -r "$2" ] || die "cannot read the log file: $2"

diagnose_reviewer_log "$1" "$2"

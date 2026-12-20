#!/usr/bin/env bash
# Shared helpers for run_review.sh and review_status.sh.
#
# Sourced, not executed. Provides config loading, the branch and its merge
# base, and the history of review files.

skill_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
config_file="${skill_dir}/config.conf"
local_config_file="${skill_dir}/config.local.conf"

# Every key config.conf and config.local.conf may set.
config_keys=(REVIEW_LANGUAGE MAX_REVIEWS REVIEW_DIR BASE_BRANCH)
max_int32=2147483647

die() {
    echo "error: $*" >&2
    exit 1
}

# read_config_file <file> -- validate the whole file and store its values in
# config_values. Lines are KEY=value (LF or CRLF); blank lines and lines whose
# first non-blank character is `#` are skipped. Key and value are trimmed, and
# everything after the first `=` is taken literally: no shell evaluation, quote
# removal, or inline comments.
read_config_file() {
    local file=$1
    local name
    local line
    local line_number=0
    local key
    local value
    local -A seen=()

    name=$(basename -- "$file")
    [ -f "$file" ] && [ -r "$file" ] || die "${name}: cannot read ${file}"
    { : <"$file"; } 2>/dev/null || die "${name}: cannot read ${file}"
    while IFS= read -r line || [ -n "$line" ]; do
        line_number=$((line_number + 1))
        line=${line%$'\r'}
        [[ "$line" =~ ^[[:space:]]*(#.*)?$ ]] && continue
        [[ "$line" == *=* ]] || die "${name}: line ${line_number}: expected KEY=value"
        key=${line%%=*}
        value=${line#*=}
        [[ "$key" =~ ^[[:space:]]*([^[:space:]].*[^[:space:]]|[^[:space:]])[[:space:]]*$ ]] \
            || die "${name}: line ${line_number}: missing key"
        key=${BASH_REMATCH[1]}
        if [[ "$value" =~ ^[[:space:]]*([^[:space:]].*[^[:space:]]|[^[:space:]])[[:space:]]*$ ]]; then
            value=${BASH_REMATCH[1]}
        else
            die "${name}: line ${line_number}: empty value for ${key}"
        fi
        is_config_key "$key" || die "${name}: line ${line_number}: unknown key: ${key}"
        [ -z "${seen[$key]:-}" ] || die "${name}: line ${line_number}: duplicate key: ${key}"
        seen[$key]=1
        config_values[$key]=$value
    done <"$file"
}

is_config_key() {
    local known
    for known in "${config_keys[@]}"; do
        [ "$1" = "$known" ] && return 0
    done
    return 1
}

# load_config KEY... -- read config.conf, then config.local.conf when present
# (its keys override config.conf), validate both files whole, and set every
# listed key as a shell variable. No value comes from the environment.
load_config() {
    local key
    declare -gA config_values=()
    read_config_file "$config_file"
    if [ -e "$local_config_file" ] || [ -L "$local_config_file" ]; then
        read_config_file "$local_config_file"
    fi
    for key in "$@"; do
        [ -n "${config_values[$key]:-}" ] || die "${key} is not set in ${config_file}"
        printf -v "$key" '%s' "${config_values[$key]}"
    done
    if [ -n "${config_values[MAX_REVIEWS]:-}" ]; then
        require_max_reviews "${config_values[MAX_REVIEWS]}"
    fi
    if [ -n "${config_values[REVIEW_DIR]:-}" ]; then
        require_review_dir "${config_values[REVIEW_DIR]}"
    fi
}

# MAX_REVIEWS: a decimal integer without leading zeros, 1..2147483647.
require_max_reviews() {
    if ! [[ "$1" =~ ^[1-9][0-9]{0,9}$ ]] || [ "$1" -gt "$max_int32" ]; then
        die "MAX_REVIEWS must be an integer from 1 to ${max_int32} without leading zeros, got: $1"
    fi
}

# REVIEW_DIR: a plain path below the repository root. It is used in a git
# pathspec and in a quoted command, so glob characters and quotes are rejected.
require_review_dir() {
    case "/$1/" in
        //* | */../* | */./* | *//*) ;;
        *[\\:\'\"*?\[\]]*) ;;
        *) return 0 ;;
    esac
    die "REVIEW_DIR must be a relative path inside the repository without empty, '.' or '..' parts, backslashes, colons, quotes, or glob characters, got: $1"
}

require_value() {
    if [ "$#" -lt 2 ] || [ -z "$2" ]; then
        die "$1 requires a value"
    fi
}

# resolve_branch <base> -- move to the repository root and set BRANCH, HEAD_COMMIT,
# BASE_REF, MERGE_BASE, and REVIEW_SUBDIR (the branch's review directory).
resolve_branch() {
    local base=$1
    local repo_root

    repo_root=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git repository"
    cd -- "$repo_root" || die "cannot enter the repository root: ${repo_root}"
    BRANCH=$(git symbolic-ref --quiet --short HEAD) || die "HEAD is detached; check out the branch to review"
    # shellcheck disable=SC2034 # read by the sourcing scripts
    HEAD_COMMIT=$(git rev-parse --verify --quiet "HEAD^{commit}") || die "branch ${BRANCH} has no commits"
    [ "$BRANCH" != "$base" ] || die "the current branch is the base branch: ${base}"
    BASE_REF="refs/heads/${base}"
    # A branch name only: rev-parse would also take an expression such as main~0.
    git show-ref --verify --quiet "$BASE_REF" || die "no local base branch: ${base}"
    MERGE_BASE=$(git merge-base "$BASE_REF" HEAD) || die "${BRANCH} and ${base} have no common history"
    REVIEW_SUBDIR="${REVIEW_DIR}/${BRANCH}"
}

# has_changes <from> <to> -- whether anything outside REVIEW_DIR differs.
has_changes() {
    local status=0
    git diff --quiet --no-ext-diff "$1" "$2" -- . ":(exclude)${REVIEW_DIR}" || status=$?
    case "$status" in
        0) return 1 ;;
        1) return 0 ;;
        *) die "git diff failed for $1..$2" ;;
    esac
}

# list_review_numbers -- print the numbers of the branch's review files, ascending.
list_review_numbers() {
    local file
    for file in "${REVIEW_SUBDIR}"/review-*.md; do
        if [ -f "$file" ] && [[ "${file##*/}" =~ ^review-([1-9][0-9]{0,8})\.md$ ]]; then
            printf '%s\n' "${BASH_REMATCH[1]}"
        fi
    done | sort -n
}

# next_review_file -- print the path of the next review file.
next_review_file() {
    local last
    last=$(list_review_numbers | tail -n 1)
    printf '%s/review-%s.md\n' "$REVIEW_SUBDIR" "$((${last:-0} + 1))"
}

# load_review_history -- set REVIEW_COUNT and, for the latest review (empty
# without one), LATEST_REVIEW, LATEST_COMMIT, and LATEST_FINDINGS. Only reviews
# of this cycle count: a file that the merge base already has belongs to an
# earlier use of the branch name.
load_review_history() {
    local number
    local file

    REVIEW_COUNT=0
    LATEST_REVIEW=""
    LATEST_COMMIT=""
    LATEST_FINDINGS=""
    while IFS= read -r number; do
        [ -n "$number" ] || continue
        file="${REVIEW_SUBDIR}/review-${number}.md"
        if git cat-file -e "${MERGE_BASE}:${file}" 2>/dev/null || ! is_review_file "$file"; then
            continue
        fi
        read_review_frontmatter "$file"
        REVIEW_COUNT=$((REVIEW_COUNT + 1))
        LATEST_REVIEW=$file
    done <<<"$(list_review_numbers)"
    if [ -n "$LATEST_REVIEW" ]; then
        git cat-file -e "${LATEST_COMMIT}^{commit}" 2>/dev/null \
            || die "the reviewed commit of ${LATEST_REVIEW} no longer exists: ${LATEST_COMMIT}"
    fi
}

# is_review_file <file> -- whether the file is a review, even one with a damaged
# frontmatter: at least three of the review's fields come before its text. With
# an opening separator, everything up to the closing one is looked at; without
# it, only the fields and blank lines the file starts with. Anything else is not
# a review (e.g. a file the reviewer created itself), whatever its text says.
is_review_file() {
    awk '
        NR == 1 { sub(/^\357\273\277/, "") }
        { sub(/[[:space:]]+$/, "") }
        $0 == "" { next }
        /^-+$/ { if (opened || fields) exit; opened = 1; next }
        /^(reviewer|model|effort|base|reviewed_commit|must|optional):/ { fields++; next }
        !opened || /^(#|```|~~~)/ { exit }
        END { exit !(fields >= 3) }
    ' "$1"
}

# read_review_frontmatter <file> -- set LATEST_COMMIT and LATEST_FINDINGS. Only
# the block between the first line and the next `---` is read (LF or CRLF).
read_review_frontmatter() {
    local -A fields=()
    local line
    local line_number=0
    local closed=false

    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%$'\r'}
        line_number=$((line_number + 1))
        if [ "$line_number" -eq 1 ]; then
            [ "$line" = "---" ] || break
        elif [ "$line" = "---" ]; then
            closed=true
            break
        elif [[ "$line" =~ ^([a-z_]+):\ (.*)$ ]]; then
            fields[${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
        fi
    done <"$1"
    LATEST_COMMIT=${fields[reviewed_commit]:-}
    LATEST_FINDINGS="must=${fields[must]:-} optional=${fields[optional]:-}"
    if [ "$closed" != "true" ] || ! [[ "$LATEST_COMMIT" =~ ^[0-9a-f]{40}$ ]] \
        || ! [[ "$LATEST_FINDINGS" =~ ^must=[0-9]+\ optional=[0-9]+$ ]]; then
        die "invalid frontmatter in the review file: $1"
    fi
}

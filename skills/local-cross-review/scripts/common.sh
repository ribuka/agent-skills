#!/usr/bin/env bash
# Shared helpers for run_review.sh and review_status.sh.
#
# Sourced, not executed. Provides config loading, the branch and its merge
# base, and the history of review files.

skill_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
config_file="${skill_dir}/config.conf"
local_config_file="${skill_dir}/config.local.conf"

# Every key config.conf and config.local.conf may set.
config_keys=(
    REVIEW_LANGUAGE MAX_REVIEWS REVIEW_DIR BASE_BRANCH
    CODEX_MODEL CODEX_EFFORT CLAUDE_MODEL CLAUDE_EFFORT COPILOT_MODEL COPILOT_EFFORT
)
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

# read_launch_info <check-output> -- set reviewer, model, and effort from the
# lines `run_reviewer.sh --check` printed.
read_launch_info() {
    local line
    # shellcheck disable=SC2034 # read by run_review.sh
    reviewer="" model="" effort=""
    while IFS= read -r line; do
        case "$line" in
            "reviewer: "*) reviewer=${line#*: } ;;
            "model: "*) model=${line#*: } ;;
            "effort: "*) effort=${line#*: } ;;
        esac
    done <<<"$1"
}

# add_configured_launch_options <reviewer> -- append `--model` / `--effort`
# from this skill's <REVIEWER>_MODEL / <REVIEWER>_EFFORT keys to reviewer_args,
# each unless reviewer_args already has that option or the key is `inherit`.
# Returns 0 when it appended an option, 1 otherwise.
add_configured_launch_options() {
    local prefix=${1^^}
    local appended=1
    local given=" "
    local name
    local key
    local arg
    # Decided before appending, so an appended value is never taken for an option.
    for arg in ${reviewer_args[@]+"${reviewer_args[@]}"}; do
        case "$arg" in
            --model | --effort) given+="${arg} " ;;
        esac
    done
    for name in model effort; do
        [[ "$given" == *" --${name} "* ]] && continue
        key="${prefix}_${name^^}"
        [ "${!key}" = "inherit" ] && continue
        reviewer_args+=("--${name}" "${!key}")
        appended=0
    done
    return "$appended"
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
# GIT_DIR_PATH, GIT_COMMON_PATH, BASE_REF, MERGE_BASE, and REVIEW_SUBDIR (the
# branch's review directory).
resolve_branch() {
    local base=$1
    local repo_root
    local head_ref

    repo_root=$(git rev-parse --show-toplevel 2>/dev/null) || die "not inside a git repository"
    cd -- "$repo_root" || die "cannot enter the repository root: ${repo_root}"
    GIT_DIR_PATH=$(git rev-parse --git-dir) || die "git rev-parse failed"
    GIT_COMMON_PATH=$(git rev-parse --git-common-dir) || die "git rev-parse failed"
    head_ref=$(git symbolic-ref --quiet HEAD) || die "HEAD is detached; check out the branch to review"
    # Not `--short`: it prints heads/<branch> when a tag has the same name.
    BRANCH=${head_ref#refs/heads/}
    # shellcheck disable=SC2034 # read by the sourcing scripts
    HEAD_COMMIT=$(git rev-parse --verify --quiet "HEAD^{commit}") || die "branch ${BRANCH} has no commits"
    [ "$BRANCH" != "$base" ] || die "the current branch is the base branch: ${base}"
    BASE_REF="refs/heads/${base}"
    # A branch name only: rev-parse would also take an expression such as main~0.
    git show-ref --verify --quiet "$BASE_REF" || die "no local base branch: ${base}"
    MERGE_BASE=$(git merge-base "$BASE_REF" HEAD) || die "${BRANCH} and ${base} have no common history"
    REVIEW_SUBDIR="${REVIEW_DIR}/${BRANCH}"
    is_trackable "${REVIEW_SUBDIR}/review-1.md" || die "git cannot track files in the review directory: ${REVIEW_SUBDIR}"
}

# is_trackable <path> -- whether git accepts the path in an index. A throwaway
# index asks git itself, which refuses the usual names of its own directory on
# any system (.git, .GIT, git~1) and other invalid names. The protections are on
# whatever the defaults and the settings are. The entry's hash is not looked up.
is_trackable() {
    local index_dir
    local status=0
    index_dir=$(mktemp -d) || die "cannot create a temporary directory"
    GIT_INDEX_FILE="${index_dir}/index" git -c core.splitIndex=false -c core.protectNTFS=true -c core.protectHFS=true \
        update-index --add --cacheinfo "100644,${HEAD_COMMIT},$1" 2>/dev/null || status=$?
    rm -rf -- "$index_dir"
    return "$status"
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

# leaves_work_tree <path> -- whether the path, relative to the repository root,
# is or goes through a symbolic link or git's own directory. Git tracks nothing
# there, and a link may lead out of the repository. Git's directory is compared
# as a file system object, because it can have more names than .git (on Windows
# any short name, e.g. git~2). Runs no git command: it must also work when the
# reviewer damaged the repository.
leaves_work_tree() {
    local path=$1
    while true; do
        if [ -L "$path" ] || [ "$path" -ef .git ] \
            || [ "$path" -ef "$GIT_DIR_PATH" ] || [ "$path" -ef "$GIT_COMMON_PATH" ]; then
            return 0
        fi
        [[ "$path" == */* ]] || return 1
        path=${path%/*}
    done
}

# list_committed_reviews <commit> -- print the files of the branch's review
# directory in the commit, one per line.
list_committed_reviews() {
    # -z: without it, git quotes some of the names. A line feed inside a name
    # becomes another character, so that the name stays one line.
    git ls-tree -z --name-only "$1" -- "${REVIEW_SUBDIR}/" | tr '\n\0' '\1\n'
}

# load_review_history -- read the branch's review files. Sets NEXT_REVIEW (the
# path of the next one), REVIEW_COUNT and, for the latest review (empty without
# one), LATEST_REVIEW, LATEST_COMMIT, and LATEST_FINDINGS. Only reviews of this
# cycle count: a file that the merge base already has belongs to an earlier use
# of the branch name. The name alone makes a file a review: one of this cycle
# that cannot be read stops the script, whatever the file really is.
load_review_history() {
    local base_files
    local head_files
    local files
    local file
    local number
    local last=0
    local latest=0
    local -A seen=()

    REVIEW_COUNT=0
    LATEST_REVIEW=""
    LATEST_COMMIT=""
    LATEST_FINDINGS=""
    ! leaves_work_tree "$REVIEW_SUBDIR" \
        || die "the review directory goes through a symbolic link or git's own directory: ${REVIEW_SUBDIR}"
    base_files=$(list_committed_reviews "$MERGE_BASE") || die "git ls-tree failed for ${MERGE_BASE}"
    head_files=$(list_committed_reviews "$HEAD_COMMIT") || die "git ls-tree failed for ${HEAD_COMMIT}"
    while IFS= read -r file; do
        # A number the base uses stays taken even if the branch deleted the file:
        # a new review with it would count as one of the earlier cycle.
        if set_review_number "$file"; then
            seen[$number]=1
            [ "$number" -le "$last" ] || last=$number
        fi
    done <<<"$base_files"
    # Committed files too: a sparse checkout leaves them out of the working tree.
    mapfile -t files <<<"$head_files"
    for file in "${REVIEW_SUBDIR}"/review-*.md "${files[@]}"; do
        set_review_number "$file" || continue
        [ "$number" -le "$last" ] || last=$number
        [ -z "${seen[$number]:-}" ] || continue
        seen[$number]=1
        read_review_frontmatter "$file"
        REVIEW_COUNT=$((REVIEW_COUNT + 1))
        if [ "$number" -gt "$latest" ]; then
            latest=$number
            LATEST_REVIEW=$file
            LATEST_COMMIT=$FRONTMATTER_COMMIT
            # shellcheck disable=SC2034 # read by review_status.sh
            LATEST_FINDINGS=$FRONTMATTER_FINDINGS
        fi
    done
    # shellcheck disable=SC2034 # read by run_review.sh
    NEXT_REVIEW="${REVIEW_SUBDIR}/review-$((last + 1)).md"
    if [ -n "$LATEST_REVIEW" ]; then
        git cat-file -e "${LATEST_COMMIT}^{commit}" 2>/dev/null \
            || die "the reviewed commit of ${LATEST_REVIEW} no longer exists: ${LATEST_COMMIT}"
    fi
}

# set_review_number <path> -- set the caller's `number` from review-<number>.md;
# fail for any other name.
set_review_number() {
    [[ "${1##*/}" =~ ^review-([1-9][0-9]*)\.md$ ]] || return 1
    number=${BASH_REMATCH[1]}
    [ "${#number}" -le 9 ] || die "the number of the review file is too large: $1"
}

# read_review_frontmatter <file> -- set FRONTMATTER_COMMIT and
# FRONTMATTER_FINDINGS. Only the block between the first line and the next `---`
# is read (LF or CRLF).
read_review_frontmatter() {
    local -A fields=()
    local line
    local line_number=0
    local closed=false
    local duplicate=false

    [ ! -L "$1" ] && [ -f "$1" ] && [ -r "$1" ] || die "cannot read the review file: $1"
    while IFS= read -r line || [ -n "$line" ]; do
        line=${line%$'\r'}
        line_number=$((line_number + 1))
        if [ "$line_number" -eq 1 ]; then
            [ "$line" = "---" ] || break
        elif [ "$line" = "---" ]; then
            closed=true
            break
        # Whatever the value is: a field without a valid one counts as given too.
        elif [[ "$line" =~ ^(reviewed_commit|must|optional)[[:space:]]*:(.*)$ ]]; then
            [ -z "${fields[${BASH_REMATCH[1]}]+set}" ] || duplicate=true
            fields[${BASH_REMATCH[1]}]=${BASH_REMATCH[2]}
        fi
    done <"$1"
    if [ "$closed" != "true" ] || [ "$duplicate" = "true" ] \
        || ! [[ "${fields[reviewed_commit]:-}" =~ ^\ [0-9a-f]{40}$ ]] \
        || ! [[ "${fields[must]:-}" =~ ^\ [0-9]+$ ]] || ! [[ "${fields[optional]:-}" =~ ^\ [0-9]+$ ]]; then
        die "invalid frontmatter in the review file: $1"
    fi
    FRONTMATTER_COMMIT=${fields[reviewed_commit]# }
    FRONTMATTER_FINDINGS="must=${fields[must]# } optional=${fields[optional]# }"
}

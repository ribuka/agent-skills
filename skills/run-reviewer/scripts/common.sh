#!/usr/bin/env bash
# Shared helpers for run_reviewer.sh and diagnose_log.sh.
#
# Sourced, not executed. Provides config loading, option validation,
# process-group management, the bounded reviewer log dump, and the detection of
# a reviewer stopped by its usage limit.

skill_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
config_file="${skill_dir}/config.conf"
local_config_file="${skill_dir}/config.local.conf"
in_progress_variable="RUN_REVIEWER_IN_PROGRESS"

# Every agent that can ask for a review or be the reviewer.
review_agents=(claude codex copilot)

# Every key config.conf and config.local.conf may set.
config_keys=(
    REVIEWER_FOR_CLAUDE REVIEWER_FOR_CODEX REVIEWER_FOR_COPILOT
    CODEX_MODEL CODEX_EFFORT CODEX_SANDBOX CODEX_NETWORK_ACCESS CODEX_TIMEOUT_SECONDS
    CODEX_HEARTBEAT_TIMEOUT_SECONDS
    CLAUDE_MODEL CLAUDE_EFFORT CLAUDE_PERMISSION_MODE
    COPILOT_MODEL COPILOT_EFFORT COPILOT_PERMISSION_MODE
)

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
    for key in REVIEWER_FOR_CLAUDE REVIEWER_FOR_CODEX REVIEWER_FOR_COPILOT; do
        if [ -n "${config_values[$key]:-}" ]; then
            require_choice "$key" "${config_values[$key]}" "${review_agents[@]}"
        fi
    done
}

require_choice() {
    local name=$1
    local value=$2
    shift 2
    local choice
    for choice in "$@"; do
        if [ "$value" = "$choice" ]; then
            return 0
        fi
    done
    die "${name} must be one of: $*; got: ${value}"
}

require_value() {
    if [ "$#" -lt 2 ]; then
        die "$1 requires a value"
    fi
}

require_positive_int() {
    if ! [[ "$2" =~ ^[0-9]+$ ]] || [ "$2" -le 0 ]; then
        die "$1 must be a positive integer, got: $2"
    fi
}

reject_nested_review() {
    if [ -n "${!in_progress_variable:-}" ]; then
        die "nested review launch is not allowed while ${in_progress_variable} is set"
    fi
}

# Print a path in a form both bash and PowerShell can run (C:/... on Windows).
native_path() {
    if command -v cygpath >/dev/null 2>&1; then
        cygpath -m "$1"
    else
        printf '%s\n' "$1"
    fi
}

review_agent_label() {
    case "$1" in
        codex) printf '%s\n' 'Codex' ;;
        claude) printf '%s\n' 'Claude' ;;
        copilot) printf '%s\n' 'Copilot' ;;
        *)
            echo "error: unknown review agent: $1" >&2
            return 1
            ;;
    esac
}

# start_reviewer <prompt-file> <command> [args...] -- sets REVIEWER_PID.
# The reviewer runs in its own process group (via job control) so that a kill
# also reaches the tool/shell processes it spawns.
# stdin is the prompt file, redirected explicitly: with job control on, bash
# does not redirect a background job's stdin, and `codex exec` reads stdin
# until EOF -- an open pipe would hang it forever, while a file ends.
start_reviewer() {
    local prompt_file=$1
    shift
    set -m
    "$@" <"$prompt_file" &
    REVIEWER_PID=$!
    set +m
}

# The reviewer's own output is kept out of the caller's output: it goes
# to a log file, and only its tail is dumped on failure. A single line (for example a JSONL event holding a whole command
# output) can be huge, so each dumped line is also cut to a fixed length; the
# dump stays within both bounds.
reviewer_log_tail_lines=40
reviewer_log_tail_line_chars=300

# A log collected from two streams holds stderr, this line, then stdout.
reviewer_stdout_marker='---- reviewer stdout ----'

# append_reviewer_stdout <stdout-file> <log-file> -- add the stdout of a
# reviewer whose stderr is already in the log. The marker separates them only
# when both have content.
append_reviewer_stdout() {
    [ -s "$1" ] || return 0
    if [ -s "$2" ]; then
        if [ -n "$(tail -c 1 -- "$2")" ]; then
            echo >>"$2"
        fi
        printf '%s\n' "$reviewer_stdout_marker" >>"$2"
    fi
    cat -- "$1" >>"$2"
}

# copilot_final_message -- read Copilot's JSONL output from stdin and print the
# content of its last `assistant.message` event, with the JSON escapes decoded.
# Earlier ones are remarks made between tool calls. The events may be
# written in any way JSON allows. In the C locale awk handles bytes, so UTF-8 text
# passes through and `%c` prints single bytes.
copilot_final_message() {
    LC_ALL=C awk '
        function hex4(digits, value, k) {
            value = 0
            for (k = 1; k <= 4; k++) {
                value = value * 16 + index("0123456789abcdef", tolower(substr(digits, k, 1))) - 1
            }
            return value
        }
        function utf8(code) {
            if (code < 128) return sprintf("%c", code)
            if (code < 2048) return sprintf("%c%c", 192 + int(code / 64), 128 + code % 64)
            if (code < 65536) {
                return sprintf("%c%c%c", 224 + int(code / 4096), 128 + int(code / 64) % 64, 128 + code % 64)
            }
            return sprintf("%c%c%c%c", 240 + int(code / 262144), 128 + int(code / 4096) % 64, \
                128 + int(code / 64) % 64, 128 + code % 64)
        }
        # decode <text> -- return the text a JSON string (without its quotes) stands for.
        function decode(text, result, position, escape, code) {
            result = ""
            while ((position = index(text, "\\")) > 0) {
                result = result substr(text, 1, position - 1)
                escape = substr(text, position + 1, 1)
                text = substr(text, position + 2)
                if (escape == "n") result = result "\n"
                else if (escape == "t") result = result "\t"
                else if (escape == "r") result = result "\r"
                else if (escape == "b") result = result "\b"
                else if (escape == "f") result = result "\f"
                else if (escape == "u") {
                    code = hex4(substr(text, 1, 4))
                    text = substr(text, 5)
                    if (code >= 55296 && code < 56320 && substr(text, 1, 2) == "\\u") {
                        code = 65536 + (code - 55296) * 1024 + hex4(substr(text, 3, 4)) - 56320
                        text = substr(text, 7)
                    }
                    result = result utf8(code)
                }
                else result = result escape
            }
            return result text
        }
        # Walk through the strings and brackets of the event, keeping the current
        # key of each level, to find the top-level "type" and "data"."content".
        {
            rest = $0
            depth = 0
            type = ""
            content = ""
            while (match(rest, /"([^"\\]|\\.)*"|[][{}]/)) {
                token = substr(rest, RSTART, RLENGTH)
                rest = substr(rest, RSTART + RLENGTH)
                if (token == "{" || token == "[") key[++depth] = ""
                else if (token == "}" || token == "]") depth--
                else {
                    token = substr(token, 2, length(token) - 2)
                    if (rest ~ /^[ \t\r]*:/) key[depth] = decode(token)
                    else if (depth == 1 && key[1] == "type") type = decode(token)
                    else if (depth == 2 && key[1] == "data" && key[2] == "content") content = token
                }
            }
            if (type == "assistant.message") message = content
        }
        END { printf "%s", decode(message) }
    '
}

# reviewer_log_tail <log-file> <lines> -- print the last lines of the log, or of
# each stream in a log that holds two, so a long stdout cannot hide stderr.
reviewer_log_tail() {
    local marker_line
    marker_line=$(grep -nxF -m 1 -e "$reviewer_stdout_marker" -- "$1" 2>/dev/null | cut -d : -f 1) || true
    if [ -n "$marker_line" ]; then
        head -n "$((marker_line - 1))" -- "$1" | tail -n "$2"
        printf '%s\n' "$reviewer_stdout_marker"
        tail -n "+$((marker_line + 1))" -- "$1" | tail -n "$2"
    else
        tail -n "$2" -- "$1" 2>/dev/null
    fi
}

# dump_reviewer_log <agent> <log-file> -- print the bounded tail to stderr.
dump_reviewer_log() {
    local label
    label=$(review_agent_label "$1") || return 0
    echo "---- last ${reviewer_log_tail_lines} lines of ${label} reviewer log (each cut to ${reviewer_log_tail_line_chars} chars) ----" >&2
    reviewer_log_tail "$2" "$reviewer_log_tail_lines" | awk -v max="$reviewer_log_tail_line_chars" '
        length($0) > max { printf "%s... [truncated %d chars]\n", substr($0, 1, max), length($0) - max; next }
        { print }
    ' >&2 || true
    echo "---- end of ${label} reviewer log ----" >&2
}

# A reviewer that hits its usage limit ends with a short message at the end of
# its log. Only the last few lines of each stream are searched (for Codex,
# only its error events), so review text that merely quotes such a message is not mistaken
# for one. Copilot's message is not known, so its usage limit is not detected.
reviewer_quota_tail_lines=5
reviewer_quota_pattern='usage limit|session limit|weekly limit|hit your limit|limit reached|quota exceeded|exceeded your quota'
reviewer_quota_exit_code=75

# reviewer_quota_message <agent> <log-file> -- print the reviewer's quota
# message and return 0, or return 1 when the log has none.
reviewer_quota_message() {
    local tail_text
    [ "$1" != "copilot" ] || return 1
    tail_text=$(reviewer_log_tail "$2" "$reviewer_quota_tail_lines") || return 1
    if [ "$1" = "codex" ]; then
        tail_text=$(printf '%s\n' "$tail_text" | grep -E '"type": ?"(error|turn\.failed)"') || return 1
    fi
    printf '%s\n' "$tail_text" | grep -iE "$reviewer_quota_pattern" | tail -n 1 | grep .
}

# quota_reset_text <message> -- print the reset time the message states: an
# ISO 8601 local time for a `limit reached|<epoch>` message, otherwise the
# message's own phrase (e.g. `resets 10:10am (Asia/Tokyo)`), or `unknown`
# when it names no time.
quota_reset_text() {
    local message=$1
    local epoch
    local reset
    epoch=$(printf '%s\n' "$message" | grep -oE 'limit reached\|[0-9]{9,}' | grep -oE '[0-9]+$' || true)
    if [ -n "$epoch" ]; then
        date -d "@${epoch}" '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null \
            || date -r "$epoch" '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null \
            || printf '@%s\n' "$epoch"
        return 0
    fi
    reset=$(printf '%s\n' "$message" | grep -oiE '(resets?|try again)[^"\\]*[0-9][^"\\]*' | head -n 1 \
        | sed -E 's/[[:space:].]+$//' | cut -c1-200 || true)
    printf '%s\n' "${reset:-unknown}"
}

# report_reviewer_quota <agent> <log-file> -- when the reviewer stopped on its
# usage limit, print `reviewer-quota-exhausted: <agent>`,
# `reviewer-quota-detected-at: <ISO 8601 local time>` (a reset phrase without a
# date means its occurrence nearest to it), and
# `reviewer-quota-reset: <reset-time|unknown>`,
# and return 0; otherwise return 1.
report_reviewer_quota() {
    local message
    message=$(reviewer_quota_message "$1" "$2") || return 1
    echo "error: the $(review_agent_label "$1") reviewer stopped because its usage limit was reached" >&2
    echo "reviewer-quota-exhausted: $1"
    echo "reviewer-quota-detected-at: $(date '+%Y-%m-%dT%H:%M:%S%z')"
    echo "reviewer-quota-reset: $(quota_reset_text "$message")"
}

# diagnose_reviewer_log <agent> <log-file> -- dump the log tail, then return
# reviewer_quota_exit_code after reporting the usage limit when the reviewer
# stopped on it, otherwise 0.
diagnose_reviewer_log() {
    dump_reviewer_log "$1" "$2"
    if report_reviewer_quota "$1" "$2"; then
        return "$reviewer_quota_exit_code"
    fi
}

stop_reviewer() {
    if [ -z "${REVIEWER_PID:-}" ]; then
        return 0
    fi
    if kill -0 "$REVIEWER_PID" 2>/dev/null; then
        kill -TERM -- "-${REVIEWER_PID}" 2>/dev/null || kill -TERM "$REVIEWER_PID" 2>/dev/null || true
        sleep 2
        kill -KILL -- "-${REVIEWER_PID}" 2>/dev/null || kill -KILL "$REVIEWER_PID" 2>/dev/null || true
    fi
    wait "$REVIEWER_PID" 2>/dev/null || true
}

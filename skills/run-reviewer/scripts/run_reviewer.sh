#!/usr/bin/env bash
# Launch a coding agent (Codex CLI, Claude Code, or GitHub Copilot CLI)
# non-interactively as a reviewer, wait for it, and report how it ended. The
# caller writes the prompt.
#
# Usage:
#   run_reviewer.sh --author <agent> [--reviewer <agent>] --prompt-file <file>
#                   [--output-file <file>] [--log-file <file>] [options]
#   run_reviewer.sh --author <agent> [--reviewer <agent>] --check [options]
#
#   <agent>: claude | codex | copilot
#
#   --author <agent>        The agent asking for the review (required)
#   --reviewer <agent>      The reviewer; default REVIEWER_FOR_<AUTHOR>
#   --prompt-file <file>    The prompt, passed to the reviewer through stdin
#   --output-file <file>    On success, write the reviewer's final message here
#   --log-file <file>       Write the reviewer's log here and keep it
#   --check                 Only validate, and print the effective reviewer, model,
#                           effort, and (codex) sandbox
#
# Options (defaults come from config.local.conf, then config.conf):
#   --model <model>                   CODEX_MODEL / CLAUDE_MODEL / COPILOT_MODEL
#   --effort <effort>                 CODEX_EFFORT / CLAUDE_EFFORT / COPILOT_EFFORT
#   codex only:
#   --sandbox <mode>                  CODEX_SANDBOX (read-only|workspace-write|danger-full-access)
#   --network-access <true|false>     CODEX_NETWORK_ACCESS (workspace-write only)
#   --approve-for-me                  Pass `--approve-for-me` to `codex exec`
#   --timeout-seconds <n>             CODEX_TIMEOUT_SECONDS; exit 124 on expiry
#   --heartbeat-timeout-seconds <n>   CODEX_HEARTBEAT_TIMEOUT_SECONDS; exit 125 when
#                                     the progress log stops growing that long
#   claude and copilot:
#   --permission-mode <mode>          CLAUDE_PERMISSION_MODE / COPILOT_PERMISSION_MODE

set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
source "${script_dir}/common.sh"

reject_nested_review

load_config REVIEWER_FOR_CLAUDE REVIEWER_FOR_CODEX REVIEWER_FOR_COPILOT CODEX_MODEL CODEX_EFFORT CODEX_SANDBOX CODEX_NETWORK_ACCESS \
    CODEX_TIMEOUT_SECONDS CODEX_HEARTBEAT_TIMEOUT_SECONDS CLAUDE_MODEL CLAUDE_EFFORT CLAUDE_PERMISSION_MODE \
    COPILOT_MODEL COPILOT_EFFORT COPILOT_PERMISSION_MODE

author=""
reviewer=""
prompt_file=""
output_file=""
log_file=""
check_only="false"
# Options that depend on the reviewer, which is known only after the whole
# command line is read.
declare -A given=()

while [ "$#" -gt 0 ]; do
    case "$1" in
        --author | --reviewer | --prompt-file | --output-file | --log-file)
            require_value "$@"
            [ -n "$2" ] || die "$1 requires a value"
            case "$1" in
                --author) author=$2 ;;
                --reviewer) reviewer=$2 ;;
                --prompt-file) prompt_file=$2 ;;
                --output-file) output_file=$2 ;;
                --log-file) log_file=$2 ;;
            esac
            shift 2
            ;;
        --check)
            check_only="true"
            shift
            ;;
        --model | --effort | --sandbox | --network-access | --timeout-seconds | --heartbeat-timeout-seconds | \
            --permission-mode)
            require_value "$@"
            given[$1]=$2
            shift 2
            ;;
        --approve-for-me)
            given[$1]="true"
            shift
            ;;
        *)
            die "unknown option: $1"
            ;;
    esac
done

[ -n "$author" ] || die "--author is required"
require_choice "--author" "$author" "${review_agents[@]}"
if [ -z "$reviewer" ]; then
    case "$author" in
        claude) reviewer=$REVIEWER_FOR_CLAUDE ;;
        codex) reviewer=$REVIEWER_FOR_CODEX ;;
        copilot) reviewer=$REVIEWER_FOR_COPILOT ;;
    esac
fi
require_choice "--reviewer" "$reviewer" "${review_agents[@]}"

case "$reviewer" in
    codex) supported=" --model --effort --sandbox --network-access --approve-for-me --timeout-seconds --heartbeat-timeout-seconds " ;;
    claude | copilot) supported=" --model --effort --permission-mode " ;;
esac
for option in "${!given[@]}"; do
    [[ "$supported" == *" ${option} "* ]] || die "${option} is not supported by the ${reviewer} reviewer"
done

if [ "$reviewer" = "codex" ]; then
    model=${given[--model]-$CODEX_MODEL}
    effort=${given[--effort]-$CODEX_EFFORT}
    sandbox=${given[--sandbox]-$CODEX_SANDBOX}
    network_access=${given[--network-access]-$CODEX_NETWORK_ACCESS}
    timeout_seconds=${given[--timeout-seconds]-$CODEX_TIMEOUT_SECONDS}
    heartbeat_timeout_seconds=${given[--heartbeat-timeout-seconds]-$CODEX_HEARTBEAT_TIMEOUT_SECONDS}
    command_label="codex exec"
    require_positive_int "timeout seconds" "$timeout_seconds"
    require_positive_int "heartbeat timeout seconds" "$heartbeat_timeout_seconds"
elif [ "$reviewer" = "copilot" ]; then
    model=${given[--model]-$COPILOT_MODEL}
    effort=${given[--effort]-$COPILOT_EFFORT}
    permission_mode=${given[--permission-mode]-$COPILOT_PERMISSION_MODE}
    command_label="copilot"
    require_choice "copilot permission mode" "$permission_mode" allow-all assisted
else
    model=${given[--model]-$CLAUDE_MODEL}
    effort=${given[--effort]-$CLAUDE_EFFORT}
    permission_mode=${given[--permission-mode]-$CLAUDE_PERMISSION_MODE}
    command_label="claude -p"
fi

command -v "$reviewer" >/dev/null 2>&1 || die "${reviewer} command not found in PATH"

if [ "$check_only" = "true" ]; then
    if [ -n "${prompt_file}${output_file}${log_file}" ]; then
        die "--check cannot be combined with --prompt-file, --output-file, or --log-file"
    fi
    echo "reviewer: ${reviewer}"
    echo "model: ${model}"
    echo "effort: ${effort}"
    if [ "$reviewer" = "codex" ]; then
        echo "sandbox: ${sandbox}"
    fi
    exit 0
fi

[ -n "$prompt_file" ] || die "--prompt-file is required"
[ -f "$prompt_file" ] && [ -r "$prompt_file" ] || die "cannot read the prompt file: ${prompt_file}"
if [ -n "$output_file" ]; then
    [ -d "$(dirname -- "$output_file")" ] || die "the directory of the output file does not exist: ${output_file}"
    [ ! -d "$output_file" ] || die "the output file is a directory: ${output_file}"
fi

temp_log=""
message_file=""
events_file=""
# The stdout of a reviewer that is collected apart from the log.
stdout_file=""

# collect_stdout -- move that stdout into the log, where the failure dump and the
# quota detection look.
collect_stdout() {
    local file=$stdout_file
    # Cleared first, so that nothing is added twice if this is interrupted.
    stdout_file=""
    if [ -n "$file" ]; then
        # A signal to the whole process group must not end the commands that copy.
        (
            trap '' INT TERM
            append_reviewer_stdout "$file" "$log_file"
        )
    fi
}

cleanup() {
    trap '' INT TERM
    stop_reviewer
    # Still there when the script was stopped while the reviewer ran.
    collect_stdout || true
    rm -f -- ${temp_log:+"$temp_log"} ${message_file:+"$message_file"} ${events_file:+"$events_file"}
}
exit_on_stop() {
    trap 'exit 130' INT
    trap 'exit 143' TERM
}
trap cleanup EXIT
exit_on_stop

if [ -n "$log_file" ]; then
    { : >"$log_file"; } 2>/dev/null || die "cannot write the log file: ${log_file}"
else
    temp_log=$(mktemp)
    log_file=$temp_log
fi
if [ -n "$output_file" ]; then
    message_file=$(mktemp)
fi

# The reviewer inherits this, so it cannot launch another review.
export "${in_progress_variable}=1"

# wait_for_codex -- return when codex exits; exit 124 or 125 on a timeout.
# Codex's exit is noticed within a second; the timeouts are checked every
# check_interval_seconds.
wait_for_codex() {
    local check_interval_seconds=10
    local start_time
    local last_log_size=-1
    local last_progress_time
    local reviewer_exited
    local waited
    local now
    local current_log_size
    start_time=$(date +%s)
    last_progress_time=$start_time

    while true; do
        # Check aliveness every second until the next timeout check, and once
        # more right before it: codex may have exited meanwhile, which must not
        # be misreported as a timeout.
        reviewer_exited=false
        for ((waited = 0; waited < check_interval_seconds; waited++)); do
            if ! kill -0 "$REVIEWER_PID" 2>/dev/null; then
                reviewer_exited=true
                break
            fi
            sleep 1
        done
        if [ "$reviewer_exited" = "true" ] || ! kill -0 "$REVIEWER_PID" 2>/dev/null; then
            return 0
        fi

        now=$(date +%s)
        if [ "$((now - start_time))" -ge "$timeout_seconds" ]; then
            echo "error: codex exec exceeded the hard timeout of ${timeout_seconds}s; killing pid ${REVIEWER_PID}" >&2
            dump_reviewer_log codex "$log_file"
            exit 124
        fi

        current_log_size=$(wc -c <"$log_file" 2>/dev/null || echo 0)
        if [ "$current_log_size" != "$last_log_size" ]; then
            last_log_size=$current_log_size
            last_progress_time=$now
        elif [ "$((now - last_progress_time))" -ge "$heartbeat_timeout_seconds" ]; then
            echo "error: no progress in codex log for ${heartbeat_timeout_seconds}s (hang suspected); killing pid ${REVIEWER_PID}" >&2
            dump_reviewer_log codex "$log_file"
            exit 125
        fi
    done
}

if [ "$reviewer" = "codex" ]; then
    # --json makes codex emit one JSONL event per progress step, so the growth
    # of the log is the heartbeat signal.
    echo "info: codex reviewer log${temp_log:+ (removed on exit)}: ${log_file}" >&2
    echo "info: hard timeout: ${timeout_seconds}s, heartbeat (no-progress) timeout: ${heartbeat_timeout_seconds}s" >&2

    codex_args=(exec --json --model "$model" -c "model_reasoning_effort=${effort}" --sandbox "$sandbox")
    if [ "$sandbox" = "workspace-write" ]; then
        codex_args+=(-c "sandbox_workspace_write.network_access=${network_access}")
    fi
    if [ "${given[--approve-for-me]-false}" = "true" ]; then
        codex_args+=(--approve-for-me)
    fi
    # A reviewer needs none of these: memories, plugins, apps (connectors),
    # computer use, the browser, image generation, or any MCP server. Each
    # would add its instructions and tools to every request of the review.
    codex_args+=(--disable memories --disable plugins --disable apps --disable computer_use
        --disable browser_use --disable image_generation -c "mcp_servers={}")
    if [ -n "$message_file" ]; then
        codex_args+=(--output-last-message "$(native_path "$message_file")")
    fi
    # `-` makes codex read the prompt from stdin (the prompt file).
    start_reviewer "$prompt_file" codex "${codex_args[@]}" - >"$log_file" 2>&1
    wait_for_codex
elif [ "$reviewer" = "copilot" ]; then
    # Copilot reads the prompt from stdin (the prompt file). Its text output mixes
    # the final message with remarks made between tool calls; the JSON events keep
    # them apart. The built-in MCP servers would let the reviewer act on GitHub
    # on its own.
    copilot_args=(--output-format json --no-ask-user --disable-builtin-mcps)
    case "$permission_mode" in
        allow-all) copilot_args+=(--allow-all) ;;
        assisted) copilot_args+=(--assisted-approval) ;;
    esac
    if [ "$model" != "default" ]; then
        copilot_args+=(--model "$model")
    fi
    if [ "$effort" != "default" ]; then
        copilot_args+=(--effort "$effort")
    fi
    events_file=$(mktemp)
    stdout_file=$events_file
    start_reviewer "$prompt_file" copilot "${copilot_args[@]}" >"$events_file" 2>"$log_file"
else
    # Without a prompt argument, `claude -p` reads the prompt from stdin (the prompt file).
    claude_args=(-p --model "$model" --effort "$effort" --permission-mode "$permission_mode")
    if [ -n "$message_file" ]; then
        # `claude -p` prints its final message, and also its errors, to stdout.
        stdout_file=$message_file
        start_reviewer "$prompt_file" claude "${claude_args[@]}" >"$message_file" 2>"$log_file"
    else
        start_reviewer "$prompt_file" claude "${claude_args[@]}" >"$log_file" 2>&1
    fi
fi

exit_code=0
wait "$REVIEWER_PID" || exit_code=$?

# Put off a stop until the log is complete.
stopped=""
trap 'stopped=130' INT
trap 'stopped=143' TERM
collect_stdout
exit_on_stop
[ -z "$stopped" ] || exit "$stopped"
if [ "$reviewer" = "copilot" ] && [ -n "$message_file" ]; then
    copilot_final_message <"$events_file" >"$message_file"
fi

if [ "$exit_code" -ne 0 ]; then
    echo "error: ${command_label} exited with status ${exit_code}" >&2
    diagnose_reviewer_log "$reviewer" "$log_file" || exit $?
    exit "$exit_code"
fi

if [ -n "$output_file" ]; then
    if ! grep -q '[^[:space:]]' -- "$message_file"; then
        echo "error: the reviewer returned no final message" >&2
        diagnose_reviewer_log "$reviewer" "$log_file" || exit $?
        exit 1
    fi
    cat -- "$message_file" >"$output_file" || die "cannot write the output file: ${output_file}"
fi

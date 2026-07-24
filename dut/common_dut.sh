#!/bin/sh
# Shared BusyBox/POSIX helpers for DUT-side collectors.

umask 077

TIMEOUT_S="${TIMEOUT_S:-10}"

log()
{
    now="$(date '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null || echo unknown)"
    printf '[%s] %s\n' "$now" "$*"
}

have_cmd()
{
    command -v "$1" >/dev/null 2>&1
}

validate_timeout()
{
    case "$TIMEOUT_S" in
        ''|*[!0-9]*)
            log "ERROR: TIMEOUT_S must be a positive integer"
            return 1
            ;;
        0)
            log "ERROR: TIMEOUT_S must be greater than zero"
            return 1
            ;;
    esac
    return 0
}

run_with_timeout()
{
    if have_cmd timeout; then
        timeout "$TIMEOUT_S" "$@"
        return $?
    fi

    "$@" &
    command_pid=$!

    (
        elapsed=0
        while [ "$elapsed" -lt "$TIMEOUT_S" ]; do
            sleep 1
            elapsed=$((elapsed + 1))
            kill -0 "$command_pid" 2>/dev/null || exit 0
        done
        kill "$command_pid" 2>/dev/null
        sleep 1
        kill -9 "$command_pid" 2>/dev/null
    ) &
    watchdog_pid=$!

    wait "$command_pid"
    command_rc=$?
    kill "$watchdog_pid" 2>/dev/null
    wait "$watchdog_pid" 2>/dev/null
    return "$command_rc"
}

run_logged_cmd()
{
    output_file="$1"
    section_name="$2"
    shift 2

    {
        printf '### BEGIN: %s\n' "$section_name"
        printf '### COMMAND:'
        for argument in "$@"; do
            printf ' %s' "$argument"
        done
        printf '\n'
        run_with_timeout "$@" 2>&1
        command_rc=$?
        printf '### RC: %s\n' "$command_rc"
        printf '### END: %s\n' "$section_name"
    } >> "$output_file"
    return "$command_rc"
}

safe_filename()
{
    printf '%s' "$1" | tr -c 'A-Za-z0-9_.-' '_'
}

write_metadata()
{
    output_file="$1"
    key="$2"
    value="$3"
    printf 'meta.%s=%s\n' "$key" "$value" >> "$output_file"
}


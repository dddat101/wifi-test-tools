#!/bin/sh
# Shared Linux client helpers. Requires NetworkManager and iw.

umask 077

_log_level_num()
{
    case "$1" in
        DEBUG|debug|0) printf '0\n' ;;
        INFO|info|1)   printf '1\n' ;;
        WARN|WARNING|warn|warning|2) printf '2\n' ;;
        ERROR|error|3) printf '3\n' ;;
        *)             printf '1\n' ;;
    esac
}

log_level()
{
    level="${1:-INFO}"
    shift 1 2>/dev/null || :

    target_level="$(_log_level_num "$level")"
    min_level="$(_log_level_num "${LOG_LEVEL:-INFO}")"

    if [ "$target_level" -lt "$min_level" ]; then
        return 0
    fi

    now="$(date '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null || date '+%Y-%m-%dT%H:%M:%SZ' 2>/dev/null || echo unknown)"
    level_tag="$(printf '%s' "$level" | tr 'a-z' 'A-Z')"

    formatted_msg="[$now] [$level_tag] $*"

    printf '%s\n' "$formatted_msg" >&2

    logfile="${CLIENT_LOG_FILE:-${LOG_FILE:-}}"
    if [ -n "$logfile" ]; then
        log_dir="$(dirname -- "$logfile")"
        if [ -n "$log_dir" ] && [ ! -d "$log_dir" ]; then
            mkdir -p "$log_dir" 2>/dev/null || :
        fi
        printf '%s\n' "$formatted_msg" >> "$logfile" 2>/dev/null || :
    fi
}

log()
{
    msg="$*"
    case "$msg" in
        ERROR:*|ERROR\ *)
            clean="${msg#ERROR:}"
            clean="${clean# }"
            log_level ERROR "$clean"
            ;;
        WARN:*|WARN\ *|WARNING:*|WARNING\ *)
            clean="${msg#WARNING:}"
            clean="${clean#WARN:}"
            clean="${clean# }"
            log_level WARN "$clean"
            ;;
        DEBUG:*|DEBUG\ *)
            clean="${msg#DEBUG:}"
            clean="${clean# }"
            log_level DEBUG "$clean"
            ;;
        INFO:*|INFO\ *)
            clean="${msg#INFO:}"
            clean="${clean# }"
            log_level INFO "$clean"
            ;;
        *)
            log_level INFO "$msg"
            ;;
    esac
}

log_debug()
{
    log_level DEBUG "$*"
}

log_info()
{
    log_level INFO "$*"
}

log_warn()
{
    log_level WARN "$*"
}

log_error()
{
    log_level ERROR "$*"
}

have_cmd()
{
    command -v "$1" >/dev/null 2>&1
}

normalize_mac()
{
    printf '%s' "$1" | tr 'A-F' 'a-f'
}

normalize_frequency()
{
    value="$1"
    value="${value%%.*}"
    case "$value" in
        ''|*[!0-9]*)
            return 1
            ;;
    esac
    printf '%s\n' "$value"
}

validate_mac()
{
    printf '%s\n' "$1" |
        awk 'BEGIN { status = 1 }
             /^[[:xdigit:]][[:xdigit:]](:[[:xdigit:]][[:xdigit:]]){5}$/ {
                 status = 0
             }
             END { exit status }'
}

get_link_snapshot()
{
    ifname="$1"
    iw dev "$ifname" link 2>/dev/null
}

link_bssid()
{
    awk '/^Connected to / { print tolower($3); exit }'
}

link_frequency()
{
    awk '/^[[:space:]]*freq:/ {
             value = $2
             sub(/\..*$/, "", value)
             print value
             exit
         }'
}

verify_link_context()
{
    ifname="$1"
    expected_bssid="$(normalize_mac "$2")"
    expected_frequency="$(normalize_frequency "$3")" || return 1

    snapshot="$(get_link_snapshot "$ifname")"
    actual_bssid="$(printf '%s\n' "$snapshot" | link_bssid)"
    actual_frequency="$(printf '%s\n' "$snapshot" | link_frequency)"

    if [ "$actual_bssid" != "$expected_bssid" ]; then
        log "ERROR: BSSID mismatch: expected=$expected_bssid actual=${actual_bssid:-none}"
        return 1
    fi
    if [ "$actual_frequency" != "$expected_frequency" ]; then
        log "ERROR: frequency mismatch: expected=$expected_frequency actual=${actual_frequency:-none}"
        return 1
    fi
    return 0
}

disconnect_wifi()
{
    ifname="$1"
    nmcli --wait 10 device disconnect "$ifname" >/dev/null 2>&1 || :
}

delete_profile()
{
    profile="$1"
    nmcli --wait 10 connection delete "$profile" >/dev/null 2>&1 || :
}

connect_fixed_ap()
{
    ifname="$1"
    ssid="$2"
    bssid="$3"
    frequency="$4"
    channel="$5"
    key_mgmt="$6"
    password="$7"
    profile="$8"

    validate_mac "$bssid" || {
        log "ERROR: invalid BSSID: $bssid"
        return 1
    }
    normalize_frequency "$frequency" >/dev/null || {
        log "ERROR: invalid frequency: $frequency"
        return 1
    }

    disconnect_wifi "$ifname"
    delete_profile "$profile"

    nmcli --wait 10 connection add type wifi ifname "$ifname" \
        con-name "$profile" ssid "$ssid" >/dev/null || return 1

    nmcli --wait 10 connection modify "$profile" \
        802-11-wireless.bssid "$bssid" \
        802-11-wireless.channel "$channel" \
        802-11-wireless.powersave 2 \
        802-11-wireless.cloned-mac-address permanent >/dev/null || {
            delete_profile "$profile"
            return 1
        }

    password_file=""
    if [ -n "$key_mgmt" ] && [ "$key_mgmt" != "none" ]; then
        [ -n "$password" ] || {
            log "ERROR: password is empty for secured AP"
            delete_profile "$profile"
            return 1
        }
        nmcli --wait 10 connection modify "$profile" \
            802-11-wireless-security.key-mgmt "$key_mgmt" \
            802-11-wireless-security.psk-flags 2 >/dev/null || {
                delete_profile "$profile"
                return 1
            }
        password_file="$(mktemp "${TMPDIR:-/tmp}/wtp_nmcli.XXXXXX")" || {
            delete_profile "$profile"
            return 1
        }
        chmod 600 "$password_file"
        printf '802-11-wireless-security.psk:%s\n' "$password" > "$password_file"
    fi

    if [ -n "$password_file" ]; then
        nmcli --wait 30 connection up "$profile" ifname "$ifname" \
            passwd-file "$password_file" >/dev/null
        connection_rc=$?
        rm -f "$password_file"
    else
        nmcli --wait 30 connection up "$profile" ifname "$ifname" >/dev/null
        connection_rc=$?
    fi

    if [ "$connection_rc" -ne 0 ]; then
        log "ERROR: NetworkManager failed to activate profile $profile"
        delete_profile "$profile"
        return 1
    fi

    iw dev "$ifname" set power_save off >/dev/null 2>&1 || :
    verify_link_context "$ifname" "$bssid" "$frequency"
}

sanitize_filename()
{
    printf '%s' "$1" | tr -c 'A-Za-z0-9_.-' '_'
}


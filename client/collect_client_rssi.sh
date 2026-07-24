#!/bin/sh
# Collect bounded RSSI samples from one Linux managed Wi-Fi interface.

set -u

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=common_client.sh
. "${SCRIPT_DIR}/common_client.sh"

usage()
{
    echo "Usage: $0 <ifname> <expected_bssid> <expected_freq_mhz> <out_csv> [samples] [interval_s]" >&2
}

if [ "$#" -lt 4 ] || [ "$#" -gt 6 ]; then
    usage
    exit 1
fi

IFNAME="$1"
EXPECTED_BSSID="$(normalize_mac "$2")"
EXPECTED_FREQ="$(normalize_frequency "$3")" || {
    log "ERROR: invalid expected frequency: $3"
    exit 1
}
OUT_CSV="$4"
SAMPLES="${5:-120}"
INTERVAL_S="${6:-2}"
STRICT_CONTEXT="${STRICT_CONTEXT:-1}"

validate_mac "$EXPECTED_BSSID" || {
    log "ERROR: invalid expected BSSID: $EXPECTED_BSSID"
    exit 1
}

case "$SAMPLES" in
    ''|*[!0-9]*|0)
        log "ERROR: samples must be a positive integer"
        exit 1
        ;;
esac
case "$INTERVAL_S" in
    ''|*[!0-9.]*|*.*.*)
        log "ERROR: interval_s must be a non-negative number"
        exit 1
        ;;
esac
case "$INTERVAL_S" in
    *[0-9]*)
        ;;
    *)
        log "ERROR: interval_s must contain at least one digit"
        exit 1
        ;;
esac
case "$STRICT_CONTEXT" in
    0|1)
        ;;
    *)
        log "ERROR: STRICT_CONTEXT must be 0 or 1"
        exit 1
        ;;
esac

have_cmd iw || {
    log "ERROR: iw command is not available"
    exit 2
}

out_parent="$(dirname -- "$OUT_CSV")"
mkdir -p "$out_parent" || exit 2

printf '%s\n' \
    'timestamp,ifname,valid,validation_error,bssid,ssid,freq_mhz,signal_dbm,rx_bitrate,tx_bitrate,sta_signal_dbm,sta_signal_avg_dbm,station_tx_bitrate,station_rx_bitrate' \
    > "$OUT_CSV" || exit 2

csv_quote()
{
    printf '%s' "$1" |
        tr '\r\n' '  ' |
        sed 's/"/""/g; s/^/"/; s/$/"/'
}

emit_row()
{
    first=1
    for field in "$@"; do
        if [ "$first" -eq 0 ]; then
            printf ',' >> "$OUT_CSV"
        fi
        csv_quote "$field" >> "$OUT_CSV"
        first=0
    done
    printf '\n' >> "$OUT_CSV"
}

log "Starting RSSI collection on interface $IFNAME (expected BSSID: $EXPECTED_BSSID, freq: ${EXPECTED_FREQ} MHz, samples: $SAMPLES, interval: ${INTERVAL_S}s)"
verify_link_context "$IFNAME" "$EXPECTED_BSSID" "$EXPECTED_FREQ" || exit 4

sample_index=1
invalid_seen=0
while [ "$sample_index" -le "$SAMPLES" ]; do
    timestamp="$(date '+%Y-%m-%dT%H:%M:%S%z' 2>/dev/null || echo unknown)"
    link="$(get_link_snapshot "$IFNAME")"
    bssid="$(printf '%s\n' "$link" | link_bssid)"
    ssid="$(printf '%s\n' "$link" |
        sed -n 's/^[[:space:]]*SSID:[[:space:]]*//p' | sed -n '1p')"
    frequency="$(printf '%s\n' "$link" | link_frequency)"
    signal="$(printf '%s\n' "$link" |
        awk '/^[[:space:]]*signal:/ { print $2; exit }')"
    rx_bitrate="$(printf '%s\n' "$link" |
        sed -n 's/^[[:space:]]*rx bitrate:[[:space:]]*//p' | sed -n '1p')"
    tx_bitrate="$(printf '%s\n' "$link" |
        sed -n 's/^[[:space:]]*tx bitrate:[[:space:]]*//p' | sed -n '1p')"

    station=""
    if [ -n "$bssid" ]; then
        station="$(iw dev "$IFNAME" station get "$bssid" 2>/dev/null || :)"
    fi
    sta_signal="$(printf '%s\n' "$station" |
        awk '/^[[:space:]]*signal:/ { print $2; exit }')"
    sta_signal_avg="$(printf '%s\n' "$station" |
        awk '/^[[:space:]]*signal avg:/ { print $3; exit }')"
    station_tx_bitrate="$(printf '%s\n' "$station" |
        sed -n 's/^[[:space:]]*tx bitrate:[[:space:]]*//p' | sed -n '1p')"
    station_rx_bitrate="$(printf '%s\n' "$station" |
        sed -n 's/^[[:space:]]*rx bitrate:[[:space:]]*//p' | sed -n '1p')"

    valid=1
    validation_error=""
    if [ "$bssid" != "$EXPECTED_BSSID" ]; then
        valid=0
        validation_error="BSSID_MISMATCH"
    elif [ "$frequency" != "$EXPECTED_FREQ" ]; then
        valid=0
        validation_error="FREQ_MISMATCH"
    elif [ -z "$signal" ]; then
        valid=0
        validation_error="SIGNAL_MISSING"
    fi

    emit_row "$timestamp" "$IFNAME" "$valid" "$validation_error" \
        "$bssid" "$ssid" "$frequency" "$signal" "$rx_bitrate" \
        "$tx_bitrate" "$sta_signal" "$sta_signal_avg" \
        "$station_tx_bitrate" "$station_rx_bitrate"

    log_info "Sample [$sample_index/$SAMPLES] bssid=${bssid:-none} ssid=\"${ssid:-none}\" freq=${frequency:-none}MHz signal=${signal:-N/A}dBm sta_signal=${sta_signal:-N/A}dBm (avg:${sta_signal_avg:-N/A}dBm) rx=\"${rx_bitrate:-N/A}\" tx=\"${tx_bitrate:-N/A}\" valid=$valid"

    if [ "$valid" -eq 0 ]; then
        invalid_seen=1
        log "ERROR: invalid RSSI sample $sample_index: $validation_error"
        [ "$STRICT_CONTEXT" -eq 0 ] || exit 4
    fi

    if [ "$sample_index" -lt "$SAMPLES" ]; then
        sleep "$INTERVAL_S"
    fi
    sample_index=$((sample_index + 1))
done

if [ "$invalid_seen" -ne 0 ]; then
    log "ERROR: RSSI collection completed with invalid samples"
    exit 4
fi

log "Successfully completed RSSI collection ($SAMPLES samples written to $OUT_CSV)"
exit 0

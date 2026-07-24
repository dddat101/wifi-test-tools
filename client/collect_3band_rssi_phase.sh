#!/bin/sh
# Sequentially connect and collect 2.4/5/6 GHz RSSI for one WTP phase.

set -u

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=common_client.sh
. "${SCRIPT_DIR}/common_client.sh"

CONFIG="${CONFIG:-${SCRIPT_DIR}/../configs/client_aps.conf}"
PHASE="${PHASE:-}"
FIRMWARE="${FIRMWARE:-unknown_fw}"
SAMPLE="${SAMPLE:-sample}"
SAMPLES="${SAMPLES:-120}"
INTERVAL_S="${INTERVAL_S:-2}"
OUTPUT_ROOT="${OUTPUT_ROOT:-${SCRIPT_DIR}/../output}"

[ -n "$PHASE" ] || {
    log "ERROR: PHASE is required, for example PHASE=25 $0"
    exit 1
}
[ -r "$CONFIG" ] || {
    log "ERROR: config is not readable: $CONFIG"
    exit 2
}

# The config is trusted local lab input. Keep it mode 0600 and out of git.
# shellcheck source=/dev/null
. "$CONFIG"

required_variables="IF PASSWORD
SSID_2G BSSID_2G CH_2G FREQ_2G KEY_MGMT_2G
SSID_5G BSSID_5G CH_5G FREQ_5G KEY_MGMT_5G
SSID_6G BSSID_6G CH_6G FREQ_6G KEY_MGMT_6G"
for variable_name in $required_variables; do
    eval "variable_value=\${$variable_name-}"
    [ -n "$variable_value" ] || {
        log "ERROR: missing config variable: $variable_name"
        exit 1
    }
done

for command_name in nmcli iw mktemp; do
    have_cmd "$command_name" || {
        log "ERROR: required command is unavailable: $command_name"
        exit 2
    }
done

safe_firmware="$(sanitize_filename "$FIRMWARE")"
safe_sample="$(sanitize_filename "$SAMPLE")"
safe_phase="$(sanitize_filename "$PHASE")"
OUT_DIR="${OUTPUT_ROOT}/rssi_${safe_firmware}_${safe_sample}_${safe_phase}"
mkdir -p "$OUT_DIR" || exit 2
log "Starting 3-band RSSI collection (phase=$PHASE, firmware=$FIRMWARE, sample=$SAMPLE) -> $OUT_DIR"

active_profile=""
cleanup()
{
    [ -z "$active_profile" ] || delete_profile "$active_profile"
}
trap cleanup EXIT HUP INT TERM

collect_band()
{
    band="$1"
    ssid="$2"
    bssid="$3"
    channel="$4"
    frequency="$5"
    key_mgmt="$6"

    profile="wtp-${band}-$$"
    active_profile="$profile"
    log "Connecting band=$band (ssid=\"$ssid\", bssid=$(normalize_mac "$bssid"), ch=$channel, freq=${frequency}MHz, profile=$profile)"
    connect_fixed_ap "$IF" "$ssid" "$bssid" "$frequency" "$channel" \
        "$key_mgmt" "$PASSWORD" "$profile" || {
            log "ERROR: Failed to connect to AP for band=$band"
            return 4
        }

    output_csv="${OUT_DIR}/${safe_firmware}_${safe_sample}_${band}_ch${channel}_rssi_${safe_phase}.csv"
    "${SCRIPT_DIR}/collect_client_rssi.sh" "$IF" "$bssid" "$frequency" \
        "$output_csv" "$SAMPLES" "$INTERVAL_S"
    rssi_rc=$?
    if [ "$rssi_rc" -ne 0 ]; then
        log "ERROR: RSSI data collection failed for band=$band (rc=$rssi_rc)"
        return "$rssi_rc"
    fi

    verify_link_context "$IF" "$bssid" "$frequency" || return 4
    delete_profile "$profile"
    active_profile=""
    log "Completed RSSI collection for band=$band -> $output_csv"
    return 0
}

collect_band "2g" "$SSID_2G" "$BSSID_2G" "$CH_2G" "$FREQ_2G" "$KEY_MGMT_2G" || exit $?
collect_band "5g" "$SSID_5G" "$BSSID_5G" "$CH_5G" "$FREQ_5G" "$KEY_MGMT_5G" || exit $?
collect_band "6g" "$SSID_6G" "$BSSID_6G" "$CH_6G" "$FREQ_6G" "$KEY_MGMT_6G" || exit $?

log "Successfully completed 3-band RSSI phase collection: $OUT_DIR"
exit 0


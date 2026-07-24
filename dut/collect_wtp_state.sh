#!/bin/sh
# Collect one Broadcom WTP phase on an embedded DUT.

set -u

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=common_dut.sh
. "${SCRIPT_DIR}/common_dut.sh"

usage()
{
    echo "Usage: $0 <wl_if> <phase_label> [out_dir]" >&2
}

if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
    usage
    exit 1
fi

WL_IF="$1"
PHASE_LABEL="$2"
OUT_DIR="${3:-/tmp/wtp_logs}"

interface_suffix="${WL_IF#wl}"
case "$WL_IF:$interface_suffix" in
    wl*:''|wl*:.*|wl*:*.|wl*:*\.*.*|wl*:*[!0-9.]*)
        echo "ERROR: invalid Broadcom interface: $WL_IF" >&2
        exit 1
        ;;
    wl*:*)
        ;;
    *)
        echo "ERROR: invalid Broadcom interface: $WL_IF" >&2
        exit 1
        ;;
esac

if [ -z "$PHASE_LABEL" ]; then
    echo "ERROR: phase_label must not be empty" >&2
    exit 1
fi

validate_timeout || exit 1
have_cmd wl || {
    echo "ERROR: wl command is not available" >&2
    exit 2
}

mkdir -p "$OUT_DIR" || {
    echo "ERROR: cannot create output directory: $OUT_DIR" >&2
    exit 2
}

timestamp="$(date '+%Y%m%d_%H%M%S' 2>/dev/null || echo unknown)"
safe_if="$(safe_filename "$WL_IF")"
safe_label="$(safe_filename "$PHASE_LABEL")"
OUTPUT_FILE="${OUT_DIR}/wtp_${safe_if}_${safe_label}_${timestamp}.log"

: > "$OUTPUT_FILE" || {
    echo "ERROR: cannot create output file: $OUTPUT_FILE" >&2
    exit 2
}

write_metadata "$OUTPUT_FILE" "format_version" "1"
write_metadata "$OUTPUT_FILE" "timestamp" "$timestamp"
write_metadata "$OUTPUT_FILE" "ifname" "$WL_IF"
write_metadata "$OUTPUT_FILE" "label" "$PHASE_LABEL"
write_metadata "$OUTPUT_FILE" "timeout_s" "$TIMEOUT_S"

mandatory_failure=0

run_logged_cmd "$OUTPUT_FILE" "ssid" wl -i "$WL_IF" ssid || :
run_logged_cmd "$OUTPUT_FILE" "bssid" wl -i "$WL_IF" bssid || :
run_logged_cmd "$OUTPUT_FILE" "chanspec" wl -i "$WL_IF" chanspec || :
run_logged_cmd "$OUTPUT_FILE" "country" wl -i "$WL_IF" country || :
run_logged_cmd "$OUTPUT_FILE" "status" wl -i "$WL_IF" status || :

run_logged_cmd "$OUTPUT_FILE" "txpwr_percent" \
    wl -i "$WL_IF" txpwr_percent || mandatory_failure=1
run_logged_cmd "$OUTPUT_FILE" "txpwr" wl -i "$WL_IF" txpwr || :
run_logged_cmd "$OUTPUT_FILE" "txpwr1" wl -i "$WL_IF" txpwr1 || :
run_logged_cmd "$OUTPUT_FILE" "txpwr_target_max" \
    wl -i "$WL_IF" txpwr_target_max || mandatory_failure=1
run_logged_cmd "$OUTPUT_FILE" "txpwr_adj_est" \
    wl -i "$WL_IF" txpwr_adj_est || :
run_logged_cmd "$OUTPUT_FILE" "curppr" wl -i "$WL_IF" curppr || :
run_logged_cmd "$OUTPUT_FILE" "assoclist" wl -i "$WL_IF" assoclist || :
run_logged_cmd "$OUTPUT_FILE" "pktcnt" wl -i "$WL_IF" pktcnt || :
run_logged_cmd "$OUTPUT_FILE" "counters_nz" \
    wl -i "$WL_IF" counters --nz || :

write_metadata "$OUTPUT_FILE" "collector_status" \
    "$([ "$mandatory_failure" -eq 0 ] && echo complete || echo incomplete)"

echo "$OUTPUT_FILE"
[ "$mandatory_failure" -eq 0 ] || exit 3
exit 0

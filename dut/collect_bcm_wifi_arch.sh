#!/bin/sh
# Broad Broadcom Wi-Fi architecture collector for root-cause analysis.

set -u

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
# shellcheck source=common_dut.sh
. "${SCRIPT_DIR}/common_dut.sh"

validate_timeout || exit 1
have_cmd wl || {
    echo "ERROR: wl command is not available" >&2
    exit 2
}

timestamp="$(date '+%Y%m%d_%H%M%S' 2>/dev/null || echo unknown)"
OUT_ROOT="${1:-/tmp}"
OUT_DIR="${OUT_ROOT}/wifi_diag_${timestamp}"
mkdir -p "$OUT_DIR" || exit 2
MANIFEST="${OUT_DIR}/manifest.txt"

write_metadata "$MANIFEST" "format_version" "1"
write_metadata "$MANIFEST" "timestamp" "$timestamp"
write_metadata "$MANIFEST" "timeout_s" "$TIMEOUT_S"

run_logged_cmd "${OUT_DIR}/system.log" "uname" uname -a || :
run_logged_cmd "${OUT_DIR}/system.log" "uptime" uptime || :
run_logged_cmd "${OUT_DIR}/system.log" "proc_modules" cat /proc/modules || :
run_logged_cmd "${OUT_DIR}/network.log" "ifconfig" ifconfig -a || :
if have_cmd ip; then
    run_logged_cmd "${OUT_DIR}/network.log" "ip_address" ip address show || :
    run_logged_cmd "${OUT_DIR}/network.log" "ip_link" ip link show || :
fi

run_logged_cmd "${OUT_DIR}/wl_global.log" "wl_ver" wl -e ver || :
run_logged_cmd "${OUT_DIR}/wl_global.log" "wl_cap" wl -e cap || :
run_logged_cmd "${OUT_DIR}/wl_global.log" "wl_cmds" wl cmds || :
run_logged_cmd "${OUT_DIR}/wl_global.log" "mlo_info_all" wl -e mlo info || :

interface_list=""
for interface_path in /sys/class/net/wl*; do
    [ -e "$interface_path" ] || continue
    interface_name="${interface_path##*/}"
    interface_list="${interface_list} ${interface_name}"
done
if [ -z "$interface_list" ] && have_cmd ifconfig; then
    interface_list="$(ifconfig -a 2>/dev/null |
        sed -n 's/^\(wl[0-9][^: ]*\).*/\1/p')"
fi

write_metadata "$MANIFEST" "interfaces" "$interface_list"

for interface_name in $interface_list; do
    safe_if="$(safe_filename "$interface_name")"
    interface_log="${OUT_DIR}/wl_${safe_if}.log"
    : > "$interface_log"

    for command_name in isup ap bands ssid bssid chanspec country status \
        txpwr_percent txpwr_target_max txpwr_adj_est curppr assoclist pktcnt; do
        run_logged_cmd "$interface_log" "$command_name" \
            wl -i "$interface_name" "$command_name" || :
    done
    run_logged_cmd "$interface_log" "counters_nz" \
        wl -i "$interface_name" counters --nz || :
    run_logged_cmd "$interface_log" "dfs_status" \
        wl -i "$interface_name" dfs_status || :
    run_logged_cmd "$interface_log" "mlo_info" \
        wl -i "$interface_name" mlo info || :
    run_logged_cmd "$interface_log" "sta_info_all" \
        wl -i "$interface_name" sta_info all || :
done

if have_cmd tar; then
    archive="${OUT_DIR}.tgz"
    tar -czf "$archive" -C "$OUT_ROOT" "$(basename "$OUT_DIR")" || {
        echo "ERROR: tar failed; uncompressed data remains at $OUT_DIR" >&2
        exit 3
    }
    if have_cmd sha256sum; then
        sha256sum "$archive" > "${archive}.sha256"
    fi
    echo "$archive"
else
    echo "$OUT_DIR"
fi

exit 0


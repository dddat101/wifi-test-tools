# Wi-Fi Test Tools

Hybrid shell/Python tooling for repeatable Broadcom Wi-Fi Wireless Transmit
Power (`txpwr_percent`) validation.

## Result model

The test has two evidence layers:

1. **Driver evidence (primary):** `txpwr_percent` readback and per-core
   `txpwr_target_max` delta.
2. **OTA trend (supplementary):** fixed-BSSID/frequency client RSSI median.

A missing RSSI drop does not by itself fail WTP when the driver target follows
the documented impl107 AC PHY backoff.

## Requirements

### DUT

- Embedded Linux with `/bin/sh` and BusyBox-compatible tools
- Broadcom `wl`
- `/tmp` or another writable output directory

### Linux client/analysis host

- Python 3.8 or newer; no third-party Python package is required
- `iw`
- NetworkManager / `nmcli` for the three-band connection orchestrator

## Layout

```text
dut/       BusyBox/POSIX collectors
client/    Linux RSSI collectors and fixed-AP orchestration
tools/     Python parsers, validators, and reports
configs/   Redacted example configuration
tests/     Unit/integration and POSIX syntax tests
output/    Default generated-data location
```

See `DESIGN_REVIEW.md` for the LLD assessment and resolved design gaps.

## 1. Collect driver state on the DUT

Copy `dut/` to the DUT, then collect every phase on the same radio, BSSID,
country, and chanspec:

```sh
chmod 700 dut/*.sh

wl -i wl1 txpwr_percent 100
./dut/collect_wtp_state.sh wl1 100 /tmp/wtp

wl -i wl1 txpwr_percent 25
./dut/collect_wtp_state.sh wl1 25 /tmp/wtp

wl -i wl1 txpwr_percent 100
./dut/collect_wtp_state.sh wl1 100_restore /tmp/wtp
```

The collector continues when optional `wl` commands are unsupported, but
returns exit code 3 if either `txpwr_percent` or `txpwr_target_max` fails.
Some Broadcom `wl` builds accept only multiples of 10 for the CLI setter even
though the driver iovar accepts 25. If `wl ... txpwr_percent 25` is rejected,
apply 25% through the product's validated WTP configuration path and use this
collector only for readback/evidence.

For root-cause diagnostics:

```sh
TIMEOUT_S=10 ./dut/collect_bcm_wifi_arch.sh /tmp
```

## 2. Collect client RSSI

Direct single-band collection after the client is already associated:

```sh
./client/collect_client_rssi.sh \
  wlp3s0 ca:fe:ba:be:aa:b0 5745 \
  output/5g_rssi_25.csv 120 2
```

Every sample is valid only while BSSID and frequency match. The default
`STRICT_CONTEXT=1` stops immediately with exit code 4 on a mismatch.

For sequential 2.4/5/6 GHz collection:

```sh
cp configs/client_aps.example.conf configs/client_aps.conf
chmod 600 configs/client_aps.conf
# Edit SSID/BSSID/channel/frequency/security values.

CONFIG="$PWD/configs/client_aps.conf" \
PHASE=25 FIRMWARE=build_123 SAMPLE=dut01 \
SAMPLES=120 INTERVAL_S=2 \
./client/collect_3band_rssi_phase.sh
```

The temporary NetworkManager secret file is mode 0600 and is deleted
immediately after activation. Do not enable shell tracing when using a real
PSK.

## 3. Analyze driver logs

Run from the project root:

```sh
python3 tools/analyze_wtp_driver_logs.py \
  --config configs/expected_wtp_map.json \
  --label 100:/path/wtp_wl1_100.log \
  --label 25:/path/wtp_wl1_25.log \
  --label 100_restore:/path/wtp_wl1_100_restore.log \
  --output-dir output/5g
```

Generated files:

- `wtp_driver_summary.csv`
- `wtp_driver_delta.csv`
- `wtp_driver_report.md`

The expected delta is relative to the selected baseline:

```text
expected = backoff(baseline_percent) - backoff(target_percent)
```

Use `--baseline-label LABEL` when the first 100% phase is not the desired
baseline.

## 4. Analyze client RSSI

```sh
python3 tools/analyze_rssi.py \
  --config configs/expected_wtp_map.json \
  --label 100:/path/5g_rssi_100.csv \
  --label 25:/path/5g_rssi_25.csv \
  --output-dir output/5g
```

Generated files:

- `rssi_summary.csv`
- `rssi_delta.csv`
- `rssi_report.md`

Without `--strict`, insufficient/no RSSI drop is reported but returns zero
because RSSI is supplementary. `--strict` returns exit code 6 for an RSSI
failure or inconclusive transition.

## 5. Generate the combined report

```sh
python3 tools/generate_wtp_report.py \
  --driver-summary output/5g/wtp_driver_summary.csv \
  --driver-delta output/5g/wtp_driver_delta.csv \
  --rssi-summary output/5g/rssi_summary.csv \
  --rssi-delta output/5g/rssi_delta.csv \
  --out output/5g/wtp_validation_report.md
```

Overall verdicts:

| Driver | RSSI | Overall |
|---|---|---|
| PASS | PASS | `PASS` |
| PASS | fail/inconclusive | `DRIVER_PASS_OTA_INCONCLUSIVE` |
| fail | any | `FAIL_DRIVER_WTP` |
| invalid context | any | `INVALID_TEST_SETUP` |

## Exit codes

| Code | Meaning |
|---:|---|
| 0 | pass, or non-strict RSSI/report inconclusive |
| 1 | invalid arguments/configuration |
| 2 | missing input or required command |
| 3 | parse failure or incomplete mandatory DUT collection |
| 4 | invalid BSSID/frequency/test context |
| 5 | driver WTP failure |
| 6 | RSSI failure/inconclusive in strict OTA mode |

## Test

```sh
python3 -m unittest discover -s tests -v
python3 -m compileall -q tools tests
```

## Tunables

| Tunable | Default | Effect |
|---|---:|---|
| `TIMEOUT_S` | 10 s | Bounded time for each DUT command |
| `SAMPLES` | 120 | RSSI sample count and test duration |
| `INTERVAL_S` | 2 s | RSSI spacing; larger values reduce correlated samples |
| `minimum_valid_rssi_samples` | 30 | Rejects statistically weak phases |
| `tolerance_db` | 0.25 dB | Allowed error per `txpwr_target_max` core |
| `STRICT_CONTEXT` | 1 | Stops RSSI collection on first context mismatch |

The WTP mapping is source-specific. Reconfirm it before using these verdicts on
a different Broadcom implementation or PHY family.

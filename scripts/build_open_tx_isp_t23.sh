#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build Lu-Fi/open-tx-isp (driver/t23/tx-isp-t23.ko) with dual-lens mipi_switch_gpio
# against the exact vermagic-matching T23 Linux 3.10.14 kernel tree.
set -euo pipefail

export SOURCE_DATE_EPOCH=1765500000
export KBUILD_BUILD_TIMESTAMP="Thu Dec 11 00:00:00 UTC 2025"

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
OUT="$REPO/build/open_tx_isp"
EXTRACTED="${EXTRACTED_DIR:-$REPO/../extracted}"
RESEARCH_CACHE="${OPEN_TX_ISP_SRC_CACHE:-$HOME/.cache/open-tx-isp}"
PINNED_COMMIT="${OPEN_TX_ISP_COMMIT:-d60f181b51b582132a864a6c3f667c48a82575ce}"
THINGINO_OUT="${THINGINO_T23_OUT:-$HOME/t23/thingino-firmware/output/ciao/cinnado_d1_t23n_sc2331_atbm6012bx-3.10.14-uclibc}"
KDIR="${T23_KDIR:-$THINGINO_OUT/build/linux-3.10.14}"
CROSS="${T23_CROSS_COMPILE:-$THINGINO_OUT/host/bin/mipsel-linux-}"

[ -d "$KDIR" ] || { echo "ERROR: T23 Linux 3.10.14 build tree missing at $KDIR"; exit 1; }
[ -x "${CROSS}gcc" ] || { echo "ERROR: mipsel-linux-gcc missing at ${CROSS}gcc"; exit 1; }

mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-open-tx-isp.XXXXXX")
trap 'rm -rf "$W"' EXIT

if [ -d "$RESEARCH_CACHE/.git" ]; then
  cp -a "$RESEARCH_CACHE/." "$W/"
  git -C "$W" reset --hard "$PINNED_COMMIT" >/dev/null
  git -C "$W" clean -fdx >/dev/null
else
  git clone https://github.com/Lu-Fi/open-tx-isp.git "$W"
  git -C "$W" checkout "$PINNED_COMMIT" >/dev/null
fi

COMMIT=$(git -C "$W" rev-parse HEAD)
[ "$COMMIT" = "$PINNED_COMMIT" ] || { echo "ERROR: open-tx-isp HEAD $COMMIT != pinned $PINNED_COMMIT"; exit 1; }
[ -z "$(git -C "$W" status --porcelain)" ] || { echo "ERROR: open-tx-isp working tree is dirty"; exit 1; }
echo "$COMMIT" > "$OUT/GIT_COMMIT.txt"
echo "=== Building Lu-Fi/open-tx-isp (commit ${COMMIT:0:12}) for Ingenic T23N Linux 3.10.14 ==="

python3 -B "$REPO/patches/patch_open_tx_isp_t23.py" "$W/driver/t23/tx_isp_t23_core.c"

make -C "$KDIR" \
  M="$W/driver/t23" \
  ARCH=mips \
  CROSS_COMPILE="$CROSS" \
  TX_ISP_GC=y \
  TX_ISP_T23_TRACE=n \
  TX_ISP_T23_BRINGUP_PARAMS=n \
  EXTRA_CFLAGS="-I$KDIR/arch/mips/xburst/soc-t23/include -I$KDIR/arch/mips/xburst/core/include -I$KDIR/arch/mips/xburst/common/include" \
  -j"$(nproc)" \
  modules

KO="$W/driver/t23/tx-isp-t23.ko"
[ -f "$KO" ] || { echo "ERROR: tx-isp-t23.ko was not produced"; exit 1; }
"${CROSS}strip" --strip-debug "$KO"
cp "$KO" "$OUT/tx-isp-t23.ko"
cp "$W/driver/t23/Module.symvers" "$OUT/Module.symvers" 2>/dev/null || true

echo "=== Verifying vermagic, params, kernel symbols, and dual-sensor ABI ==="
VM=$(modinfo -F vermagic "$OUT/tx-isp-t23.ko")
PARMS=$(modinfo -F parm "$OUT/tx-isp-t23.ko")
LIC=$(modinfo -F license "$OUT/tx-isp-t23.ko")
echo "  vermagic: '$VM'"
grep -q "3.10.14__isvp_pike_1.0__ preempt mod_unload MIPS32_R1 32BIT" <<< "$VM" || {
  echo "FAIL: vermagic mismatch!"
  exit 1
}
grep -q "^mipi_switch_gpio:" <<< "$PARMS" || { echo "FAIL: mipi_switch_gpio param missing"; exit 1; }
grep -q "^mipi_active_lens:" <<< "$PARMS" || { echo "FAIL: mipi_active_lens param missing"; exit 1; }
grep -qi "GPL" <<< "$LIC" || { echo "FAIL: license not GPL"; exit 1; }

python3 -B - "$OUT/tx-isp-t23.ko" "$KDIR/Module.symvers" "$EXTRACTED/system/media" << 'PY'
import subprocess, sys, pathlib
ko, symvers, media_dir = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]), pathlib.Path(sys.argv[3])
ksym = {line.split()[1] for line in symvers.read_text().splitlines() if len(line.split()) >= 2}
und = {line.split()[-1] for line in subprocess.check_output(["nm", "-u", str(ko)], text=True).splitlines() if line.strip()}
missing_kern = sorted(und - ksym)
if missing_kern:
    raise SystemExit(f"FAIL: tx-isp-t23.ko has unresolved kernel symbols: {missing_kern}")
print(f"  [OK] Kernel symbol check: {len(und)}/{len(und)} imports resolved in linux-3.10.14/Module.symvers (0 missing)")

exp = set()
for line in subprocess.check_output(["readelf", "-p", "__ksymtab_strings", str(ko)], text=True).splitlines():
    line = line.strip()
    if line.startswith("[") and "]" in line:
        sym = line.split("]", 1)[1].strip()
        if sym:
            exp.add(sym)
if not exp:
    raise SystemExit("FAIL: no exported symbols found in __ksymtab_strings of tx-isp-t23.ko")
print(f"  [OK] Exported __ksymtab_strings: {len(exp)} symbols")
sensor_kos = sorted(media_dir.glob("sensor_*_t23_double.ko"))
if len(sensor_kos) != 4:
    raise SystemExit(f"FAIL: expected 4 sensor_*_t23_double.ko modules in {media_dir}, found {len(sensor_kos)}")
for sko in sensor_kos:
    su = {line.split()[-1] for line in subprocess.check_output(["nm", "-u", str(sko)], text=True).splitlines() if line.strip()}
    miss = sorted(su - ksym - exp)
    if miss:
        raise SystemExit(f"FAIL: {sko.name} missing symbols in open tx-isp-t23.ko: {miss}")
    print(f"  [OK] Sensor ABI match: {sko.name} ({len(su)}/{len(su)} symbols resolved, 0 missing)")
PY

(cd "$OUT" && sha256sum tx-isp-t23.ko > SHA256SUMS && cat SHA256SUMS)
echo "== OK: $OUT/tx-isp-t23.ko ($(stat -c %s "$OUT/tx-isp-t23.ko") bytes, GPL-3.0 open-tx-isp) =="

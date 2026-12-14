#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# End-to-end reproducible build & 10-gate verification for open-t23-dual
# (including Lu-Fi/open-tx-isp GPL-3.0 ISP driver & Lu-Fi/openimp native Helix stack).
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
cd "$SCRIPT_DIR"

THINGINO_OUT="${THINGINO_T23_OUT:-$HOME/t23/thingino-firmware/output/ciao/cinnado_d1_t23n_sc2331_atbm6012bx-3.10.14-uclibc}"
UBOOT_SRC="${T23_UBOOT_SRC:-$THINGINO_OUT/build/uboot-2013.07}"

echo "=== [1/7] Building MIPS32r1 Base (BusyBox 1.38.0, Dropbear 2026.94, wpa_supplicant 2.12) ==="
bash scripts/build_busybox_mips32.sh
bash scripts/build_dropbear_mips32.sh
bash scripts/build_wpa_mips32.sh

echo "=== [2/7] Building MIPS32r1 Core Daemons (vf-rtspd, onvifd, cctv-mediad, cctv-tlsd, cctv-fusslink) ==="
bash scripts/build_core_daemons_mips32.sh

echo "=== [3/7] Building Lu-Fi/open-tx-isp T23 GPL-3.0 Kernel Module (dual-lens mipi_switch_gpio=7) ==="
bash scripts/build_open_tx_isp_t23.sh

echo "=== [4/7] Building Lu-Fi/openimp T23 Native Helix Static Musl Stack (zero OEM libimp) ==="
bash scripts/build_openimp_t23.sh

echo "=== [5/7] Building & ASan/QEMU Testing 7 Clean-Room GPL-2.0 T23 Daemons (incl. OpenIMP t23-capture) ==="
bash scripts/build_t23_daemons_mips32.sh

if [ -d "$UBOOT_SRC" ]; then
  echo "=== [5b/7] Building Open-Source Thingino T23N U-Boot (optional T48 open-uboot ROM) ==="
  bash scripts/build_uboot_t23n.sh
fi

echo "=== [6/7] Packing Deterministic SquashFS (mtd2/mtd3/mtd4), 8 MiB Full ROM & Bidirectional MicroSD/Web VP_OTA ==="
python3 -B tools/pack_t23_dual_fw.py
python3 -B tools/pack_vp_ota.py --restore-stock

echo "=== [7/7] Running All 10 Automated Verification Gates + Bidirectional SD/OTA E2E ==="
python3 -BO tools/verify_open_fw.py
python3 -BO tools/test_bidirectional_sd_flash.py

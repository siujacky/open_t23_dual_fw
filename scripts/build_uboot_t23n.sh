#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build open-source GPL-2.0 Thingino U-Boot (2013.07 + 15 Thingino patches, isvp_t23n_sfcnor)
# configured for VStarcam / VeePai O-KAM QC6 (Ingenic T23N, 64 MiB SIP DDR2, XMC XM25QH64C)
# plus matching 32 KiB CRC-32 u-boot-env.bin at CONFIG_ENV_OFFSET=0x30000 (fits cleanly in 256 KiB mtd0).
set -euo pipefail

export SOURCE_DATE_EPOCH=1765500000
export KBUILD_BUILD_TIMESTAMP="Thu Dec 11 00:00:00 UTC 2025"

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
OUT="$REPO/build/uboot"
THINGINO_OUT="${THINGINO_T23_OUT:-$HOME/t23/thingino-firmware/output/ciao/cinnado_d1_t23n_sc2331_atbm6012bx-3.10.14-uclibc}"
UBOOT_SRC="${T23_UBOOT_SRC:-$THINGINO_OUT/build/uboot-2013.07}"
CROSS="${T23_CROSS_COMPILE:-$THINGINO_OUT/host/bin/mipsel-linux-}"
MKENV="${T23_MKENVIMAGE:-$THINGINO_OUT/host/bin/mkenvimage}"

[ -d "$UBOOT_SRC" ] || { echo "ERROR: Thingino U-Boot source tree missing at $UBOOT_SRC"; exit 1; }
[ -x "${CROSS}gcc" ] || { echo "ERROR: mipsel-linux-gcc missing at ${CROSS}gcc"; exit 1; }
[ -x "$MKENV" ] || { echo "ERROR: mkenvimage missing at $MKENV"; exit 1; }

mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-uboot.XXXXXX")
trap 'rm -rf "$W"' EXIT
cp -a "$UBOOT_SRC/." "$W/"

echo "=== Configuring Thingino U-Boot (isvp_t23n_sfcnor) for O-KAM QC6 ==="
python3 -B "$REPO/patches/patch_thingino_uboot_qc6.py" \
  "$W/include/configs/isvp_common.h" \
  "$OUT/uenv_qc6.txt"

# Clean build with exact Thingino flags (CONFIG_BOOTARGS_EXTERNAL=1, -j1 as upstream requires)
export PATH="$THINGINO_OUT/host/bin:$PATH"
make -C "$W" ARCH=mips CROSS_COMPILE="$CROSS" distclean >/dev/null
make -C "$W" ARCH=mips CROSS_COMPILE="$CROSS" isvp_t23n_sfcnor_config
make -C "$W" ARCH=mips CROSS_COMPILE="$CROSS" \
  CONFIG_BOOTARGS_EXTERNAL=1 \
  -j1 u-boot-lzo-with-spl.bin

BIN="$W/u-boot-lzo-with-spl.bin"
[ -f "$BIN" ] || { echo "ERROR: u-boot-lzo-with-spl.bin not produced!"; exit 1; }
SZ=$(stat -c %s "$BIN")
if [ "$SZ" -gt $((192 * 1024)) ]; then
  echo "FAIL: u-boot-lzo-with-spl.bin ($SZ B) exceeds 192 KiB (0x30000 ENV offset)!"
  exit 1
fi
cp "$BIN" "$OUT/u-boot-lzo-with-spl.bin"

# Generate matching 32 KiB (0x8000) CRC-32 environment image for offset 0x30000
"$MKENV" -s 0x8000 -p 0xFF -o "$OUT/u-boot-env.bin" "$OUT/uenv_qc6.txt"

# Assemble exact 256 KiB (0x40000) mtd0_boot_openuboot.bin:
#   0x00000..0x2FFFF (192 KiB): u-boot-lzo-with-spl.bin (0xFF padded)
#   0x30000..0x37FFF ( 32 KiB): u-boot-env.bin (CRC-32 verified)
#   0x38000..0x3FFFF ( 32 KiB): 0xFF spare (exact 256 KiB mtd0 match)
python3 -B - "$OUT/u-boot-lzo-with-spl.bin" "$OUT/u-boot-env.bin" "$OUT/mtd0_boot_openuboot.bin" << 'PY'
import pathlib, struct, sys, zlib
ub, env, out = pathlib.Path(sys.argv[1]).read_bytes(), pathlib.Path(sys.argv[2]).read_bytes(), pathlib.Path(sys.argv[3])
if len(ub) > 0x30000:
    raise SystemExit(f"uboot too large: {len(ub)}")
if len(env) != 0x8000:
    raise SystemExit(f"env wrong size: {len(env)}")
if ub[:9] != bytes.fromhex("060504030255aa55aa"):
    raise SystemExit(f"Bad Ingenic SPL magic: {ub[:9].hex()}")
crc_hdr = struct.unpack_from("<I", env, 0)[0]
crc_calc = zlib.crc32(env[4:]) & 0xFFFFFFFF
if crc_hdr != crc_calc:
    raise SystemExit(f"Bad env CRC32: hdr=0x{crc_hdr:08x} calc=0x{crc_calc:08x}")
if b"gpio_default=" in ub or b"gpio_default=" in env:
    raise SystemExit("Cinnado D1 gpio_default leaked!")
if b"autoupdate" in ub or b"autoupdate" in env or b"sdupdate" in ub:
    raise SystemExit("Unauthenticated SD autoupdate/sdupdate leaked!")
for req in (
    b"disable_sd=true",
    b"panic_timeout=10",
    b"mtdparts=jz_sfc:256k(boot),1376k(kernel),3136k(root),2976k(system),192k(www),256k(param),8m@0(all)",
    b"root=/dev/mtdblock2",
    b"kern_addr=0x40000",
    b"bootcmd=sf probe; setenv bootargs ",
    b"sf read ${loadaddr} ${kern_addr} ${kern_size}; bootm ${loadaddr}",
):
    if req not in env:
        raise SystemExit(f"Missing required U-Boot env entry: {req!r}")
mtd0 = ub + b"\xff" * (0x30000 - len(ub)) + env + b"\xff" * 0x8000
if len(mtd0) != 0x40000:
    raise SystemExit(f"mtd0 wrong size: {len(mtd0)}")
out.write_bytes(mtd0)
print(f"  [OK] Assembled {out.name}: 262,144 B (SPL+U-Boot={len(ub):,} B, env@0x30000=32,768 B CRC=0x{crc_hdr:08x}, disable_sd=true, SPL magic OK)")
PY

(cd "$OUT" && sha256sum u-boot-lzo-with-spl.bin u-boot-env.bin mtd0_boot_openuboot.bin > SHA256SUMS && cat SHA256SUMS)
echo "== OK: Thingino open-source GPL-2.0 T23N U-Boot built & verified =="

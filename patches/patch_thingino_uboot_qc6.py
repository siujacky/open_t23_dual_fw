#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
patch_thingino_uboot_qc6.py - Configure Thingino U-Boot 2013.07 (isvp_t23n_sfcnor)
for VStarcam / VeePai O-KAM QC6 (Ingenic T23N, 64 MiB SIP DDR2, XMC XM25QH64C 8 MiB).

Replaces Cinnado D1's CONFIG_DEVICE_ENV in include/configs/isvp_common.h with O-KAM QC6's
verified 6-partition mtdparts, bootargs, bootcmd, and safe opt-in MicroSD updater
(enable_updates=false by default; never touches mtd5 PCAM factory calibration).
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

QC6_ENV_LINES = [
    'baudrate=115200',
    'bootdelay=2',
    'panic_timeout=10',
    'serialport=ttyS1',
    'loadaddr=0x80600000',
    'osmem=42M@0x0',
    'rmem=22M@0x2A00000',
    'root=/dev/mtdblock2',
    'rootfstype=squashfs',
    'init=/linuxrc',
    'kern_addr=0x40000',
    'kern_size=0x158000',
    'flash_len=0x800000',
    'disable_sd=true',
    'disable_eth=true',
    'mtdparts=jz_sfc:256k(boot),1376k(kernel),3136k(root),2976k(system),192k(www),256k(param),8m@0(all)',
    # Direct SPI NOR boot only (disable_sd=true + CONFIG_AUTO_UPDATE/SDUPDATE/SDSTART stripped);
    # MicroSD upgrades/recovery are handled safely in Linux by physical-Reset-gated
    # /usr/sbin/t23-ota --sd-boot (SHA-256 + CRC-32 + SquashFS + mtd4->3->2, mtd5 untouched).
    'bootcmd=sf probe; setenv bootargs console=${serialport},${baudrate}n8 quiet panic=${panic_timeout} mem=${osmem} rmem=${rmem} init=${init} rootfstype=${rootfstype} root=${root} mtdparts=${mtdparts}; sf read ${loadaddr} ${kern_addr} ${kern_size}; bootm ${loadaddr}',
]


def c_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


def strip_macro(text: str, macro: str, path: Path) -> str:
    pat = re.compile(rf"^#define\s+{re.escape(macro)}\b.*$", re.MULTILINE)
    new_text, n = pat.subn(f"/* open-t23-dual: disabled {macro} (protects mtd0/mtd1/mtd5 PCAM) */", text)
    if n != 1:
        raise SystemExit(f"ERROR: expected 1 definition of {macro} in {path}, found {n}")
    return new_text


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit(f"Usage: {sys.argv[0]} <isvp_common.h> <out_uenv.txt>")
    hdr_path = Path(sys.argv[1])
    uenv_out = Path(sys.argv[2])

    text = hdr_path.read_text(encoding="utf-8")
    c_block = "#ifndef CONFIG_DEVICE_ENV\n#define CONFIG_DEVICE_ENV \\\n"
    for idx, line in enumerate(QC6_ENV_LINES):
        end = " \\\n" if idx + 1 < len(QC6_ENV_LINES) else "\n"
        c_block += f'"{c_escape(line)}\\0"{end}'
    c_block += "#endif"

    pat = re.compile(r"#ifndef CONFIG_DEVICE_ENV.*?#endif", re.DOTALL)
    if not pat.search(text):
        raise SystemExit(f"ERROR: CONFIG_DEVICE_ENV block not found in {hdr_path}")
    new_text = pat.sub(lambda _: c_block, text, count=1)

    # Disable unauthenticated U-Boot MicroSD auto-flash / auto-boot commands so an inserted
    # SD card can never overwrite mtd0/mtd1/mtd5 PCAM without holding physical Reset in Linux.
    for macro in ("CONFIG_AUTO_UPDATE", "CONFIG_CMD_SDSTART", "CONFIG_CMD_SDUPDATE"):
        new_text = strip_macro(new_text, macro, hdr_path)

    # Also set CONFIG_BOOTDELAY to 2s for easy UART recovery without slowing boot
    new_text, n_delay = re.subn(
        r"#define\s+CONFIG_BOOTDELAY\s+-?\d+",
        "#define CONFIG_BOOTDELAY\t\t2",
        new_text,
        count=1,
    )
    if n_delay != 1:
        raise SystemExit(f"ERROR: CONFIG_BOOTDELAY not found in {hdr_path}")

    # Clear generic Thingino gpio_ircut pin list (GPIOs 52/53/58 are I2C2/Reset on O-KAM QC6)
    ircut_pat = re.compile(r'#define CONFIG_GPIO_IRCUT_SETTINGS \\\n"gpio_ircut=[^"]*"')
    new_text, n_ircut = ircut_pat.subn('#define CONFIG_GPIO_IRCUT_SETTINGS ""', new_text)
    if n_ircut < 1:
        raise SystemExit(f"ERROR: CONFIG_GPIO_IRCUT_SETTINGS not found in {hdr_path}")
    hdr_path.write_text(new_text, encoding="utf-8", newline="\n")

    # Align CONFIG_EXTRA_SETTINGS in sibling isvp_t23.h to 42M/22M (avoid duplicate osmem/rmem)
    t23_hdr = hdr_path.parent / "isvp_t23.h"
    if t23_hdr.is_file():
        t23_txt = t23_hdr.read_text(encoding="utf-8")
        old_mem = '"osmem=41M@0x0\\0" \\\n"rmem=23M@0x2900000\\0"'
        new_mem = '"osmem=42M@0x0\\0" \\\n"rmem=22M@0x2A00000\\0"'
        if t23_txt.count(old_mem) == 1:
            t23_hdr.write_text(t23_txt.replace(old_mem, new_mem, 1), encoding="utf-8", newline="\n")

    # Guard arch/mips/lib/board.c autoupdate_status reference with #ifdef CONFIG_AUTO_UPDATE
    board_c = hdr_path.parent.parent.parent / "arch" / "mips" / "lib" / "board.c"
    if board_c.is_file():
        btxt = board_c.read_text(encoding="utf-8")
        old_ext = "extern int autoupdate_status;"
        old_chk = (
            "\t\tif (autoupdate_status == 3) {\n"
            "\t\t\tprintf(\"MMC:   Auto-update is set to 'full'. Reset to updated firmware...\\n\");\n"
            "\t\t\tdo_reset(NULL, 0, 0, NULL);\n"
            "\t\t}"
        )
        if btxt.count(old_ext) != 1 or btxt.count(old_chk) != 1:
            raise SystemExit(f"ERROR: expected autoupdate_status anchor in {board_c}")
        btxt = btxt.replace(old_ext, "#ifdef CONFIG_AUTO_UPDATE\n" + old_ext + "\n#endif", 1)
        btxt = btxt.replace(old_chk, "#ifdef CONFIG_AUTO_UPDATE\n" + old_chk + "\n#endif", 1)
        board_c.write_text(btxt, encoding="utf-8", newline="\n")

    uenv_out.parent.mkdir(parents=True, exist_ok=True)
    uenv_out.write_text("\n".join(QC6_ENV_LINES) + "\n", encoding="utf-8", newline="\n")
    print(f"[OK] Patched {hdr_path} + board.c (n_ircut={n_ircut}, SD auto-exec stripped) and emitted {uenv_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

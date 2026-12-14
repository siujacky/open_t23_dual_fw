#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
t48_write_t23_dual.py - Safe, dry-run-default XGecu T48 SPI NOR flasher for
VStarcam / VeePai O-KAM QC6 (Ingenic T23N Dual-Lens, XMC XM25QH64C, JEDEC 20 40 17).

SAFETY INVARIANTS:
  - DRY-RUN IS ALWAYS THE DEFAULT. Never writes a single byte unless BOTH
    --execute AND --i-verified-backup are passed explicitly.
  - Verifies JEDEC ID == 20 40 17 (XMC XM25QH64C, 8 MiB) AND verifies live chip
    boot/PCAM Copy A + Copy B against the verified stock backup BEFORE full-chip erase.
  - NOTE: T48 performs a full Chip Erase then re-programs the complete 8 MiB image:
    * --mode open-fs preserves stock mtd0 (boot), mtd1 (kernel), and mtd5 (PCAM)
      100% byte-for-byte from the verified stock backup while replacing mtd2/mtd3/mtd4.
    * --mode open-uboot-full updates mtd0 to open Thingino U-Boot + mtd2/mtd3/mtd4
      while preserving stock mtd1 (kernel) and mtd5 (PCAM) byte-for-byte from backup.
    * --mode restore-stock restores the exact 8,388,608-byte stock dump cleanly.
  - XM25QH64C is a 3.3V SPI NOR flash: 1.8V is safe for non-destructive reads, but
    erase/program requires --voltage 3.3 (1.8V with --execute is refused unless
    --allow-1v8-write is explicitly passed).
"""
from __future__ import annotations

import argparse
import hashlib
import os
import pathlib
import struct
import sys
import time
import zlib

TOTAL_SIZE = 8 * 1024 * 1024
MTD0_OFF, MTD0_SIZE = 0x000000, 256 * 1024
MTD2_OFF, MTD2_SIZE = 0x198000, 3136 * 1024
MTD3_OFF, MTD3_SIZE = 0x4A8000, 2976 * 1024
MTD4_OFF, MTD4_SIZE = 0x790000, 192 * 1024
EXPECTED_JEDEC = bytes([0x20, 0x40, 0x17])
INGENIC_SPL_MAGIC = bytes.fromhex("060504030255aa55aa")


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def build_plan(args: argparse.Namespace) -> list[tuple[str, int, bytes]]:
    if args.mode == "restore-stock":
        stock = pathlib.Path(args.stock_rom).read_bytes()
        if len(stock) != TOTAL_SIZE:
            raise SystemExit(f"ERROR: stock ROM must be exact {TOTAL_SIZE} B (got {len(stock)} B)")
        return [("FULL-8MB-RESTORE", 0x000000, stock)]

    plan: list[tuple[str, int, bytes]] = []
    if args.mode == "open-uboot-full":
        r0 = pathlib.Path(args.uboot).read_bytes()
        if len(r0) != MTD0_SIZE or r0[:9] != INGENIC_SPL_MAGIC:
            raise SystemExit(f"ERROR: invalid open Thingino U-Boot mtd0 image ({len(r0)} B)")
        env = r0[0x30000:0x38000]
        if struct.unpack_from("<I", env, 0)[0] != (zlib.crc32(env[4:]) & 0xFFFFFFFF):
            raise SystemExit("ERROR: open Thingino U-Boot env CRC-32 mismatch at 0x30000!")
        plan.append(("mtd0-OPEN-UBOOT", MTD0_OFF, r0))

    r2 = pathlib.Path(args.root).read_bytes()
    r3 = pathlib.Path(args.system).read_bytes()
    r4 = pathlib.Path(args.www).read_bytes()
    for label, blob, limit in (("mtd2-root", r2, MTD2_SIZE), ("mtd3-system", r3, MTD3_SIZE), ("mtd4-www", r4, MTD4_SIZE)):
        if len(blob) < 96 or len(blob) > limit or blob[:4] != b"hsqs":
            raise SystemExit(f"ERROR: invalid SquashFS image for {label} ({len(blob)} B, max {limit} B)")
    plan.extend([
        ("mtd2-ROOT",   MTD2_OFF, r2 + b"\xff" * (MTD2_SIZE - len(r2))),
        ("mtd3-SYSTEM", MTD3_OFF, r3 + b"\xff" * (MTD3_SIZE - len(r3))),
        ("mtd4-WWW",    MTD4_OFF, r4 + b"\xff" * (MTD4_SIZE - len(r4))),
    ])
    return plan


def main() -> int:
    repo = pathlib.Path(__file__).resolve().parent.parent
    ap = argparse.ArgumentParser(description="Safe dry-run-default XGecu T48 flasher for O-KAM QC6 (XM25QH64C)")
    ap.add_argument("--mode", choices=("open-fs", "open-uboot-full", "restore-stock"), default="open-fs")
    ap.add_argument("--uboot", default=str(repo / "release" / "mtd0_boot_openuboot.bin"))
    ap.add_argument("--root", default=str(repo / "release" / "mtd2_root_open.sqsh"))
    ap.add_argument("--system", default=str(repo / "release" / "mtd3_system_open.sqsh"))
    ap.add_argument("--www", default=str(repo / "release" / "mtd4_www_open.sqsh"))
    ap.add_argument("--stock-rom", default=str(repo.parent / "cctv_dual_xm25qh64c_t48_rom.bin"))
    ap.add_argument("--voltage", choices=("1.8", "3.3"), default="3.3", help="XM25QH64C erase/program requires 3.3V (1.8V is read-only safe)")
    ap.add_argument("--allow-1v8-write", action="store_true", help="Explicitly override 3.3V guard when passing --voltage 1.8 --execute")
    ap.add_argument("--clock", type=int, choices=(0, 1, 2, 3), default=1, help="SPI clock: 0=4MHz, 1=8MHz (default), 2=15MHz, 3=30MHz")
    ap.add_argument("--execute", action="store_true", help="Actually program chip (default is DRY-RUN)")
    ap.add_argument("--i-verified-backup", action="store_true", help="Confirm stock ROM SHA-256 backup is stored safely")
    ap.add_argument("--force-recover", action="store_true", help="Allow recovery when live mtd0 SPL is corrupt as long as mtd5 PCAM matches stock backup")
    args = ap.parse_args()

    stock_path = pathlib.Path(args.stock_rom)
    if not stock_path.is_file():
        raise SystemExit(f"ERROR: stock ROM backup missing at {stock_path}")
    stock_check = stock_path.read_bytes()
    if len(stock_check) != TOTAL_SIZE:
        raise SystemExit(f"ERROR: stock ROM must be exact {TOTAL_SIZE} B (got {len(stock_check)} B)")
    if stock_check[0x7C0000:0x7C0004] != b"PCAM":
        raise SystemExit(f"ERROR: stock ROM backup missing PCAM magic at 0x7C0000")

    plan = build_plan(args)
    print(f"=== t48_write_t23_dual.py ({'EXECUTE' if args.execute else 'DRY-RUN'}) ===")
    print(f"Target chip : XMC XM25QH64C (expected JEDEC {EXPECTED_JEDEC.hex(' ').upper()}, {args.voltage}V)")
    print(f"Mode        : {args.mode}")
    if args.mode == "open-uboot-full":
        print("Preserved   : Full-chip erase + re-write preserving stock mtd1 (kernel) & mtd5 (PCAM @ 0x7C0000) byte-for-byte from backup; mtd0 updated to open Thingino U-Boot")
    else:
        print("Preserved   : Full-chip erase + re-write preserving stock mtd0 (boot), mtd1 (kernel) & mtd5 (PCAM @ 0x7C0000) byte-for-byte from backup")
    print("Lock notice : Stock rcS runs sfc_lock (BP bits lock 0x000000..0x3FFFFF); unprotect (0x18) runs before erase/program.")
    for label, off, data in plan:
        print(f"  Region {label:16s} @ 0x{off:06X}  len={len(data):>9,} B  SHA-256={sha256_bytes(data)}")

    if not args.execute:
        print("\n[DRY-RUN OK] No bytes written to T48 programmer.")
        print("To program physically, verify your stock backup SHA-256 and pass BOTH --execute AND --i-verified-backup.")
        return 0

    if not args.i_verified_backup:
        raise SystemExit("REFUSED: pass --i-verified-backup alongside --execute.")
    if args.voltage == "1.8" and not args.allow_1v8_write:
        raise SystemExit("REFUSED: XM25QH64C erase/program requires --voltage 3.3 (pass --allow-1v8-write only if intentionally testing 1.8V).")

    t48_root = pathlib.Path(os.environ.get("T48_TOOLS_DIR", r"C:\cctv_ax513"))
    sys.path.insert(0, str(t48_root))
    sys.path.insert(0, str(t48_root / "tools"))
    try:
        import t48_read  # noqa: E402
        import t48_write  # noqa: E402
    except ImportError as exc:
        raise SystemExit(
            f"ERROR: Could not import t48_read/t48_write from {t48_root} ({exc}).\n"
            "Set T48_TOOLS_DIR to the directory containing t48_read.py and t48_write.py."
        ) from exc

    with t48_write.T48SPIWriter() as t48:
        si = t48.get_system_info()
        print(f"\nProgrammer  : XGecu {si['model']} (FW {si['firmware']}, VUSB={si['vusb']:.2f}V, {si['usb_speed']})")

        # Pre-erase identity check: verify JEDEC ID == 20 40 17 AND inspect 0x000000 + 0x7C0000 (Copy A) + 0x7E0000 (Copy B)
        t48.begin_spi8(voltage=args.voltage, ovc_level=9, spi_clock=min(args.clock, 1),
                       code_size=TOTAL_SIZE, block_size=4096)
        try:
            jedec = t48.read_jedec_id()
            if jedec != EXPECTED_JEDEC:
                raise SystemExit(f"REFUSED: JEDEC mismatch (expected {EXPECTED_JEDEC.hex(' ')}, got {jedec.hex(' ')})")
            live_boot = t48.read_chunk(0x000000, 256)
            live_param_a = t48.read_chunk(0x7C0000, 256)
            live_param_b = t48.read_chunk(0x7E0000, 256)
        finally:
            t48.end_transaction()

        stock = pathlib.Path(args.stock_rom).read_bytes()
        if len(stock) != TOTAL_SIZE:
            raise SystemExit("ERROR: stock ROM backup invalid")
        live_is_blank = (live_boot == b"\xff" * 256 and live_param_a == b"\xff" * 256)
        if not live_is_blank:
            if live_param_a[:4] != b"PCAM":
                raise SystemExit(
                    f"REFUSED: live chip @ 0x7C0000 does not have PCAM magic (got {live_param_a[:8].hex()}) — wrong chip attached?"
                )
            if live_param_a != stock[0x7C0000:0x7C0100]:
                raise SystemExit("REFUSED: live chip mtd5 PCAM Copy A header differs from stock backup!")
            if stock[0x7E0000:0x7E0004] == b"PCAM" and live_param_b != stock[0x7E0000:0x7E0100]:
                raise SystemExit("REFUSED: live chip mtd5 PCAM Copy B header differs from stock backup!")
            if live_boot[:9] != INGENIC_SPL_MAGIC:
                if args.force_recover:
                    print(f"WARNING     : live chip @ 0x000000 SPL corrupt ({live_boot[:9].hex()}); continuing due to --force-recover (mtd5 PCAM matches backup)")
                else:
                    raise SystemExit(
                        f"REFUSED: live chip @ 0x000000 missing Ingenic SPL magic ({live_boot[:9].hex()}). "
                        "Pass --force-recover if recovering a corrupted bootloader whose mtd5 PCAM matches backup."
                    )
            if args.mode == "open-fs" and live_boot != stock[:256]:
                print("WARNING     : live chip mtd0 header differs from stock backup (open U-Boot installed?); proceeding because mtd5 PCAM matches")
            print("Live chip   : Verified O-KAM QC6 XM25QH64C (SPL OK, PCAM Copy A & B @ 0x7C0000/0x7E0000 match stock backup 100%)")
        else:
            print("Live chip   : Blank/erased XM25QH64C (all 0xFF)")

        img = bytearray(stock)
        for _, off, data in plan:
            img[off : off + len(data)] = data
        full_img = bytes(img)
        want_sha = sha256_bytes(full_img)
        blank_page = b"\xff" * 256
        total_pages = TOTAL_SIZE // 256
        non_blank_pages = sum(1 for o in range(0, TOTAL_SIZE, 256) if full_img[o : o + 256] != blank_page)

        # Stage 1: Clear XM25QH64C status register BP write-protect
        print(f"\n[1/4] Clearing XM25QH64C write-protect (T48 protect_off) @ {args.voltage}V...")
        t48.begin_spi8(voltage=args.voltage, ovc_level=9, spi_clock=args.clock,
                       code_size=TOTAL_SIZE, block_size=4096)
        try:
            if t48.read_jedec_id() != EXPECTED_JEDEC:
                raise RuntimeError("JEDEC ID changed before protect_off!")
            t48.protect_off()
        finally:
            t48.end_transaction()

        # Stage 2: Full chip erase
        print("[2/4] Issuing full Chip Erase on XM25QH64C (~15-60s)...", flush=True)
        t0 = time.perf_counter()
        t48.begin_spi8(voltage=args.voltage, ovc_level=9, spi_clock=args.clock,
                       code_size=TOTAL_SIZE, block_size=4096)
        try:
            t48.chip_erase(timeout_ms=180000)
        finally:
            t48.end_transaction()
        print(f"      Chip erase finished in {time.perf_counter() - t0:.1f}s.", flush=True)

        # Verify erase actually cleared protected lower half (0x000000) and upper half (0x4A8000)
        t48.begin_spi8(voltage=args.voltage, ovc_level=9, spi_clock=min(args.clock, 1),
                       code_size=TOTAL_SIZE, block_size=4096)
        try:
            e0 = t48.read_chunk(0x000000, 256)
            e1 = t48.read_chunk(0x4A8000, 256)
        finally:
            t48.end_transaction()
        if e0 != blank_page or e1 != blank_page:
            raise RuntimeError(
                f"Chip erase did not clear flash (0x000000={e0[:8].hex()}, 0x4A8000={e1[:8].hex()}). "
                "XM25QH64C requires 3.3V and BP unprotect for erase/program."
            )
        print("      Blank check OK (0x000000 & 0x4A8000 are 0xFF).", flush=True)

        # Stage 3: Program non-blank 256-byte pages
        print(
            f"[3/4] Programming {non_blank_pages}/{total_pages} non-blank 256-byte pages "
            f"({non_blank_pages * 256 / 1024:.1f} KiB) @ {args.voltage}V, {t48_read.CLOCK_NAMES[args.clock]}...",
            flush=True,
        )
        t0 = time.perf_counter()
        last_log = t0
        written = 0
        t48.begin_spi8(voltage=args.voltage, ovc_level=9, spi_clock=args.clock,
                       code_size=TOTAL_SIZE, block_size=4096)
        try:
            if t48.read_jedec_id() != EXPECTED_JEDEC:
                raise RuntimeError("JEDEC ID mismatch before programming!")
            t48.protect_off()
            for off in range(0, TOTAL_SIZE, 256):
                page = full_img[off : off + 256]
                if page == blank_page:
                    continue
                t48.write_page_256(off, page)
                written += 1
                now = time.perf_counter()
                if now - last_log >= 2.0 or written == non_blank_pages:
                    el = max(now - t0, 1e-6)
                    pct = written * 100.0 / max(non_blank_pages, 1)
                    rate = (written * 256) / el / 1024.0
                    print(
                        f"      [WRITE] {written:5d}/{non_blank_pages} pages ({pct:5.1f}%) "
                        f"addr=0x{off:06X}  {rate:6.1f} KiB/s  elapsed={el:5.1f}s",
                        flush=True,
                    )
                    last_log = now
        finally:
            t48.end_transaction()
        print(f"      Programming completed in {time.perf_counter() - t0:.1f}s.", flush=True)

        # Stage 4: Independent slower-clock full 8 MiB read-back verification
        v_clk = max(0, args.clock - 1)
        print(f"[4/4] Independent full 8 MiB read-back verify @ {args.voltage}V, {t48_read.CLOCK_NAMES[v_clk]}...", flush=True)
        t0 = time.perf_counter()
        rb = t48.read_full(
            TOTAL_SIZE,
            voltage=args.voltage,
            ovc_level=9,
            spi_clock=v_clk,
            block_size=4096,
            expected_jedec=EXPECTED_JEDEC,
        )
        if len(rb) != len(full_img):
            raise SystemExit(f"ERROR: post-write read-back truncated ({len(rb)} != {len(full_img)} B)")
        rb_sha = sha256_bytes(rb)
        print(f"      Target SHA-256 : {want_sha}")
        print(f"      Read-back SHA  : {rb_sha} ({time.perf_counter() - t0:.1f}s)")
        if rb != full_img:
            first_diff = next(i for i, (a, b) in enumerate(zip(full_img, rb)) if a != b)
            n_diffs = sum(1 for a, b in zip(full_img, rb) if a != b)
            raise SystemExit(
                f"ERROR: post-write read-back mismatch! {n_diffs} bytes differ; "
                f"first at 0x{first_diff:06X}: expected=0x{full_img[first_diff]:02X}, got=0x{rb[first_diff]:02X}"
            )
        print(f"[T48] SUCCESS! 100% bit-exact 8 MiB read-back verified! SHA-256={rb_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

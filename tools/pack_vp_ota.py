#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
pack_vp_ota.py - Deterministic MicroSD & Web UI VP_OTA_*.bin firmware packer for
VStarcam / VeePai O-KAM QC6 (stock /usr/sbin/tfUpgrade & open t23-ota).

Format verified directly from stock /usr/sbin/tfUpgrade (and /usr/sbin/vp_update):
  - File name on FAT32/exFAT MicroSD root: VP_OTA_*.bin
  - 40-byte file header:
      uint32_t reserved0 (0)
      uint32_t reserved1 (0)
      char     version[32] ("www.veepai.com-20.211.109.99", NUL-padded)
  - Sequence of partition records until EOF:
      struct vp_ota_part_hdr (16 bytes, little-endian <4I):
        uint32_t type:
          3 -> /dev/mtd2 (root)   [type < 4 triggers `sfc_lock unlock` in tfUpgrade!]
          5 -> /dev/mtd3 (system)
          9 -> /dev/mtd4 (www)
          (type 2 = /dev/mtd1 kernel is intentionally OMITTED; mtd0/mtd1/mtd5 stay untouched!)
        uint32_t offset: MTD flash offset (0x198000 / 0x4A8000 / 0x790000)
        uint32_t size:   payload length in bytes (64 KiB aligned, >= 65536, <= MTD size)
        uint32_t crc:    standard IEEE 802.3 CRC-32 (zlib.crc32(payload) & 0xFFFFFFFF)
      uint8_t payload[size]
"""
from __future__ import annotations

import argparse
import hashlib
import os
import struct
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
RELEASE = REPO / "release"
EXTRACTED_PARTS = Path(os.environ.get("EXTRACTED_DIR", str(REPO.parent / "extracted"))) / "partitions"

ERASE_SIZE = 65536        # 64 KiB SPI NOR erase block & tfUpgrade HeadLen
WEB_OTA_MAX_BYTES = 6600000  # onvifd POST /api/ota/upload max Content-Length
VP_OTA_HDR_FMT = "<II32s"
VP_OTA_PART_FMT = "<4I"

# Verified stock tfUpgrade type IDs, MTD flash offsets, and byte budgets
PART_SPECS = [
    ("mtd2", 3, 0x198000, 3136 * 1024, "mtd2_root_open.sqsh", "mtd2_root.sqsh"),
    ("mtd3", 5, 0x4A8000, 2976 * 1024, "mtd3_system_open.sqsh", "mtd3_system.sqsh"),
    ("mtd4", 9, 0x790000,  192 * 1024, "mtd4_www_open.sqsh", "mtd4_www.sqsh"),
]


def pad_eraseblock(raw: bytes, max_bytes: int, label: str) -> bytes:
    if len(raw) < 96 or raw[:4] != b"hsqs":
        raise SystemExit(f"ERROR: {label} is not a valid SquashFS image (bad magic)")
    if len(raw) > max_bytes:
        raise SystemExit(f"ERROR: {label} ({len(raw):,} B) exceeds MTD budget ({max_bytes:,} B)")
    if len(raw) == max_bytes:
        padded_len = max_bytes
    else:
        padded_len = min(max_bytes, max(ERASE_SIZE, ((len(raw) + ERASE_SIZE - 1) // ERASE_SIZE) * ERASE_SIZE))
    return raw + (b"\xff" * (padded_len - len(raw)))


def refresh_release_sha256sums(written_vp_otas: list[str]) -> None:
    """Keep release/SHA256SUMS.txt synchronized with core release images & freshly built VP_OTA archives."""
    tracked = [
        "mtd2_root_open.sqsh",
        "mtd3_system_open.sqsh",
        "mtd4_www_open.sqsh",
        "t23_dual_open_8mb_full.bin",
        "mtd0_boot_openuboot.bin",
        "t23_dual_open_8mb_full_openuboot.bin",
    ] + list(written_vp_otas)
    sums = []
    seen = set()
    for name in tracked:
        if name in seen:
            continue
        seen.add(name)
        p = RELEASE / name
        if p.is_file():
            h = hashlib.sha256(p.read_bytes()).hexdigest()
            (RELEASE / f"{name}.sha256").write_text(f"{h}  {name}\n", encoding="utf-8", newline="\n")
            sums.append(f"{h}  {name}")
    if sums:
        (RELEASE / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")


def build_vp_ota(version: str, parts: list[tuple[str, int, int, int, Path]], out_path: Path) -> bytes:
    ver_bytes = version.encode("ascii")
    if len(ver_bytes) >= 32:
        raise SystemExit(f"ERROR: version string too long ({len(ver_bytes)} >= 32): {version!r}")
    header = struct.pack(VP_OTA_HDR_FMT, 0, 0, ver_bytes.ljust(32, b"\x00"))
    if len(header) != 40:
        raise SystemExit(f"ERROR: internal header length {len(header)} != 40")

    chunks = [header]
    for label, ptype, mtd_off, mtd_max, src_path in parts:
        if not src_path.is_file():
            raise SystemExit(f"ERROR: missing input image {src_path}")
        raw = src_path.read_bytes()
        padded = pad_eraseblock(raw, mtd_max, f"{label} ({src_path.name})")
        crc = zlib.crc32(padded) & 0xFFFFFFFF
        rec_hdr = struct.pack(VP_OTA_PART_FMT, ptype, mtd_off, len(padded), crc)
        chunks.append(rec_hdr)
        chunks.append(padded)
        print(
            f"  [PART] {label} type={ptype} flash_off=0x{mtd_off:06x} "
            f"raw={len(raw):9,} B -> padded={len(padded):9,} B "
            f"crc32=0x{crc:08x} ({src_path.name})"
        )

    blob = b"".join(chunks)
    if b"\r\n" in blob[-32:]:
        raise SystemExit("FATAL: last 32 bytes contain CRLF!")
    if b"Content-Transfer-Encoding: binary\r\n\r\n" in blob:
        raise SystemExit("FATAL: unexpected HTTP multipart header marker in archive!")
    if len(blob) % 4 != 0:
        raise SystemExit("FATAL: total VP_OTA length not 4-byte aligned!")
    if len(blob) > WEB_OTA_MAX_BYTES:
        raise SystemExit(f"ERROR: {out_path.name} ({len(blob):,} B) exceeds Web OTA budget ({WEB_OTA_MAX_BYTES:,} B)!")

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_bytes(blob)
    sha = hashlib.sha256(blob).hexdigest()
    (out_path.parent / f"{out_path.name}.sha256").write_text(f"{sha}  {out_path.name}\n", encoding="utf-8", newline="\n")
    print(f"  [OUT ] {out_path.name}: {len(blob):,} B ({len(blob)/1048576:.2f} MiB)  SHA-256={sha}")
    return blob


def verify_vp_ota(path: Path) -> None:
    """Exact mirror of stock tfUpgrade 0x40666c parser + SquashFS + Web OTA budget audit."""
    data = path.read_bytes()
    max_len = len(data)
    if b"Content-Transfer-Encoding: binary\r\n\r\n" in data:
        raise SystemExit("VERIFY FAIL: unexpected HTTP multipart prefix")
    if b"\r\n" in data[-32:]:
        raise SystemExit("VERIFY FAIL: trailing 32 bytes contain CRLF (tfUpgrade would truncate!)")
    if max_len < 56 or max_len > WEB_OTA_MAX_BYTES:
        raise SystemExit(f"VERIFY FAIL: invalid archive size {max_len} (must be 56..{WEB_OTA_MAX_BYTES})")

    r0, r1, ver_raw = struct.unpack_from(VP_OTA_HDR_FMT, data, 0)
    if r0 != 0 or r1 != 0:
        raise SystemExit(f"VERIFY FAIL: non-zero header reserved words r0=0x{r0:08x} r1=0x{r1:08x}")
    try:
        ver = ver_raw.split(b"\x00", 1)[0].decode("ascii")
    except UnicodeDecodeError as exc:
        raise SystemExit(f"VERIFY FAIL: non-ASCII version string in header: {exc}") from exc
    off = 40
    seen_types = []
    valid_types = {
        3: ("mtd2", 0x198000, 3136 * 1024),
        5: ("mtd3", 0x4A8000, 2976 * 1024),
        9: ("mtd4", 0x790000,  192 * 1024),
    }

    while off < max_len:
        if off + 16 > max_len:
            raise SystemExit(f"VERIFY FAIL: truncated section header at {off}")
        ptype, mtd_off, size, crc = struct.unpack_from(VP_OTA_PART_FMT, data, off)
        off += 16
        if ptype not in valid_types:
            raise SystemExit(f"VERIFY FAIL: disallowed/protected partition type={ptype} (only 3/5/9 allowed)")
        label, want_off, budget = valid_types[ptype]
        if mtd_off != want_off:
            raise SystemExit(f"VERIFY FAIL: {label} flash offset 0x{mtd_off:06x} != expected 0x{want_off:06x}")
        if size < ERASE_SIZE or size % 32768 != 0 or size > budget:
            raise SystemExit(f"VERIFY FAIL: {label} bad padded size {size}")
        if off + size > max_len:
            raise SystemExit(f"VERIFY FAIL: {label} payload overflows file ({off}+{size} > {max_len})")
        payload = data[off : off + size]
        calc = zlib.crc32(payload) & 0xFFFFFFFF
        if calc != crc:
            raise SystemExit(f"VERIFY FAIL: {label} CRC mismatch calc=0x{calc:08x} hdr=0x{crc:08x}")
        if payload[:4] != b"hsqs":
            raise SystemExit(f"VERIFY FAIL: {label} payload missing SquashFS hsqs magic")
        off += size
        seen_types.append(ptype)

    if off != max_len:
        raise SystemExit(f"VERIFY FAIL: trailing bytes ({off} != {max_len})")
    if seen_types != [3, 5, 9]:
        raise SystemExit(f"VERIFY FAIL: expected partition order [3, 5, 9], got {seen_types}")
    print(f"[PASS] Verified {path.name}: ver={ver!r}, parts={seen_types} (mtd2+mtd3+mtd4 only), size={max_len:,} B <= {WEB_OTA_MAX_BYTES:,} B, all offsets + CRC-32 + SquashFS + HeadLen/CRLF guards OK")


def main() -> int:
    ap = argparse.ArgumentParser(description="Pack open-t23-dual SquashFS images into stock tfUpgrade VP_OTA_*.bin")
    ap.add_argument("--restore-stock", action="store_true", help="Also pack VP_OTA_restore_stock.bin from extracted stock mtd2/mtd3/mtd4")
    ap.add_argument("--verify", type=Path, help="Verify an existing VP_OTA_*.bin file and exit")
    args = ap.parse_args()

    if args.verify:
        verify_vp_ota(args.verify)
        return 0

    written_vp = []
    open_out = RELEASE / "VP_OTA_open_t23_dual.bin"
    print("=== Packing MicroSD/Web-OTA VP_OTA_open_t23_dual.bin (mtd2 + mtd3 + mtd4; mtd0/mtd1/mtd5 UNTOUCHED) ===")
    open_parts = [(lbl, pt, off, mx, RELEASE / open_fn) for lbl, pt, off, mx, open_fn, _ in PART_SPECS]
    build_vp_ota("www.veepai.com-20.211.109.99", open_parts, open_out)
    verify_vp_ota(open_out)
    written_vp.append(open_out.name)

    if args.restore_stock:
        stock_out = RELEASE / "VP_OTA_restore_stock.bin"
        print("=== Packing MicroSD/Web-OTA VP_OTA_restore_stock.bin (stock mtd2 + mtd3 + mtd4 revert) ===")
        stock_parts = [(lbl, pt, off, mx, EXTRACTED_PARTS / stock_fn) for lbl, pt, off, mx, _, stock_fn in PART_SPECS]
        build_vp_ota("www.veepai.com-20.211.109.8", stock_parts, stock_out)
        verify_vp_ota(stock_out)
        written_vp.append(stock_out.name)

    refresh_release_sha256sums(written_vp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

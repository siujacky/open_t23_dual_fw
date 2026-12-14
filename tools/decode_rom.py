#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
decode_rom.py - Deterministic ROM splitter, SquashFS unpacker, and PCAM NVS /
U-Boot / uImage / sotfLimitParam decoder for the VStarcam / VeePai O-KAM QC6
(Ingenic T23N dual-lens, 8 MiB XMC XM25QH64C) SPI NOR flash dump.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib
from pathlib import Path

EXPECTED_ROM_SIZE = 8 * 1024 * 1024
EXPECTED_ROM_SHA256 = "ec8af6d960b32ebdd8d3766855ef43e778e2f65357aa18d9338d794b13b14a4c"

PARTITIONS = [
    ("mtd0", "boot",   0x000000, 0x040000, "bin"),   # 256 KiB
    ("mtd1", "kernel", 0x040000, 0x158000, "bin"),   # 1376 KiB
    ("mtd2", "root",   0x198000, 0x310000, "sqsh"),  # 3136 KiB
    ("mtd3", "system", 0x4A8000, 0x2E8000, "sqsh"),  # 2976 KiB
    ("mtd4", "www",    0x790000, 0x030000, "sqsh"),  # 192 KiB
    ("mtd5", "param",  0x7C0000, 0x040000, "bin"),   # 256 KiB
]

PCAM_MAGIC = b"PCAM"
PCAM_COPY_SIZE = 0x20000   # 128 KiB per copy (2 mirrored copies in 256 KiB mtd5)
PCAM_HEADER_CRC_OFF = 0x8FC
PCAM_DATA_START = 0x900
PCAM_MAX_SLOTS = (PCAM_HEADER_CRC_OFF - 12) // 16  # 143 slots


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def crc32_raw_ieee(data: bytes) -> int:
    """Reflected IEEE 802.3 CRC-32 with init=0x00000000 and xorout=0x00000000.
    Exact algorithm used by VeePai vp_nvs (PCAM container header & items).
    """
    crc = 0
    for b in data:
        crc ^= b
        for _ in range(8):
            if crc & 1:
                crc = (crc >> 1) ^ 0xEDB88320
            else:
                crc >>= 1
    return crc & 0xFFFFFFFF


def decode_uboot(boot: bytes) -> dict:
    spl_magic = boot[:16].hex()
    spl_ver_m = re.search(rb"U-Boot SPL [^\x00\r\n]+", boot)
    uboot_ver_m = re.search(rb"U-Boot 20\d\d\.[^\x00\r\n]+", boot)
    board_m = re.search(rb"Board: [^\x00\r\n]+", boot)
    tag_m = re.search(rb"T23N-[0-9A-Za-z_-]+===", boot)
    env_off = boot.find(b"bootargs=")
    env_vars: dict[str, str] = {}
    if env_off != -1:
        for entry in boot[env_off : env_off + 2048].split(b"\x00"):
            if not entry:
                continue
            if any(b < 0x20 or b > 0x7E for b in entry):
                break
            text = entry.decode("ascii")
            if "=" in text:
                k, v = text.split("=", 1)
                env_vars[k] = v
    return {
        "size": len(boot),
        "sha256": sha256_bytes(boot),
        "spl_header_hex": spl_magic,
        "spl_version": spl_ver_m.group(0).decode("ascii") if spl_ver_m else None,
        "uboot_version": uboot_ver_m.group(0).decode("ascii") if uboot_ver_m else None,
        "board_string": board_m.group(0).decode("ascii") if board_m else None,
        "vendor_tag": tag_m.group(0).decode("ascii") if tag_m else None,
        "default_env_offset": f"0x{env_off:06X}" if env_off != -1 else None,
        "default_env": env_vars,
        "saved_env_tail_nonzero_bytes": sum(1 for b in boot[0x3C000:] if b != 0x00),
    }


def decode_uimage(kernel: bytes) -> dict:
    magic, hcrc, ts, dsz, load, ep, dcrc, os_, arch, typ, comp = struct.unpack(
        ">IIIIIIIBBBB", kernel[:32]
    )
    name = kernel[32:64].split(b"\x00", 1)[0].decode("ascii", errors="replace")
    hchk = bytearray(kernel[:64])
    hchk[4:8] = b"\x00\x00\x00\x00"
    hcrc_ok = (zlib.crc32(hchk) & 0xFFFFFFFF) == hcrc
    payload = kernel[64 : 64 + dsz]
    dcrc_ok = (zlib.crc32(payload) & 0xFFFFFFFF) == dcrc
    return {
        "partition_size": len(kernel),
        "sha256": sha256_bytes(kernel),
        "magic": f"0x{magic:08X}",
        "name": name,
        "timestamp": ts,
        "data_size": dsz,
        "load_addr": f"0x{load:08X}",
        "entry_point": f"0x{ep:08X}",
        "os": os_,
        "arch": arch,
        "type": typ,
        "compression": comp,
        "header_crc32": f"0x{hcrc:08X}",
        "header_crc_ok": hcrc_ok,
        "data_crc32": f"0x{dcrc:08X}",
        "data_crc_ok": dcrc_ok,
    }


def decode_squashfs_super(sqsh: bytes) -> dict:
    magic = sqsh[:4]
    inodes, mtime, bsz, frags, comp, blks_log, flags, nids, maj, min_, root_ino, bytes_used = (
        struct.unpack("<IIIIHHHHHHQQ", sqsh[4:48])
    )
    comp_names = {1: "gzip", 2: "lzma", 3: "lzo", 4: "xz", 5: "lz4", 6: "zstd"}
    return {
        "magic": magic.decode("ascii", errors="replace"),
        "version": f"{maj}.{min_}",
        "compression": comp_names.get(comp, f"unknown({comp})"),
        "block_size": bsz,
        "inodes": inodes,
        "mtime": mtime,
        "bytes_used": bytes_used,
        "partition_size": len(sqsh),
        "free_bytes": len(sqsh) - bytes_used,
        "sha256": sha256_bytes(sqsh),
    }


def decode_app_param_struct(val: bytes, redact: bool = False) -> dict:
    """Extract structured header and readable strings from the 18,848-byte app_param struct."""
    u0, u1, u2 = struct.unpack_from("<III", val, 0)
    # Extract offset->string map of printable ASCII runs >= 3 chars
    fields = []
    for m in re.finditer(rb"[\x20-\x7e]{3,}", val):
        s = m.group(0).decode("ascii", errors="replace")
        off = m.start()
        if redact:
            # Redact MACs and device-specific identifiers if present
            if re.fullmatch(r"[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}", s):
                s = "XX:XX:XX:XX:XX:XX"
        fields.append({"offset": f"0x{off:04X}", "value": s})
    return {
        "size": len(val),
        "header_words": [f"0x{u0:08X}", f"0x{u1:08X}", f"0x{u2:08X}"],
        "timestamp_u2": u2,
        "ascii_fields": fields,
    }


def decode_pcam_copy(copy_bytes: bytes, copy_name: str, base_rom_off: int, redact: bool = False) -> dict:
    magic, total_size, use_size = struct.unpack_from("<4sII", copy_bytes, 0)
    if magic != PCAM_MAGIC:
        raise ValueError(f"{copy_name}: bad magic {magic!r}")
    stored_hdr_crc = struct.unpack_from("<I", copy_bytes, PCAM_HEADER_CRC_OFF)[0]
    calc_hdr_crc = crc32_raw_ieee(copy_bytes[:PCAM_HEADER_CRC_OFF])

    items = []
    pos = 12
    slot = 0
    while pos + 16 <= PCAM_HEADER_CRC_OFF:
        off_a, off_b, length, stored_crc = struct.unpack_from("<IIII", copy_bytes, pos)
        if off_a == 0 and length == 0:
            break
        blob = copy_bytes[off_a : off_a + length]
        calc_crc = crc32_raw_ieee(blob)
        nul = blob.find(b"\x00")
        key = blob[:nul].decode("ascii", errors="replace") if nul != -1 else ""
        val = blob[nul + 1 :] if nul != -1 else blob

        decoded_val: object
        if key in ("fac_hw_config", "fac_order_config"):
            decoded_val = json.loads(val.rstrip(b"\x00").decode("utf-8"))
        elif key in ("vp_version", "VP_DEV_ID", "VP_DEV_KEY"):
            text = val.rstrip(b"\x00").decode("ascii", errors="replace")
            if redact and key in ("VP_DEV_ID", "VP_DEV_KEY"):
                text = f"<REDACTED_{key}_LEN_{len(text)}>"
            decoded_val = text
        elif key == "AIC8800_BLE_MAC" and len(val) == 6:
            mac_le = ":".join(f"{b:02x}" for b in reversed(val))
            mac_raw = ":".join(f"{b:02x}" for b in val)
            decoded_val = (
                {"mac_reversed": "XX:XX:XX:XX:XX:XX", "raw_hex": "REDACTED"}
                if redact
                else {"mac_reversed": mac_le, "mac_raw_order": mac_raw, "raw_hex": val.hex()}
            )
        elif key in ("LPC-CFG", "PIR-CFG"):
            words = list(struct.unpack(f"<{len(val)//4}I", val[: (len(val) // 4) * 4]))
            decoded_val = {"len": len(val), "u32_words": words, "hex": val.hex()}
        elif key in ("app_param", "app_param_back"):
            decoded_val = decode_app_param_struct(val, redact=redact)
        else:
            decoded_val = {
                "len": len(val),
                "head_hex": val[:64].hex(),
                "sha256": sha256_bytes(val),
            }

        items.append(
            {
                "slot": slot,
                "key": key,
                "offset_primary": f"0x{off_a:05X}",
                "offset_backup": f"0x{off_b:05X}",
                "rom_offset": f"0x{base_rom_off + off_a:06X}",
                "length": length,
                "value_length": len(val),
                "stored_crc32": f"0x{stored_crc:08X}",
                "calc_crc32": f"0x{calc_crc:08X}",
                "crc_ok": stored_crc == calc_crc,
                "value": decoded_val,
            }
        )
        pos += 16
        slot += 1

    return {
        "copy": copy_name,
        "rom_offset": f"0x{base_rom_off:06X}",
        "magic": magic.decode("ascii"),
        "total_size": total_size,
        "use_size": use_size,
        "header_crc_offset": f"0x{PCAM_HEADER_CRC_OFF:04X}",
        "stored_header_crc32": f"0x{stored_hdr_crc:08X}",
        "calc_header_crc32": f"0x{calc_hdr_crc:08X}",
        "header_crc_ok": stored_hdr_crc == calc_hdr_crc,
        "item_count": len(items),
        "all_item_crcs_ok": all(it["crc_ok"] for it in items),
        "items": items,
    }


def decode_sotf_limit(path: Path) -> dict:
    raw = path.read_bytes()
    words = list(struct.unpack("<8I", raw[:32]))
    return {
        "size": len(raw),
        "raw_hex": raw.hex(),
        "u32_words": words,
        "interpreted": {
            "word0_max_level_or_offset": words[0],
            "word1_max_vert_or_limit": words[1],
            "word2_stop_param": words[2],
            "reserved_words": words[3:],
        },
    }


def unsquash_partition(sqsh_path: Path, out_dir: Path) -> None:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    if shutil.which("unsquashfs"):
        subprocess.run(["unsquashfs", "-q", "-no-xattrs", "-d", str(out_dir), str(sqsh_path)], check=True)
        return
    # Windows host fallback via WSL Ubuntu-24.04
    def to_wsl(p: Path) -> str:
        s = str(p.resolve())
        drive = s[0].lower()
        rest = s[2:].replace("\\", "/")
        return f"/mnt/{drive}{rest}"

    subprocess.run(
        [
            "wsl",
            "-d",
            "Ubuntu-24.04",
            "--",
            "unsquashfs",
            "-q",
            "-no-xattrs",
            "-d",
            to_wsl(out_dir),
            to_wsl(sqsh_path),
        ],
        check=True,
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Decode & unpack VStarcam/VeePai O-KAM QC6 (T23N) 8 MiB ROM")
    ap.add_argument(
        "--rom",
        default=str(Path(__file__).resolve().parent.parent / "cctv_dual_xm25qh64c_t48_rom.bin"),
        help="Path to 8 MiB ROM dump",
    )
    ap.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent.parent / "extracted"),
        help="Output extraction directory",
    )
    ap.add_argument("--verify", action="store_true", help="Verify existing extracted partitions & CRCs")
    args = ap.parse_args()

    rom_path = Path(args.rom).resolve()
    out_root = Path(args.out).resolve()
    parts_dir = out_root / "partitions"

    rom = rom_path.read_bytes()
    rom_sha = sha256_bytes(rom)
    if len(rom) != EXPECTED_ROM_SIZE:
        raise SystemExit(f"ERROR: ROM size {len(rom)} != expected {EXPECTED_ROM_SIZE}")

    print(f"[ROM] {rom_path.name}: {len(rom):,} bytes  SHA-256={rom_sha}")
    if rom_sha != EXPECTED_ROM_SHA256:
        print(f"  WARNING: SHA-256 differs from baseline ({EXPECTED_ROM_SHA256})")

    parts_dir.mkdir(parents=True, exist_ok=True)
    part_manifest = []
    part_blobs: dict[str, bytes] = {}
    for mtd, name, off, sz, ext in PARTITIONS:
        blob = rom[off : off + sz]
        part_blobs[mtd] = blob
        pfile = parts_dir / f"{mtd}_{name}.{ext}"
        if args.verify:
            if not pfile.exists() or pfile.read_bytes() != blob:
                raise SystemExit(f"VERIFY FAIL: {pfile} missing or mismatched")
        else:
            pfile.write_bytes(blob)
        entry = {
            "mtd": mtd,
            "name": name,
            "offset": f"0x{off:06X}",
            "size": sz,
            "size_kib": sz // 1024,
            "file": f"partitions/{pfile.name}",
            "sha256": sha256_bytes(blob),
        }
        if ext == "sqsh":
            entry["squashfs"] = decode_squashfs_super(blob)
        part_manifest.append(entry)
        print(f"  [{mtd}] {name:8s} @ 0x{off:06X} ({sz // 1024:4d} KiB) SHA-256={entry['sha256'][:16]}...")

    # Unpack SquashFS partitions unless --verify only
    for mtd, name in (("mtd2", "root"), ("mtd3", "system"), ("mtd4", "www")):
        sqsh_file = parts_dir / f"{mtd}_{name}.sqsh"
        dest_dir = out_root / name
        if args.verify:
            if not dest_dir.is_dir():
                raise SystemExit(f"VERIFY FAIL: extracted directory {dest_dir} missing")
        else:
            unsquash_partition(sqsh_file, dest_dir)
            print(f"  [UNPACK] {sqsh_file.name} -> {dest_dir}")

    # Decode boot, kernel, param, sotfLimitParam
    boot_info = decode_uboot(part_blobs["mtd0"])
    kernel_info = decode_uimage(part_blobs["mtd1"])
    if not (kernel_info["header_crc_ok"] and kernel_info["data_crc_ok"]):
        raise SystemExit("ERROR: uImage CRC32 check failed!")

    param_raw = part_blobs["mtd5"]
    copy_a = param_raw[:PCAM_COPY_SIZE]
    copy_b = param_raw[PCAM_COPY_SIZE : 2 * PCAM_COPY_SIZE]
    copies_identical = copy_a == copy_b

    param_full = {
        "partition_offset": "0x7C0000",
        "partition_size": len(param_raw),
        "copies_identical": copies_identical,
        "crc_algorithm": "CRC-32/IEEE-raw (poly=0xEDB88320 reflected, init=0x00000000, xorout=0x00000000)",
        "primary": decode_pcam_copy(copy_a, "primary", 0x7C0000, redact=False),
        "mirror": decode_pcam_copy(copy_b, "mirror", 0x7E0000, redact=False),
    }
    param_redacted = {
        "partition_offset": "0x7C0000",
        "partition_size": len(param_raw),
        "copies_identical": copies_identical,
        "crc_algorithm": param_full["crc_algorithm"],
        "primary": decode_pcam_copy(copy_a, "primary", 0x7C0000, redact=True),
        "mirror": decode_pcam_copy(copy_b, "mirror", 0x7E0000, redact=True),
    }

    if not (
        param_full["primary"]["header_crc_ok"]
        and param_full["primary"]["all_item_crcs_ok"]
        and param_full["mirror"]["header_crc_ok"]
        and param_full["mirror"]["all_item_crcs_ok"]
    ):
        raise SystemExit("ERROR: PCAM NVS CRC32 validation failed!")

    sotf_path = out_root / "www" / "sotfLimitParam.ini"
    sotf_info = decode_sotf_limit(sotf_path) if sotf_path.exists() else None

    manifest = {
        "rom_file": rom_path.name,
        "rom_size": len(rom),
        "rom_sha256": rom_sha,
        "partitions": part_manifest,
        "uboot": boot_info,
        "kernel_uimage": kernel_info,
        "sotf_limit_param": sotf_info,
        "pcam_summary": {
            "copies_identical": copies_identical,
            "primary_header_crc_ok": param_full["primary"]["header_crc_ok"],
            "primary_all_item_crcs_ok": param_full["primary"]["all_item_crcs_ok"],
            "item_keys": [it["key"] for it in param_full["primary"]["items"]],
        },
    }

    if not args.verify:
        (out_root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        (out_root / "param_decoded_full.json").write_text(
            json.dumps(param_full, indent=2) + "\n", encoding="utf-8"
        )
        (out_root / "param_decoded_redacted.json").write_text(
            json.dumps(param_redacted, indent=2) + "\n", encoding="utf-8"
        )

    print(
        f"[OK] uImage CRC32 OK | PCAM primary+mirror ({param_full['primary']['item_count']} items) "
        f"ALL CRCs OK | copies_identical={copies_identical}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

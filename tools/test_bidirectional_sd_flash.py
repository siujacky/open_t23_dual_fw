#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Bidirectional Live QEMU MIPS32 E2E Verification (immune to `python3 -O`):
  1. Unpacked open mtd2 /usr/sbin/t23-ota --sd-boot with Reset button released -> skips 100%
  2. Unpacked open mtd2 /usr/sbin/t23-ota --sd-boot flashing VP_OTA_open_t23_dual.bin
  3. Unpacked open mtd2 /usr/sbin/t23-ota --sd-boot flashing VP_OTA_restore_stock.bin (stock revert)
  4. pack_vp_ota.py --verify parser/CRC/HeadLen/CRLF check on both VP_OTA archives
  5. Negative tamper tests: bad .sha256 sidecar, bad CRC-32 payload bitflip, unknown CLI flag (0 flash bytes touched)
  6. Packed cctv-ota status & real `cctv-ota flash ... --dry-run` (file + stdin + bad SHA) via packed BusyBox ash
"""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import shlex
import shutil
import subprocess
import sys
import tempfile

REPO = pathlib.Path(__file__).resolve().parent.parent
WORKSPACE = REPO.parent
EXT = pathlib.Path(os.environ.get("EXTRACTED_DIR", str(WORKSPACE / "extracted")))
REL = REPO / "release"


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(msg)


def main() -> int:
    ota_open = REL / "VP_OTA_open_t23_dual.bin"
    ota_stock = REL / "VP_OTA_restore_stock.bin"
    for p in (ota_open, ota_stock):
        check(p.is_file(), f"ERROR: missing {p} (run pack_vp_ota.py --restore-stock first)")

    with tempfile.TemporaryDirectory(prefix="qemu_bidir_sd_") as td:
        root = pathlib.Path(td)

        sq = root / "open_mtd2"
        subprocess.run(
            ["unsquashfs", "-q", "-no-xattrs", "-d", str(sq), str(REL / "mtd2_root_open.sqsh")],
            check=True,
        )
        t23_ota = sq / "usr/sbin/t23-ota"
        bb = sq / "bin/busybox"
        cctv_ota = sq / "usr/sbin/cctv-ota"
        rcs_txt = (sq / "etc/init.d/rcS").read_text(encoding="utf-8")
        check(t23_ota.is_file() and not t23_ota.is_symlink(), "t23-ota must be a real binary in mtd2!")
        check("/usr/sbin/t23-ota --sd-boot" in rcs_txt, "rcS missing /usr/sbin/t23-ota --sd-boot")
        check(rcs_txt.index("/usr/sbin/t23-ota --sd-boot") < rcs_txt.index("mtdblock3"),
              "t23-ota --sd-boot must run BEFORE mounting mtdblock3!")
        print(f"[PASS] Layout check: /usr/sbin/t23-ota ({t23_ota.stat().st_size:,} B) resides directly in mtd2 & runs BEFORE mounting mtd3/mtd4")

        # Test 1: Reset NOT held -> zero bytes touched
        sd1 = root / "sd_open"
        sd1.mkdir()
        shutil.copy2(ota_open, sd1 / ota_open.name)
        shutil.copy2(REL / (ota_open.name + ".sha256"), sd1 / (ota_open.name + ".sha256"))
        btn_up = root / "btn_up"
        btn_up.write_text("1\n", encoding="utf-8")
        btn_dn = root / "btn_dn"
        btn_dn.write_text("0\n", encoding="utf-8")

        m2, m3, m4 = root / "m2", root / "m3", root / "m4"
        for m in (m2, m3, m4):
            m.write_bytes(b"UNCHANGED")
        env = os.environ.copy()
        env.update(
            {
                "T23_RST_BTN_PATH": str(btn_up),
                "T23_SD_DIR": str(sd1),
                "T23_NO_REBOOT": "1",
                "T23_MTD2_DEV": str(m2),
                "T23_MTD3_DEV": str(m3),
                "T23_MTD4_DEV": str(m4),
            }
        )
        subprocess.run(["qemu-mipsel-static", str(t23_ota), "--sd-boot"], env=env, check=True)
        for m in (m2, m3, m4):
            check(m.read_bytes() == b"UNCHANGED", "Test 1 FAIL: flash modified when Reset released")
        print("[PASS] Test 1 (Open -> Normal Boot): Reset released skips SD completely, touches 0 bytes")

        # Test 2: Open -> Open future SD upgrade (Reset HELD)
        env["T23_RST_BTN_PATH"] = str(btn_dn)
        out1 = subprocess.check_output(["qemu-mipsel-static", str(t23_ota), "--sd-boot"], env=env, text=True)
        j1 = json.loads(out1)
        check(bool(j1.get("ok") and j1.get("sidecar_verified") and j1.get("flashed") == 3 and j1.get("verified")),
              f"Test 2 FAIL: {j1}")
        for m, fn in ((m2, "mtd2_root_open.sqsh"), (m3, "mtd3_system_open.sqsh"), (m4, "mtd4_www_open.sqsh")):
            want = (REL / fn).read_bytes()
            got = m.read_bytes()
            check(got[: len(want)] == want and set(got[len(want) :]) <= {0xFF}, f"Test 2 FAIL: {fn} mismatch!")
        print("[PASS] Test 2 (Open -> Open SD Upgrade): t23-ota --sd-boot verified .sha256 + CRC-32 + hsqs and flashed byte-exact mtd4->mtd3->mtd2")

        # Test 3: Open -> Stock SD revert (Reset HELD)
        sd2 = root / "sd_stock"
        sd2.mkdir()
        shutil.copy2(ota_stock, sd2 / ota_stock.name)
        shutil.copy2(REL / (ota_stock.name + ".sha256"), sd2 / (ota_stock.name + ".sha256"))
        env["T23_SD_DIR"] = str(sd2)
        out2 = subprocess.check_output(["qemu-mipsel-static", str(t23_ota), "--sd-boot"], env=env, text=True)
        j2 = json.loads(out2)
        check(bool(j2.get("ok") and j2.get("sidecar_verified") and j2.get("flashed") == 3 and j2.get("verified")),
              f"Test 3 FAIL: {j2}")
        for m, fn in ((m2, "mtd2_root.sqsh"), (m3, "mtd3_system.sqsh"), (m4, "mtd4_www.sqsh")):
            want = (EXT / "partitions" / fn).read_bytes()
            got = m.read_bytes()
            check(got[: len(want)] == want and set(got[len(want) :]) <= {0xFF}, f"Test 3 FAIL: stock {fn} mismatch!")
        print("[PASS] Test 3 (Open -> Stock SD Revert): t23-ota --sd-boot restored byte-exact stock mtd2/mtd3/mtd4")

        # Test 4: Verify pack_vp_ota --verify (exact mirror of stock tfUpgrade parser)
        for ota in (ota_open, ota_stock):
            subprocess.run([sys.executable, "-B", str(REPO / "tools" / "pack_vp_ota.py"), "--verify", str(ota)], check=True)
        print("[PASS] Test 4 (Stock -> Open Format/CRC/HeadLen/CRLF Guard): both VP_OTA archives verified 100%")

        # Test 5: Negative tamper & CLI rejection tests (zero flash bytes touched!)
        for m in (m2, m3, m4):
            m.write_bytes(b"SENTINEL")
        # 5a: Tampered .sha256 sidecar
        sd_bad_sha = root / "sd_bad_sha"
        sd_bad_sha.mkdir()
        shutil.copy2(ota_open, sd_bad_sha / ota_open.name)
        (sd_bad_sha / (ota_open.name + ".sha256")).write_text("0" * 64 + f"  {ota_open.name}\n", encoding="utf-8")
        env["T23_SD_DIR"] = str(sd_bad_sha)
        r_sha = subprocess.run(["qemu-mipsel-static", str(t23_ota), "--sd-boot"], env=env, capture_output=True)
        check(r_sha.returncode != 0, "Test 5a FAIL: bad .sha256 sidecar accepted!")
        for m in (m2, m3, m4):
            check(m.read_bytes() == b"SENTINEL", "Test 5a FAIL: flash touched on bad .sha256!")

        # 5b: Bit-flipped payload with matching .sha256 (must be caught by per-partition CRC-32!)
        sd_bad_crc = root / "sd_bad_crc"
        sd_bad_crc.mkdir()
        corrupted = bytearray(ota_open.read_bytes())
        corrupted[120] ^= 0xFF
        bad_path = sd_bad_crc / ota_open.name
        bad_path.write_bytes(bytes(corrupted))
        bad_sha = hashlib.sha256(corrupted).hexdigest()
        (sd_bad_crc / (ota_open.name + ".sha256")).write_text(f"{bad_sha}  {ota_open.name}\n", encoding="utf-8")
        env["T23_SD_DIR"] = str(sd_bad_crc)
        r_crc = subprocess.run(["qemu-mipsel-static", str(t23_ota), "--sd-boot"], env=env, capture_output=True)
        check(r_crc.returncode != 0, "Test 5b FAIL: CRC-32 corrupted payload accepted!")
        for m in (m2, m3, m4):
            check(m.read_bytes() == b"SENTINEL", "Test 5b FAIL: flash touched on CRC-32 corruption!")

        # 5c: Unknown CLI flag must exit 2
        r_cli = subprocess.run(["qemu-mipsel-static", str(t23_ota), "--bogus-flag"], env=env, capture_output=True)
        check(r_cli.returncode == 2, f"Test 5c FAIL: expected exit 2 on unknown flag, got {r_cli.returncode}")
        print("[PASS] Test 5 (Negative Tamper & CLI Rejection): bad .sha256, CRC-32 bitflip, and unknown flag rejected with 0 bytes touched")

        # Test 6: Packed cctv-ota status + REAL `cctv-ota flash ... --dry-run` (file, stdin+SHA, bad SHA, empty --sha256)
        st_raw = subprocess.check_output(["qemu-mipsel-static", str(bb), "ash", str(cctv_ota), "status"], text=True)
        st_j = json.loads(st_raw)
        check(
            st_j.get("ok") is True and st_j.get("ota_mode") == "vp-ota" and st_j.get("max_ota_bytes") == 6600000,
            f"Test 6 FAIL: bad status JSON {st_j}",
        )
        r_bad_opt = subprocess.run(["qemu-mipsel-static", str(bb), "ash", str(cctv_ota), "flash", "-", "--sha256"], capture_output=True)
        check(r_bad_opt.returncode != 0, "Test 6 FAIL: cctv-ota accepted empty --sha256")

        # Build host wrapper invoking qemu-mipsel-static on packed t23-ota so cctv-ota runs end-to-end
        ota_wrap = root / "run_t23_ota.sh"
        ota_wrap.write_text(f"#!/bin/sh\nexec qemu-mipsel-static {shlex.quote(str(t23_ota))} \"$@\"\n", encoding="utf-8")
        os.chmod(ota_wrap, 0o755)
        stage_root = root / "ota_stage"
        stage_root.mkdir()
        wrap_env = os.environ.copy()
        wrap_env["T23_OTA_BIN"] = str(ota_wrap)
        wrap_env["T23_STAGE_ROOT"] = str(stage_root)
        wrap_env["T23_LOCK_DIR"] = str(stage_root / "t23_wrap.lock")

        # 6a: file-based dry-run through real cctv-ota script
        open_sha = hashlib.sha256(ota_open.read_bytes()).hexdigest()
        dry_file = subprocess.check_output(
            ["qemu-mipsel-static", str(bb), "ash", str(cctv_ota), "flash", str(ota_open), "--sha256", open_sha, "--dry-run"],
            env=wrap_env, text=True,
        )
        dry_fj = json.loads(dry_file)
        check(dry_fj.get("ok") is True and dry_fj.get("mode") == "vp-ota-dry-run", f"Test 6a FAIL: {dry_fj}")

        # 6b: stdin-based (`-`) dry-run through real cctv-ota script (same path onvifd uses!)
        r_stdin = subprocess.run(
            ["qemu-mipsel-static", str(bb), "ash", str(cctv_ota), "flash", "-", "--sha256", open_sha, "--dry-run"],
            input=ota_open.read_bytes(), env=wrap_env, capture_output=True, check=True,
        )
        dry_sj = json.loads(r_stdin.stdout.decode("utf-8"))
        check(dry_sj.get("ok") is True and dry_sj.get("mode") == "vp-ota-dry-run", f"Test 6b FAIL: {dry_sj}")

        # 6c: bad SHA-256 through real cctv-ota script must return non-zero + valid JSON error & clean up lock/stage
        r_bsha = subprocess.run(
            ["qemu-mipsel-static", str(bb), "ash", str(cctv_ota), "flash", str(ota_open), "--sha256", "0" * 64, "--dry-run"],
            env=wrap_env, capture_output=True,
        )
        check(r_bsha.returncode != 0, "Test 6c FAIL: cctv-ota accepted wrong --sha256")
        bsha_j = json.loads(r_bsha.stdout.decode("utf-8"))
        check(bsha_j.get("ok") is False and bool(bsha_j.get("error")), f"Test 6c FAIL: bad JSON error {bsha_j}")
        check(not (stage_root / "t23_wrap.lock").exists(), "Test 6c FAIL: lock dir leaked after error!")
        print("[PASS] Test 6 (cctv-ota E2E via BusyBox ash): status JSON, file/stdin dry-run, real SHA error JSON & lock cleanup verified")

    print("\n=== ALL 6 BIDIRECTIONAL MICROSD & OTA TESTS PASSED 100% ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

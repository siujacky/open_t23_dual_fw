#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
verify_open_fw.py - 10-Gate Automated Verification Suite for open-t23-dual.
Immune to `python3 -O` (uses explicit check() instead of assert).

Gates:
  1. Full 8 MiB ROM size, partition slices, open-uboot ROM, VP_OTA + .sha256 sidecars, SHA256SUMS.txt & budgets
  2. Immutable stock regions (mtd0 boot, mtd1 kernel, mtd5 param) match stock 100% byte-for-byte
  3. Zero forbidden vendor userland binaries, proprietary tx-isp-t23_double.ko, certs, private keys, or BLE GATT server
  4. Zero forbidden VeePai / Eye4 / proxy / China cloud call-home indicators in all open binaries & scripts
  5. Hardening, file/dir modes (no go+w, /root & /mnt/persist/cctv 0700), symlinks, all #!/bin/sh ash -n, voice SHA-256s & /etc/fw_sha256
  6. ABI audit: every userland executable in mtd2/mtd3 is a stripped static MIPS32 ELF (and *.ko verified as ET_REL)
  7. Live qemu-mipsel-static packed mtd3/bin/onvifd HTTP E2E test (REST, PTZ, HW, Events, OTA, /docs, /openapi.json, negative guards)
  8. Safe dry-run validation of tools/t48_write_t23_dual.py
  9. Lu-Fi/open-tx-isp audit: exact vermagic, GPL license, dual-lens mipi_switch_gpio & mipi_active_lens, 0 missing sensor ABI exports
 10. Lu-Fi/openimp audit: native Helix static musl binaries (0 OEM libimp.so), NOTICE/WEBRTC_LICENSE bundled, live QEMU VFR1 ring E2E
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKSPACE = REPO.parent
STOCK_ROM = Path(os.environ.get("STOCK_ROM", str(WORKSPACE / "cctv_dual_xm25qh64c_t48_rom.bin")))
EXTRACTED = Path(os.environ.get("EXTRACTED_DIR", str(WORKSPACE / "extracted")))
RELEASE = REPO / "release"

FORBIDDEN_FILENAMES = {
    "vp_project", "tunnel", "systemcall", "auto_ota", "tfUpgrade", "vp_update",
    "filetransmit", "lbh_server", "rtspkey.key", "rtspserv.crt", "rtspca.crt",
    "aic_btusb.ko", "ble_userconfig.json", "libOnvif.so", "libwolfssl.so.19.0.0",
    "tx-isp-t23_double.ko", "libimp.so", "openimp-t23-helixd",
    "telnetd", "httpd", "tftpd", "ftpd", "inetd", "dnsd", "nc", "netcat",
    "wget", "getty", "login", "su", "sshd", "mkfs.exfat", "rz", "sz",
    "rtsp_server", "p2p", "ppcs", "tutk", "tuya",
}
FORBIDDEN_RELPATHS = {
    "bin/passwd", "sbin/passwd", "usr/bin/passwd", "usr/sbin/passwd",
}
FORBIDDEN_IOCS = [
    b"proxy-cgi.eye4.cn",
    b"api4.eye4.cn",
    b"eye4.cn",
    b"eye4cloud.com",
    b"vstarcam2017",
    b"ipcamera.vip",
    b"47.97.111.198",
    b"47.98.176.72",
    b"47.98.242.132",
    b"114.114.114.114",
    b"bJ/JmB/i0t2Ys",
]
RUNTIME_PREFIXES = ("/tmp/", "/run/", "/var/", "/proc/", "/sys/", "/dev/")


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(msg)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def is_elf_relocatable(raw: bytes) -> bool:
    if len(raw) < 20 or raw[:4] != b"\x7fELF":
        return False
    # ELF32 LSB (ei_class=1, ei_data=1) and e_type == ET_REL (1)
    if raw[4] != 1 or raw[5] != 1:
        return False
    e_type = struct.unpack_from("<H", raw, 16)[0]
    return e_type == 1


def verify_merged_symlink(link: Path, part_root: Path, mount_prefix: str,
                          mtd2: Path, mtd3: Path, mtd4: Path) -> None:
    target = os.readlink(link)
    if target.startswith("/"):
        abs_t = os.path.normpath(target)
    else:
        rel_dir = (Path(mount_prefix) / link.relative_to(part_root).parent).as_posix()
        abs_t = os.path.normpath(os.path.join(rel_dir, target))
    if any(abs_t.startswith(px) or abs_t == px.rstrip("/") for px in RUNTIME_PREFIXES):
        return
    if abs_t.startswith("/system/system/"):
        cand = mtd3 / abs_t[len("/system/system/"):]
    elif abs_t == "/system/system":
        cand = mtd3
    elif abs_t.startswith("/system/www/"):
        cand = mtd4 / abs_t[len("/system/www/"):]
    elif abs_t == "/system/www":
        cand = mtd4
    else:
        cand = mtd2 / abs_t.lstrip("/")
    if not (cand.exists() or cand.is_symlink()):
        raise SystemExit(f"Gate 5 FAIL: broken symlink {link} -> {target} (resolved {abs_t})")


def main() -> int:
    check(STOCK_ROM.is_file(), f"Gate 1 FAIL: stock ROM missing at {STOCK_ROM}")
    stock = STOCK_ROM.read_bytes()
    full_path = RELEASE / "t23_dual_open_8mb_full.bin"
    check(full_path.is_file(), f"Gate 1 FAIL: full ROM missing at {full_path}")
    full = full_path.read_bytes()

    # Gate 1: Exact 8 MiB, partition slices, openuboot ROM, VP_OTA + .sha256 sidecars, and SHA256SUMS.txt
    check(len(full) == 8 * 1024 * 1024, f"Gate 1 FAIL: full ROM size {len(full)}")
    slices = [
        ("mtd2_root_open.sqsh",   0x198000, 3136 * 1024),
        ("mtd3_system_open.sqsh", 0x4A8000, 2976 * 1024),
        ("mtd4_www_open.sqsh",    0x790000,  192 * 1024),
    ]
    for name, off, budget in slices:
        p = RELEASE / name
        check(p.is_file(), f"Gate 1 FAIL: missing {name}")
        raw = p.read_bytes()
        check(96 < len(raw) <= budget, f"Gate 1 FAIL: {name} size {len(raw)}")
        check(raw[:4] == b"hsqs", f"Gate 1 FAIL: {name} bad SquashFS magic")
        reg = full[off : off + budget]
        check(reg[:len(raw)] == raw and set(reg[len(raw):]) <= {0xFF}, f"Gate 1 FAIL: {name} slice mismatch in full ROM")

    # Validate optional open Thingino U-Boot full ROM + standalone mtd0 if built
    openub_full = RELEASE / "t23_dual_open_8mb_full_openuboot.bin"
    openub_mtd0 = RELEASE / "mtd0_boot_openuboot.bin"
    if openub_full.is_file() or openub_mtd0.is_file():
        check(openub_full.is_file() and openub_mtd0.is_file(), "Gate 1 FAIL: openuboot full ROM and mtd0 must both exist")
        ub_rom = openub_full.read_bytes()
        ub_m0 = openub_mtd0.read_bytes()
        check(len(ub_rom) == 8 * 1024 * 1024 and len(ub_m0) == 256 * 1024, "Gate 1 FAIL: openuboot size mismatch")
        check(ub_rom[:0x40000] == ub_m0, "Gate 1 FAIL: openuboot mtd0 slice mismatch")
        check(ub_rom[:9] == bytes.fromhex("060504030255aa55aa"), "Gate 1 FAIL: openuboot SPL magic bad")
        env = ub_rom[0x30000:0x38000]
        check(struct.unpack_from("<I", env, 0)[0] == (zlib.crc32(env[4:]) & 0xFFFFFFFF), "Gate 1 FAIL: openuboot env CRC")
        check(b"autoupdate" not in env and b"autoupdate" not in ub_rom[:0x30000] and b"sdupdate" not in ub_rom[:0x30000],
              "Gate 1 FAIL: unauthenticated SD autoupdate/sdupdate present in openuboot")
        check(b"disable_sd=true" in env and b"panic_timeout=10" in env,
              "Gate 1 FAIL: openuboot missing disable_sd=true or panic_timeout=10")
        check(ub_rom[0x040000:0x198000] == stock[0x040000:0x198000], "Gate 1 FAIL: openuboot mtd1 kernel modified")
        check(ub_rom[0x7C0000:0x800000] == stock[0x7C0000:0x800000], "Gate 1 FAIL: openuboot mtd5 param modified")
        check(ub_rom[0x198000:0x7C0000] == full[0x198000:0x7C0000], "Gate 1 FAIL: openuboot mtd2-4 mismatch")

    # Verify VP_OTA_*.bin + .sha256 sidecars
    for vp_name in ("VP_OTA_open_t23_dual.bin", "VP_OTA_restore_stock.bin"):
        vp_p = RELEASE / vp_name
        vp_s = RELEASE / f"{vp_name}.sha256"
        check(vp_p.is_file() and vp_s.is_file(), f"Gate 1 FAIL: missing {vp_name} or .sha256 sidecar")
        side_h = vp_s.read_text(encoding="utf-8").strip().split()[0].lower()
        check(side_h == sha256_file(vp_p), f"Gate 1 FAIL: sidecar SHA-256 mismatch for {vp_name}")

    sums_file = RELEASE / "SHA256SUMS.txt"
    check(sums_file.is_file(), "Gate 1 FAIL: release/SHA256SUMS.txt missing")
    checked_sums = 0
    listed_names = set()
    for line in sums_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        want_h, fname = line.split(None, 1)
        fname = fname.strip()
        fp = RELEASE / fname
        check(fp.is_file(), f"Gate 1 FAIL: SHA256SUMS.txt lists missing {fname}")
        got_h = sha256_file(fp)
        check(got_h == want_h, f"Gate 1 FAIL: SHA-256 mismatch for {fname}")
        listed_names.add(fname)
        checked_sums += 1
    check(checked_sums >= 6 and "VP_OTA_open_t23_dual.bin" in listed_names,
          f"Gate 1 FAIL: incomplete SHA256SUMS.txt ({checked_sums} entries)")
    print(f"[PASS] Gate 1: Exact 8 MiB ROM slices, budgets, openuboot, VP_OTA sidecars & {checked_sums} SHA256SUMS.txt entries verified")

    # Gate 2: Immutable mtd0/mtd1/mtd5 byte-exact match
    check(full[0x000000:0x040000] == stock[0x000000:0x040000], "Gate 2 FAIL: mtd0 boot modified!")
    check(full[0x040000:0x198000] == stock[0x040000:0x198000], "Gate 2 FAIL: mtd1 kernel modified!")
    check(full[0x7C0000:0x800000] == stock[0x7C0000:0x800000], "Gate 2 FAIL: mtd5 param modified!")
    print("[PASS] Gate 2: Stock mtd0 (boot), mtd1 (kernel), and mtd5 (param) preserved 100% byte-for-byte")

    # Unpack mtd2/mtd3/mtd4 to inspect Gates 3..10
    with tempfile.TemporaryDirectory(prefix="t23_verify_") as td:
        tmp = Path(td)
        for part in ("mtd2_root_open.sqsh", "mtd3_system_open.sqsh", "mtd4_www_open.sqsh"):
            subprocess.run(
                ["unsquashfs", "-q", "-no-xattrs", "-d", str(tmp / part), str(RELEASE / part)],
                check=True,
            )

        mtd2_root = tmp / "mtd2_root_open.sqsh"
        mtd3_root = tmp / "mtd3_system_open.sqsh"
        mtd4_root = tmp / "mtd4_www_open.sqsh"

        # Gates 3, 4, 5, 6
        elf_checked = 0
        ko_checked = 0
        symlinks_checked = 0
        discovered_sh: list[Path] = []
        for root_dir, mnt_prefix in ((mtd2_root, "/"), (mtd3_root, "/system/system"), (mtd4_root, "/system/www")):
            for p in root_dir.rglob("*"):
                rel_p = p.relative_to(root_dir).as_posix()
                if p.name in FORBIDDEN_FILENAMES or rel_p in FORBIDDEN_RELPATHS:
                    raise SystemExit(f"Gate 3 FAIL: forbidden file {p}")
                if p.is_symlink():
                    verify_merged_symlink(p, root_dir, mnt_prefix, mtd2_root, mtd3_root, mtd4_root)
                    symlinks_checked += 1
                    continue
                if p.is_dir():
                    rel = p.relative_to(root_dir).as_posix()
                    dmode = p.stat().st_mode & 0o7777
                    if not (root_dir == mtd2_root and rel == "tmp"):
                        check((dmode & 0o022) == 0, f"Gate 5 FAIL: group/world writable dir {rel} mode={oct(dmode)}")
                    continue
                if not p.is_file():
                    continue
                st = p.stat()
                fmode = st.st_mode & 0o7777
                check((fmode & 0o6000) == 0, f"Gate 5 FAIL: setuid/setgid bit set on {p}")
                check((fmode & 0o022) == 0, f"Gate 5 FAIL: group/world writable file {p} mode={oct(fmode)}")
                raw = p.read_bytes()
                if p.suffix == ".bin" and raw[:4] == b"\x7fELF":
                    raise SystemExit(f"Gate 6 FAIL: unexpected ELF executable disguised as .bin: {p}")
                if p.suffix == ".ko":
                    check(is_elf_relocatable(raw), f"Gate 6 FAIL: .ko file is not an ELF32 LSB ET_REL module: {p}")
                    ko_checked += 1
                    continue
                if p.suffix != ".bin":
                    for ioc in FORBIDDEN_IOCS:
                        if ioc in raw:
                            raise SystemExit(f"Gate 4 FAIL: forbidden IoC {ioc!r} found in {p}")
                    if raw.startswith(b"#!/bin/sh"):
                        discovered_sh.append(p)
                    if raw[:4] == b"\x7fELF":
                        out = subprocess.check_output(["file", str(p)], text=True)
                        check(
                            "32-bit LSB" in out and "MIPS" in out and "statically linked" in out and "stripped" in out,
                            f"Gate 6 FAIL: non-static MIPS32 ELF {p}: {out.strip()}",
                        )
                        elf_checked += 1

        # Gate 5: shadow lock + 0600, /root & /mnt/persist/cctv 0700, /tmp 1777, passwd/group, symlinks, /etc/fw_sha256, all sh ash -n, voice SHA-256s
        check((mtd2_root / "root").stat().st_mode & 0o7777 == 0o700, "Gate 5 FAIL: /root mode != 0700")
        check((mtd2_root / "mnt" / "persist" / "cctv").stat().st_mode & 0o7777 == 0o700,
              "Gate 5 FAIL: /mnt/persist/cctv mode != 0700")
        check((mtd2_root / "tmp").stat().st_mode & 0o7777 == 0o1777, "Gate 5 FAIL: /tmp mode != 01777")

        shadow_p = mtd2_root / "etc" / "shadow"
        check((shadow_p.stat().st_mode & 0o777) == 0o600, f"Gate 5 FAIL: /etc/shadow mode {oct(shadow_p.stat().st_mode)}")
        shadow_lines = [ln for ln in shadow_p.read_text(encoding="utf-8").splitlines() if ln.strip()]
        check(bool(shadow_lines), "Gate 5 FAIL: empty /etc/shadow")
        for ln in shadow_lines:
            fields = ln.split(":")
            check(len(fields) >= 2 and fields[1] in ("!", "*", "!*"), f"Gate 5 FAIL: unlocked shadow account: {ln!r}")

        passwd = (mtd2_root / "etc" / "passwd").read_text(encoding="utf-8")
        check("vstarcam2017" not in passwd and "/sbin/nologin" not in passwd, "Gate 5 FAIL: bad /etc/passwd")
        group = (mtd2_root / "etc" / "group").read_text(encoding="utf-8")
        check("tty:x:5:" in group, "Gate 5 FAIL: tty:x:5: missing in /etc/group")
        check(not (mtd2_root / "etc" / "udhcpd-ap.conf").exists(), "Gate 5 FAIL: dead udhcpd-ap.conf still packed!")
        check(not (mtd2_root / "usr" / "share" / "sounds" / "SHA256SUMS.txt").exists(),
              "Gate 5 FAIL: sounds/SHA256SUMS.txt packed in flash!")

        fw_sha_p = mtd2_root / "etc" / "fw_sha256"
        check(fw_sha_p.is_file(), "Gate 5 FAIL: /etc/fw_sha256 missing in mtd2")
        fw_sha_txt = fw_sha_p.read_text(encoding="utf-8").strip()
        check(bool(re.fullmatch(r"[0-9a-f]{64}", fw_sha_txt)), f"Gate 5 FAIL: invalid /etc/fw_sha256: {fw_sha_txt!r}")

        for rel_link, want_tgt in (
            ("etc/sensor", "/system/system/sensor"),
            ("etc/resolv.conf", "/tmp/resolv.conf"),
            ("usr/share/cctv", "/system/www"),
        ):
            lp = mtd2_root / rel_link
            check(lp.is_symlink() and os.readlink(lp) == want_tgt, f"Gate 5 FAIL: symlink {rel_link} != {want_tgt}")

        # Verify mandatory + every discovered #!/bin/sh script with packed BusyBox ash -n, +x, and LF-only
        bb_packed = mtd2_root / "bin" / "busybox"
        mandatory_scripts = [
            mtd2_root / "etc/init.d/rcS",
            mtd2_root / "etc/udhcpc-lan.script",
            mtd2_root / "usr/sbin/t23-supervise",
            mtd2_root / "usr/sbin/cctv-ota",
            mtd2_root / "usr/sbin/t23-netmgr",
            mtd2_root / "usr/sbin/cctv-factory-reset",
        ]
        for sp in mandatory_scripts:
            check(sp.is_file(), f"Gate 5 FAIL: mandatory script missing: {sp}")
        all_scripts = sorted(set(mandatory_scripts + discovered_sh))
        for sp in all_scripts:
            check((sp.stat().st_mode & 0o111) == 0o111, f"Gate 5 FAIL: {sp} not executable (+x)")
            check(b"\r" not in sp.read_bytes(), f"Gate 5 FAIL: CRLF found in {sp}")
            subprocess.run(["qemu-mipsel-static", str(bb_packed), "ash", "-n", str(sp)], check=True)

        # Verify every packed .ulaw voice prompt against overlay/usr/share/sounds/SHA256SUMS.txt
        sounds_manifest = REPO / "overlay" / "usr" / "share" / "sounds" / "SHA256SUMS.txt"
        check(sounds_manifest.is_file(), "Gate 5 FAIL: overlay sounds/SHA256SUMS.txt missing")
        ulaw_verified = 0
        for ln in sounds_manifest.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if not ln:
                continue
            want_h, fn = ln.split(None, 1)
            packed_u = mtd2_root / "usr" / "share" / "sounds" / fn.strip()
            check(packed_u.is_file(), f"Gate 5 FAIL: missing packed voice prompt {fn}")
            check(sha256_file(packed_u) == want_h.lower(), f"Gate 5 FAIL: voice prompt SHA-256 mismatch for {fn}")
            ulaw_verified += 1
        check(ulaw_verified >= 10, f"Gate 5 FAIL: too few voice prompts verified ({ulaw_verified})")

        # Verify required Wi-Fi & IQ assets are actually packed
        check((mtd2_root / "addfs" / "wifi" / "aic_load_fw.ko").is_file(), "Gate 5 FAIL: aic_load_fw.ko missing")
        check((mtd2_root / "addfs" / "wifi" / "aic8800_fdrv.ko").is_file(), "Gate 5 FAIL: aic8800_fdrv.ko missing")
        check(len(list((mtd2_root / "addfs" / "wifi" / "aic8800DC").glob("*"))) >= 1, "Gate 5 FAIL: aic8800DC missing")
        check(len(list((mtd3_root / "sensor").glob("*.bin"))) >= 2, "Gate 5 FAIL: sensor IQ blobs missing")
        check((mtd2_root / "mnt" / "sd").is_dir(), "Gate 5 FAIL: /mnt/sd mountpoint missing")

        print("[PASS] Gate 3: Zero forbidden vendor binaries, certs, private keys, or BLE GATT server")
        print("[PASS] Gate 4: Zero Eye4/VeePai/proxy/China cloud call-home IoCs across all open binaries & scripts")
        print(
            f"[PASS] Gate 5: Shadow locked (0600), /root & persist 0700, 0 go+w files, {symlinks_checked} symlinks valid, "
            f"{len(all_scripts)} scripts passed BusyBox ash -n, {ulaw_verified} voice SHA-256s & /etc/fw_sha256 verified"
        )
        print(f"[PASS] Gate 6: All {elf_checked} userland executables verified as stripped static MIPS32r1 ELFs (+ {ko_checked} ET_REL .ko)")

        # Gate 7: Live qemu-mipsel-static E2E against PACKED mtd3/bin/onvifd
        port = free_port()
        for tool, bin_p in (
            ("t23-hwprobe", mtd3_root / "bin" / "t23-hwprobe"),
            ("t23-hw",      mtd3_root / "bin" / "t23-hw"),
            ("t23-ptz",     mtd3_root / "bin" / "t23-ptz"),
            ("t23-persist", mtd2_root / "usr" / "sbin" / "t23-persist"),
        ):
            w = tmp / f"run_{tool}.sh"
            w.write_text(f"#!/bin/sh\nexec qemu-mipsel-static {shlex.quote(str(bin_p))} \"$@\"\n", encoding="utf-8")
            os.chmod(w, 0o755)
        mock_mtd5 = tmp / "mock_mtd5.bin"
        mock_mtd5.write_bytes((EXTRACTED / "partitions" / "mtd5_param.bin").read_bytes())
        mock_pdir = tmp / "persist_dir"
        mock_pdir.mkdir(exist_ok=True)
        env = os.environ.copy()
        env["T23_HWPROBE_BIN"] = str(tmp / "run_t23-hwprobe.sh")
        env["T23_HW_BIN"] = str(tmp / "run_t23-hw.sh")
        env["T23_PTZ_BIN"] = str(tmp / "run_t23-ptz.sh")
        env["T23_PERSIST_BIN"] = str(tmp / "run_t23-persist.sh")
        env["T23_PERSIST_DEV"] = str(mock_mtd5)
        env["T23_PERSIST_DIR"] = str(mock_pdir)
        env["T23_PERSIST_LOCK"] = str(tmp / "persist.lock")
        env["T23_PARAM_PATH"] = str(mock_mtd5)
        env["T23_HW_STATE"] = str(tmp / "hw.state")
        env["T23_PTZ_MOCK"] = str(tmp / "ptz.state")
        env["T23_PTZ_PRESETS"] = str(tmp / "ptz_presets.conf")
        env["CCTV_DOCS_DIR"] = str(mtd4_root)

        onvif_log = (tmp / "onvifd.log").open("wb")
        proc = subprocess.Popen(
            ["qemu-mipsel-static", str(mtd3_root / "bin" / "onvifd"), str(port), "lo"],
            env=env,
            stdout=onvif_log,
            stderr=subprocess.STDOUT,
        )
        try:
            ready = False
            for _ in range(50):
                try:
                    with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=2) as r:
                        st_json = json.loads(r.read().decode())
                        check(st_json.get("firmware") == "open-t23-dual v1.0", f"Gate 7 FAIL: status={st_json}")
                        check(isinstance(st_json.get("pan"), (int, float)) and isinstance(st_json.get("tilt"), (int, float)),
                              f"Gate 7 FAIL: pan/tilt={st_json}")
                        ready = True
                        break
                except Exception:
                    time.sleep(0.15)
            check(ready, "Gate 7 FAIL: packed onvifd did not come up under qemu-mipsel-static")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/hwprobe", timeout=3) as r:
                hp = json.loads(r.read().decode())
                check(hp["pcam_nvs"]["header_crc_ok"] is True and hp["pcam_nvs"]["items_crc_ok"] is True, f"Gate 7 FAIL: {hp}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/debug", timeout=3) as r:
                dbg = json.loads(r.read().decode())
                check(dbg.get("persist", {}).get("ok") is True and dbg["persist"].get("storage") == "mtd5_ab",
                      f"Gate 7 FAIL: persist debug={dbg.get('persist')}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=3) as r:
                ev = json.loads(r.read().decode())
                check("buttons" in ev and "active" in ev, f"Gate 7 FAIL: {ev}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ptz/presets", timeout=3) as r:
                pr = json.loads(r.read().decode())
                check(pr.get("ok") is True and isinstance(pr.get("presets"), list), f"Gate 7 FAIL: {pr}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ota/status", timeout=3) as r:
                ota_s = json.loads(r.read().decode())
                check(ota_s.get("platform") == "open-t23-dual", f"Gate 7 FAIL: {ota_s}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/openapi.json", timeout=3) as r:
                oa = json.loads(r.read().decode())
                check(oa.get("openapi") == "3.0.3" and "/api/hw" in oa.get("paths", {}), f"Gate 7 FAIL: {oa}")

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/docs", timeout=3) as r:
                docs_html = r.read().decode()
                check("open-t23-dual OpenAPI 3.0.3" in docs_html, "Gate 7 FAIL: /docs title missing")

            req_hw = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/hw",
                data=b"cmd=lens&val=1",
                headers={"X-CCTV-Request": "1"},
                method="POST",
            )
            with urllib.request.urlopen(req_hw, timeout=3) as r:
                hw_res = json.loads(r.read().decode())
                check(hw_res.get("lens") == 1, f"Gate 7 FAIL: {hw_res}")

            # Negative guards: missing CSRF -> 403, Origin: null -> 403, unknown /api/hw cmd -> 400, NaN PTZ -> 400
            for url, body, hdrs, want_code, desc in (
                (f"http://127.0.0.1:{port}/api/hw", b"cmd=lens&val=0", {}, 403, "missing CSRF"),
                (f"http://127.0.0.1:{port}/api/hw", b"cmd=lens&val=0", {"X-CCTV-Request": "1", "Origin": "null"}, 403, "Origin: null"),
                (f"http://127.0.0.1:{port}/api/hw", b"cmd=bogus&val=1", {"X-CCTV-Request": "1"}, 400, "bad /api/hw cmd"),
                (f"http://127.0.0.1:{port}/api/ptz", b"move=abs&pan=NaN&tilt=0", {"X-CCTV-Request": "1"}, 400, "NaN PTZ"),
            ):
                try:
                    urllib.request.urlopen(urllib.request.Request(url, data=body, headers=hdrs, method="POST"), timeout=3)
                    raise SystemExit(f"Gate 7 FAIL: {desc} did not return {want_code}")
                except urllib.error.HTTPError as exc:
                    check(exc.code == want_code, f"Gate 7 FAIL: {desc} expected {want_code}, got {exc.code}")

            req_ptz = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/ptz/t23",
                data=b"action=privacy",
                headers={"X-CCTV-Request": "1"},
                method="POST",
            )
            with urllib.request.urlopen(req_ptz, timeout=3) as r:
                ptz_res = json.loads(r.read().decode())
                check(ptz_res.get("privacy") is True and ptz_res.get("x") == 3150 and ptz_res.get("y") == 2500, f"Gate 7 FAIL: {ptz_res}")

            req_web_ptz = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/ptz",
                data=b"move=left&speed=0.6&timeout_ms=1000",
                headers={"X-CCTV-Request": "1"},
                method="POST",
            )
            with urllib.request.urlopen(req_web_ptz, timeout=3) as r:
                wptz_res = json.loads(r.read().decode())
                check(
                    wptz_res.get("ok") is True and wptz_res.get("move") == "left"
                    and isinstance(wptz_res.get("pan"), (int, float)) and isinstance(wptz_res.get("tilt"), (int, float)),
                    f"Gate 7 FAIL: {wptz_res}",
                )

            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=3) as r:
                html = r.read().decode()
                check("open-t23-dual" in html and "1280" in html and "/api/hw" in html and "vp-ota" in html,
                      "Gate 7 FAIL: / index.html missing expected markers")
            print("[PASS] Gate 7: Live packed onvifd E2E (/, /docs, /openapi.json, /api/status, /api/hwprobe, /api/events, /api/ota/status, /api/hw, /api/ptz*, 400/403 guards)")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
            onvif_log.close()

        # Gate 8: Dry-run validation of T48 flasher
        subprocess.run([sys.executable, "-B", str(REPO / "tools" / "t48_write_t23_dual.py")], check=True, stdout=subprocess.DEVNULL)
        print("[PASS] Gate 8: tools/t48_write_t23_dual.py dry-run validation succeeded")

        # Gate 9: Lu-Fi/open-tx-isp kernel module vermagic, dual-lens params, and 4x dual-sensor ABI
        open_isp = mtd3_root / "media" / "tx-isp-t23.ko"
        check(open_isp.is_file(), "Gate 9 FAIL: mtd3/media/tx-isp-t23.ko missing!")
        vm = subprocess.check_output(["modinfo", "-F", "vermagic", str(open_isp)], text=True).strip()
        check(vm == "3.10.14__isvp_pike_1.0__ preempt mod_unload MIPS32_R1 32BIT", f"Gate 9 FAIL: vermagic={vm!r}")
        lic = subprocess.check_output(["modinfo", "-F", "license", str(open_isp)], text=True).strip()
        check("GPL" in lic.upper(), f"Gate 9 FAIL: non-GPL license {lic!r}")
        parms = subprocess.check_output(["modinfo", "-F", "parm", str(open_isp)], text=True)
        check("mipi_switch_gpio:" in parms and "mipi_active_lens:" in parms, f"Gate 9 FAIL: missing dual-lens params:\n{parms}")
        isp_exp = set()
        for line in subprocess.check_output(["readelf", "-p", "__ksymtab_strings", str(open_isp)], text=True).splitlines():
            s = line.strip()
            if s.startswith("[") and "]" in s:
                sym = s.split("]", 1)[1].strip()
                if sym:
                    isp_exp.add(sym)
        check(len(isp_exp) >= 20, f"Gate 9 FAIL: too few __ksymtab_strings exports ({len(isp_exp)})")
        thingino_out = Path(os.environ.get(
            "THINGINO_T23_OUT",
            str(Path.home() / "t23/thingino-firmware/output/ciao/cinnado_d1_t23n_sc2331_atbm6012bx-3.10.14-uclibc"),
        ))
        kdir = Path(os.environ.get("T23_KDIR", str(thingino_out / "build" / "linux-3.10.14")))
        kdir_symvers = kdir / "Module.symvers"
        ksym = {ln.split()[1] for ln in kdir_symvers.read_text().splitlines() if len(ln.split()) >= 2} if kdir_symvers.is_file() else set()
        if ksym:
            isp_und = {ln.split()[-1] for ln in subprocess.check_output(["nm", "-u", str(open_isp)], text=True).splitlines() if ln.strip()}
            miss_k = sorted(isp_und - ksym)
            check(not miss_k, f"Gate 9 FAIL: tx-isp-t23.ko unresolved kernel symbols: {miss_k}")
        sensor_kos = sorted((mtd3_root / "media").glob("sensor_*_t23_double.ko"))
        check(len(sensor_kos) == 4, f"Gate 9 FAIL: expected 4 sensor_*_t23_double.ko modules, got {len(sensor_kos)}")
        for sko in sensor_kos:
            su = {ln.split()[-1] for ln in subprocess.check_output(["nm", "-u", str(sko)], text=True).splitlines() if ln.strip()}
            if ksym:
                miss_s = sorted(su - ksym - isp_exp)
            else:
                miss_s = sorted(s for s in su if (s.startswith("private_") or s.startswith("tx_isp_") or s == "isp_printf") and s not in isp_exp)
            check(not miss_s, f"Gate 9 FAIL: {sko.name} missing ISP symbols: {miss_s}")
        print(f"[PASS] Gate 9: open-tx-isp tx-isp-t23.ko ({open_isp.stat().st_size:,} B, GPL, exact vermagic, mipi_switch_gpio + mipi_active_lens, 4/4 dual-sensor ABI match)")

        # Gate 10: Lu-Fi/openimp static musl native Helix stack, licenses & live QEMU VFR1 ring E2E
        cap_bin = mtd3_root / "bin" / "t23-capture"
        tun_bin = mtd3_root / "bin" / "openimp-tuningd"
        rcat_bin = mtd3_root / "bin" / "vf-ringcat"
        for b in (cap_bin, tun_bin, rcat_bin):
            check(b.is_file(), f"Gate 10 FAIL: missing {b}")
            rd = subprocess.check_output(["readelf", "-d", str(b)], text=True)
            check("libimp.so" not in rd and "NEEDED" not in rd, f"Gate 10 FAIL: dynamic dependency in {b}: {rd}")
        for nf in ("OPENIMP_NOTICE.txt", "WEBRTC_LICENSE.txt"):
            np = mtd4_root / nf
            check(np.is_file() and np.stat().st_size > 100, f"Gate 10 FAIL: missing/empty {nf} in mtd4")

        sinfo_mock = tmp / "sinfo.txt"
        sinfo_mock.write_text("first sensor :os02n10\n", encoding="utf-8")
        cap_env = os.environ.copy()
        cap_env["VF_RUNDIR"] = str(tmp / "vf_st")
        cap_env["T23_SINFO_PATH"] = str(sinfo_mock)
        cap_env["T23_CAPTURE_STATUS"] = str(tmp / "cap_st.json")
        st_out = subprocess.check_output(["qemu-mipsel-static", str(cap_bin), "--self-test"], env=cap_env, text=True)
        st_obj = json.loads(st_out)
        check(
            st_obj.get("openimp_linked") is True and st_obj.get("isp_driver") == "open-tx-isp"
            and st_obj.get("encoder") == "native-helix" and st_obj.get("vfr1_ok") is True
            and st_obj.get("cpu") == "T23-N",
            f"Gate 10 FAIL: self-test={st_obj}",
        )

        live_env = os.environ.copy()
        live_env["VF_RUNDIR"] = str(tmp / "vf_live")
        live_env["T23_SINFO_PATH"] = str(sinfo_mock)
        live_env["T23_CAPTURE_STATUS"] = str(tmp / "cap_live.json")
        cap_log = (tmp / "cap_live.log").open("wb")
        cap_proc = subprocess.Popen(
            ["qemu-mipsel-static", str(cap_bin), "--synthetic", "3", "--hold-ms", "3000"],
            env=live_env, stdout=cap_log, stderr=subprocess.STDOUT,
        )
        try:
            ring_main = tmp / "vf_live" / "ring" / "main.h264"
            ring_snap = tmp / "vf_live" / "ring" / "snap.jpg"
            for _ in range(40):
                if ring_main.is_file() and ring_snap.is_file():
                    break
                time.sleep(0.1)
            check(ring_main.is_file() and ring_snap.is_file(), "Gate 10 FAIL: VFR1 ring files not created")
            h264_raw = subprocess.check_output(
                ["qemu-mipsel-static", str(rcat_bin), "-n", "1", "main.h264"],
                env=live_env, stderr=subprocess.DEVNULL,
            )
            jpeg_raw = subprocess.check_output(
                ["qemu-mipsel-static", str(rcat_bin), "-n", "1", "snap.jpg"],
                env=live_env, stderr=subprocess.DEVNULL,
            )
            check(h264_raw.startswith(b"\x00\x00\x00\x01\x67"), f"Gate 10 FAIL: invalid H.264 Annex-B frame ({h264_raw[:8]!r})")
            check(jpeg_raw.startswith(b"\xff\xd8") and jpeg_raw.endswith(b"\xff\xd9"), "Gate 10 FAIL: invalid JPEG frame")
        finally:
            cap_proc.terminate()
            try:
                cap_proc.wait(timeout=3)
            except Exception:
                cap_proc.kill()
            cap_log.close()
        print(f"[PASS] Gate 10: openimp native Helix static stack (0 OEM libimp, openimp-tuningd + t23-capture, NOTICE/WEBRTC bundled, QEMU VFR1 main.h264={len(h264_raw)}B + snap.jpg={len(jpeg_raw)}B)")

    print("\n=== ALL 10 VERIFICATION GATES PASSED 100% ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

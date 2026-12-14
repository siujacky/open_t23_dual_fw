#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
pack_t23_dual_fw.py - Deterministic 8 MiB SquashFS + full ROM packer for open-t23-dual
(VStarcam / VeePai O-KAM QC6, Ingenic T23N Dual-Lens, XMC XM25QH64C).

Partition layout (strictly matching stock U-Boot mtdparts):
  mtd0 boot   @ 0x000000 ( 256 KiB) -> PRESERVED 100% from stock ROM
  mtd1 kernel @ 0x040000 (1376 KiB) -> PRESERVED 100% from stock ROM
  mtd2 root   @ 0x198000 (3136 KiB) -> Hardened BusyBox/Dropbear/wpa_supplicant + AIC8800 Wi-Fi (NO BLE) + overlay
  mtd3 system @ 0x4A8000 (2976 KiB) -> Open core + OpenIMP + GPL T23 daemons + open-tx-isp + dual-sensor .ko/IQs
  mtd4 www    @ 0x790000 ( 192 KiB) -> Zero-CDN Web UI, OpenAPI docs, LICENSE, GPL_COMPLIANCE & OpenIMP notices
  mtd5 param  @ 0x7C0000 ( 256 KiB) -> PRESERVED 100% from stock ROM (PCAM factory calibration)
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
WORKSPACE = REPO.parent
STOCK_ROM = Path(os.environ.get("STOCK_ROM", str(WORKSPACE / "cctv_dual_xm25qh64c_t48_rom.bin")))
EXTRACTED = Path(os.environ.get("EXTRACTED_DIR", str(WORKSPACE / "extracted")))
RELEASE = REPO / "release"

MTD0_SIZE = 256 * 1024
MTD1_SIZE = 1376 * 1024
MTD2_SIZE = 3136 * 1024
MTD3_SIZE = 2976 * 1024
MTD4_SIZE = 192 * 1024
MTD5_SIZE = 256 * 1024
TOTAL_SIZE = 8 * 1024 * 1024
SOURCE_EPOCH = "1765500000"  # fixed timestamp for reproducible SquashFS builds


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"ERROR: {msg}")


def compute_tree_manifest_sha256(trees: list[tuple[str, Path]]) -> str:
    h = hashlib.sha256()
    for label, root in trees:
        entries = sorted(root.rglob("*"), key=lambda x: x.relative_to(root).as_posix())
        for p in entries:
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                h.update(f"{label}:L:{rel}->{os.readlink(p)}\n".encode("utf-8"))
            elif p.is_file():
                fh = hashlib.sha256(p.read_bytes()).hexdigest()
                h.update(f"{label}:F:{rel}:{fh}\n".encode("utf-8"))
    return h.hexdigest()


def verify_voice_prompt_checksums(sounds_dir: Path) -> None:
    manifest = sounds_dir / "SHA256SUMS.txt"
    check(manifest.is_file(), f"missing voice prompt manifest: {manifest}")
    expected: dict[str, str] = {}
    for ln in manifest.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split(None, 1)
        check(len(parts) == 2 and len(parts[0]) == 64, f"malformed line in {manifest}: {ln!r}")
        expected[parts[1].strip()] = parts[0].lower()
    check(len(expected) >= 10, f"expected >= 10 voice prompts in {manifest}, found {len(expected)}")
    for fname, want_h in expected.items():
        fp = sounds_dir / fname
        check(fp.is_file(), f"missing voice prompt listed in manifest: {fp}")
        got_h = sha256_file(fp)
        check(got_h == want_h, f"voice prompt SHA-256 mismatch for {fname}: got {got_h}, want {want_h}")


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def copy_clean(src: Path, dst: Path, mode: int | None = None) -> None:
    if not src.is_file():
        raise SystemExit(f"ERROR: required build/firmware file missing: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    if mode is not None:
        os.chmod(dst, mode)


def copy_text_lf(src: Path, dst: Path, mode: int = 0o644) -> None:
    if not src.is_file():
        raise SystemExit(f"ERROR: required text asset missing: {src}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    text = src.read_text(encoding="utf-8").replace("\r\n", "\n")
    dst.write_text(text, encoding="utf-8", newline="\n")
    os.chmod(dst, mode)


def normalize_dir_modes(root_dir: Path, special: dict[str, int] | None = None) -> None:
    special = special or {}
    os.chmod(root_dir, 0o755)
    for cur, dirs, _ in os.walk(root_dir):
        cp = Path(cur)
        for d in dirs:
            dp = cp / d
            if dp.is_symlink():
                continue
            rel = dp.relative_to(root_dir).as_posix()
            os.chmod(dp, special.get(rel, 0o755))


def run_mksquashfs(src_dir: Path, out_sqsh: Path, max_bytes: int, label: str) -> None:
    if out_sqsh.exists():
        out_sqsh.unlink()
    cmd = [
        "mksquashfs",
        str(src_dir),
        str(out_sqsh),
        "-comp", "xz",
        "-b", "65536",
        "-noappend",
        "-no-xattrs",
        "-all-root",
        "-fstime", SOURCE_EPOCH,
        "-all-time", SOURCE_EPOCH,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
    sz = out_sqsh.stat().st_size
    if sz > max_bytes:
        raise SystemExit(f"ERROR: {label} ({sz:,} B) exceeds MTD budget ({max_bytes:,} B)!")
    headroom = max_bytes - sz
    print(f"  [PACK] {out_sqsh.name:24s}: {sz:9,} B / {max_bytes:9,} B ({sz*100/max_bytes:5.1f}%, {headroom:,} B free)")


def main() -> int:
    os.umask(0o022)
    if not STOCK_ROM.is_file():
        raise SystemExit(f"ERROR: stock ROM missing at {STOCK_ROM}")
    stock = STOCK_ROM.read_bytes()
    if len(stock) != TOTAL_SIZE:
        raise SystemExit(f"ERROR: stock ROM size {len(stock)} != {TOTAL_SIZE}")

    RELEASE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="t23dual_pack_") as td:
        tmp = Path(td)
        mtd2_dir = tmp / "mtd2_root"
        mtd3_dir = tmp / "mtd3_system"
        mtd4_dir = tmp / "mtd4_www"

        # ---------------- Stage mtd2 (root) ----------------
        for d in ("bin", "sbin", "lib/modules/usb", "usr/bin", "usr/sbin", "usr/share/sounds",
                  "etc/init.d", "etc/iic", "dev", "proc", "sys", "tmp", "run", "var",
                  "root", "mnt/persist/cctv", "mnt/sd", "system/system", "system/www", "addfs/wifi/aic8800DC"):
            (mtd2_dir / d).mkdir(parents=True, exist_ok=True)
        # Runtime symlinks across mtd2/mtd3/mtd4/tmpfs
        os.symlink("/system/system/sensor", mtd2_dir / "etc" / "sensor")
        os.symlink("/tmp/resolv.conf", mtd2_dir / "etc" / "resolv.conf")
        os.symlink("/system/www", mtd2_dir / "usr" / "share" / "cctv")

        # Hardened BusyBox + symlinks from applets.txt
        bb_bin = REPO / "build" / "busybox" / "busybox"
        copy_clean(bb_bin, mtd2_dir / "bin" / "busybox", 0o755)
        for line in (REPO / "build" / "busybox" / "applets.txt").read_text(encoding="utf-8").splitlines():
            rel = line.strip()
            if not rel or rel == "bin/busybox":
                continue
            link_path = mtd2_dir / rel
            link_path.parent.mkdir(parents=True, exist_ok=True)
            depth = len(Path(rel).parts) - 1
            target = ("../" * depth) + "bin/busybox" if depth > 0 else "bin/busybox"
            if not link_path.exists() and not link_path.is_symlink():
                os.symlink(target, link_path)

        # Dropbear (key-only SSH, off by default) + wpa_supplicant/wpa_cli v2.12
        copy_clean(REPO / "build" / "dropbear" / "dropbear", mtd2_dir / "usr" / "sbin" / "dropbear", 0o755)
        for alias in ("dropbearkey", "scp"):
            os.symlink("dropbear", mtd2_dir / "usr" / "sbin" / alias)
        copy_clean(REPO / "build" / "wpa" / "wpa_supplicant", mtd2_dir / "usr" / "sbin" / "wpa_supplicant", 0o755)
        copy_clean(REPO / "build" / "wpa" / "wpa_cli", mtd2_dir / "usr" / "sbin" / "wpa_cli", 0o755)

        # Verify overlay voice prompts against SHA256SUMS.txt before staging
        overlay = REPO / "overlay"
        verify_voice_prompt_checksums(overlay / "usr" / "share" / "sounds")
        ulaw_count = 0
        for src in sorted(overlay.rglob("*")):
            if src.is_file():
                rel = src.relative_to(overlay)
                # Exclude build-time checksum manifest from SPI NOR flash image
                if rel.as_posix() == "usr/share/sounds/SHA256SUMS.txt":
                    continue
                if src.suffix == ".ulaw":
                    copy_clean(src, mtd2_dir / rel, 0o644)
                    ulaw_count += 1
                else:
                    mode = 0o600 if rel.name == "shadow" else (
                        0o755 if (rel.parent.name in ("init.d", "sbin") or rel.name.endswith(".script")) else 0o644
                    )
                    copy_text_lf(src, mtd2_dir / rel, mode)
        if ulaw_count < 10:
            raise SystemExit(f"ERROR: expected >= 10 .ulaw voice prompts in overlay, found {ulaw_count}")

        # Preserved GPL kernel modules required early in rootfs (audio.ko + exfat/nls_utf8 + dwc2 USB host + i2c-gpio + AIC8800 Wi-Fi ONLY — NO BLE!)
        copy_clean(EXTRACTED / "system" / "bin" / "audio.ko", mtd2_dir / "lib" / "modules" / "audio.ko", 0o644)
        copy_clean(EXTRACTED / "system" / "bin" / "exfat.ko", mtd2_dir / "lib" / "modules" / "exfat.ko", 0o644)
        copy_clean(EXTRACTED / "system" / "bin" / "nls_utf8.ko", mtd2_dir / "lib" / "modules" / "nls_utf8.ko", 0o644)
        copy_clean(EXTRACTED / "root" / "lib" / "modules" / "usb" / "dwc2.ko", mtd2_dir / "lib" / "modules" / "usb" / "dwc2.ko", 0o644)
        copy_clean(EXTRACTED / "root" / "etc" / "iic" / "i2c-gpio.ko", mtd2_dir / "etc" / "iic" / "i2c-gpio.ko", 0o644)
        wifi_src = EXTRACTED / "root" / "addfs" / "wifi"
        for wf in ("aic_load_fw.ko", "aic8800_fdrv.ko"):
            copy_clean(wifi_src / wf, mtd2_dir / "addfs" / "wifi" / wf, 0o644)
        d80_blobs = ("aic_userconfig_8800d80.txt", "fmacfw_8800d80_h_u02.bin", "fw_adid_8800d80_u02.bin",
                     "fw_patch_8800d80_u02.bin", "fw_patch_8800d80_u02_ext0.bin", "fw_patch_table_8800d80_u02.bin")
        present_d80 = [wf for wf in d80_blobs if (wifi_src / wf).is_file()]
        if present_d80 and len(present_d80) != len(d80_blobs):
            missing_d80 = sorted(set(d80_blobs) - set(present_d80))
            raise SystemExit(f"ERROR: incomplete AIC8800D80 firmware set in {wifi_src}; missing: {missing_d80}")
        for wf in present_d80:
            copy_clean(wifi_src / wf, mtd2_dir / "addfs" / "wifi" / wf, 0o644)
        dc_dir = wifi_src / "aic8800DC"
        dc_files = sorted(p for p in dc_dir.iterdir() if p.is_file()) if dc_dir.is_dir() else []
        if not dc_files:
            raise SystemExit(f"ERROR: AIC8800DC Wi-Fi firmware directory missing/empty at {dc_dir}")
        for wf in dc_files:
            copy_clean(wf, mtd2_dir / "addfs" / "wifi" / "aic8800DC" / wf.name, 0o644)

        # Place t23-ota, t23-persist & t23-audio directly in mtd2 (/usr/sbin/) so boot-time
        # MicroSD recovery, SPI NOR persistence, and voice status work standalone before mtd3/mtd4
        copy_clean(REPO / "build" / "t23" / "t23-ota", mtd2_dir / "usr" / "sbin" / "t23-ota", 0o755)
        copy_clean(REPO / "build" / "t23" / "t23-persist", mtd2_dir / "usr" / "sbin" / "t23-persist", 0o755)
        copy_clean(REPO / "build" / "t23" / "t23-audio", mtd2_dir / "usr" / "sbin" / "t23-audio", 0o755)

        # Symlink core + openimp + remaining t23 binaries from /system/system/bin into /usr/sbin
        core_bins = ["vf-rtspd", "vf-ringcat", "onvifd", "cctv-mediad", "cctv-tlsd", "cctv-fusslink"]
        openimp_bins = ["openimp-tuningd"]
        t23_bins = ["t23-ptz", "t23-hw", "t23-hwprobe", "t23-wifi", "t23-audiod", "t23-qrsetup", "t23-capture"]
        for b in core_bins + openimp_bins + t23_bins:
            os.symlink(f"/system/system/bin/{b}", mtd2_dir / "usr" / "sbin" / b)

        # ---------------- Stage mtd3 (system) ----------------
        for d in ("bin", "media", "sensor"):
            (mtd3_dir / d).mkdir(parents=True, exist_ok=True)
        for b in core_bins:
            copy_clean(REPO / "build" / "core" / b, mtd3_dir / "bin" / b, 0o755)
        for b in openimp_bins:
            copy_clean(REPO / "build" / "openimp" / b, mtd3_dir / "bin" / b, 0o755)
        for b in t23_bins:
            copy_clean(REPO / "build" / "t23" / b, mtd3_dir / "bin" / b, 0o755)
        os.symlink("/usr/sbin/t23-ota", mtd3_dir / "bin" / "t23-ota")
        os.symlink("/usr/sbin/t23-persist", mtd3_dir / "bin" / "t23-persist")
        os.symlink("/usr/sbin/t23-audio", mtd3_dir / "bin" / "t23-audio")

        # Open-source GPL-3.0 Lu-Fi/open-tx-isp T23 ISP module (replaces proprietary tx-isp-t23_double.ko!)
        copy_clean(REPO / "build" / "open_tx_isp" / "tx-isp-t23.ko", mtd3_dir / "media" / "tx-isp-t23.ko", 0o644)

        # Preserved stock GPL hardware .ko modules & dual-sensor IQ tuning blobs (ZERO vendor userland & ZERO stock tx-isp-t23_double.ko!)
        sys_src = EXTRACTED / "system"
        for ko in ("motor_iic.ko", "vp-gpio.ko", "sinfo.ko",
                   "sample_pwm_core.ko", "sample_pwm_hal.ko"):
            copy_clean(sys_src / "bin" / ko, mtd3_dir / "bin" / ko, 0o644)
        for ko in ("audio.ko", "exfat.ko", "nls_utf8.ko"):
            os.symlink(f"/lib/modules/{ko}", mtd3_dir / "bin" / ko)
        sensor_kos = sorted((sys_src / "media").glob("sensor_*_t23_double.ko"))
        if len(sensor_kos) != 4:
            raise SystemExit(f"ERROR: expected 4 sensor_*_t23_double.ko modules in {sys_src / 'media'}, found {len(sensor_kos)}")
        for f in sensor_kos:
            copy_clean(f, mtd3_dir / "media" / f.name, 0o644)
        iq_bins = sorted((sys_src / "sensor").glob("*.bin"))
        if not iq_bins:
            raise SystemExit(f"ERROR: sensor IQ .bin files missing in {sys_src / 'sensor'}")
        for f in iq_bins:
            copy_clean(f, mtd3_dir / "sensor" / f.name, 0o644)

        # ---------------- Stage mtd4 (www) ----------------
        mtd4_dir.mkdir(parents=True, exist_ok=True)
        for wf in ("index.html", "setup.html", "docs.html", "openapi.json"):
            copy_text_lf(REPO / "web" / wf, mtd4_dir / wf, 0o644)
        for lf in ("LICENSE", "GPL_COMPLIANCE.md"):
            copy_text_lf(REPO / lf, mtd4_dir / lf, 0o644)
        # Bundle required upstream Lu-Fi/openimp NOTICE & WebRTC BSD-3-Clause license
        copy_text_lf(REPO / "build" / "openimp" / "NOTICE", mtd4_dir / "OPENIMP_NOTICE.txt", 0o644)
        copy_text_lf(REPO / "build" / "openimp" / "WEBRTC_LICENSE", mtd4_dir / "WEBRTC_LICENSE.txt", 0o644)

        # Stamp deterministic build manifest SHA-256 into mtd2 /etc/fw_sha256 for /api/ota/status
        fw_sha256 = compute_tree_manifest_sha256([("mtd2", mtd2_dir), ("mtd3", mtd3_dir), ("mtd4", mtd4_dir)])
        (mtd2_dir / "etc" / "fw_sha256").write_text(fw_sha256 + "\n", encoding="utf-8", newline="\n")
        os.chmod(mtd2_dir / "etc" / "fw_sha256", 0o644)
        print(f"  [HASH] Stamped /etc/fw_sha256 = {fw_sha256}")

        # Normalize directory modes explicitly (immune to host umask / WSL DrvFs 0777)
        normalize_dir_modes(mtd2_dir, {"root": 0o700, "mnt/persist/cctv": 0o700, "tmp": 0o1777})
        normalize_dir_modes(mtd3_dir)
        normalize_dir_modes(mtd4_dir)

        # ---------------- Pack deterministic SquashFS images ----------------
        mtd2_out = RELEASE / "mtd2_root_open.sqsh"
        mtd3_out = RELEASE / "mtd3_system_open.sqsh"
        mtd4_out = RELEASE / "mtd4_www_open.sqsh"
        run_mksquashfs(mtd2_dir, mtd2_out, MTD2_SIZE, "mtd2_root_open.sqsh")
        run_mksquashfs(mtd3_dir, mtd3_out, MTD3_SIZE, "mtd3_system_open.sqsh")
        run_mksquashfs(mtd4_dir, mtd4_out, MTD4_SIZE, "mtd4_www_open.sqsh")

    # ---------------- Assemble exact 8 MiB full flash image ----------------
    mtd0 = stock[0x000000 : 0x040000]
    mtd1 = stock[0x040000 : 0x198000]
    mtd5 = stock[0x7C0000 : 0x800000]
    b2 = mtd2_out.read_bytes()
    b3 = mtd3_out.read_bytes()
    b4 = mtd4_out.read_bytes()

    full = (
        mtd0
        + mtd1
        + b2 + b"\xff" * (MTD2_SIZE - len(b2))
        + b3 + b"\xff" * (MTD3_SIZE - len(b3))
        + b4 + b"\xff" * (MTD4_SIZE - len(b4))
        + mtd5
    )
    check(len(full) == TOTAL_SIZE, f"assembled full ROM size {len(full)} != {TOTAL_SIZE}")
    full_out = RELEASE / "t23_dual_open_8mb_full.bin"
    full_out.write_bytes(full)

    out_files = [mtd2_out, mtd3_out, mtd4_out, full_out]

    # Optional T48-only 8 MiB full image with open-source Thingino T23N U-Boot in mtd0
    # (mtd1 kernel & mtd5 PCAM factory calibration remain 100% byte-for-byte untouched)
    open_mtd0_src = REPO / "build" / "uboot" / "mtd0_boot_openuboot.bin"
    if open_mtd0_src.is_file():
        mtd0_open = open_mtd0_src.read_bytes()
        check(len(mtd0_open) == MTD0_SIZE, f"open mtd0 size {len(mtd0_open)} != {MTD0_SIZE}")
        mtd0_out = RELEASE / "mtd0_boot_openuboot.bin"
        mtd0_out.write_bytes(mtd0_open)
        full_ub = (
            mtd0_open
            + mtd1
            + b2 + b"\xff" * (MTD2_SIZE - len(b2))
            + b3 + b"\xff" * (MTD3_SIZE - len(b3))
            + b4 + b"\xff" * (MTD4_SIZE - len(b4))
            + mtd5
        )
        check(len(full_ub) == TOTAL_SIZE, f"assembled openuboot ROM size {len(full_ub)} != {TOTAL_SIZE}")
        full_ub_out = RELEASE / "t23_dual_open_8mb_full_openuboot.bin"
        full_ub_out.write_bytes(full_ub)
        out_files.extend([mtd0_out, full_ub_out])
        print(f"  [UBOT] {full_ub_out.name}: {len(full_ub):,} B  SHA-256={sha256_file(full_ub_out)} (open Thingino T23N U-Boot)")

    # Remove stale VP_OTA_*.bin files from prior builds so SHA256SUMS.txt never mixes generations
    for stale_vp in ("VP_OTA_open_t23_dual.bin", "VP_OTA_open_t23_dual.bin.sha256"):
        sp = RELEASE / stale_vp
        if sp.is_file():
            sp.unlink()

    sums = []
    for p in out_files:
        h = sha256_file(p)
        (RELEASE / f"{p.name}.sha256").write_text(f"{h}  {p.name}\n", encoding="utf-8", newline="\n")
        sums.append(f"{h}  {p.name}")
    (RELEASE / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n", encoding="utf-8", newline="\n")
    print(f"  [FULL] {full_out.name}: {len(full):,} B  SHA-256={sha256_file(full_out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

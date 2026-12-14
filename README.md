# `open-t23-dual`: Open-Source Replacement Firmware for VStarcam / VeePai O-KAM QC6 (Ingenic T23N Dual-Lens)

`open-t23-dual` is a clean-room, reproducible, strictly local-first **GPL / MIT** replacement firmware for the **VStarcam / VeePai O-KAM QC6** (`PID: VP080S-JB7A2-XJG`, Ingenic XBurst `T23N` MIPS32r1, 64 MiB DDR / 42 MiB Linux RAM, 8 MiB XMC `XM25QH64C` SPI NOR, dual `GC1084`/`OS02N10` sensors, `TMI8150B` I2C PTZ + IR-cut, `AIC8800DC` Wi-Fi), powered by **[`Lu-Fi/open-tx-isp`](https://github.com/Lu-Fi/open-tx-isp)** and **[`Lu-Fi/openimp`](https://github.com/Lu-Fi/openimp)** (native Helix H.264/JPEG encoder — zero OEM `libimp.so`).

## Security & Privacy Improvements Over Stock (`20.211.109.8`)
- **Zero Vendor Userland & Zero Proprietary ISP Blob:** Completely removes `vp_project`, stock `tx-isp-t23_double.ko`, outbound plaintext reverse proxy `/system/bin/tunnel` (`proxy-cgi.eye4.cn:8878`), cleartext HTTP `auto_ota` (`http://api4.eye4.cn:808`), unsigned MicroSD `tfUpgrade`/`vp_update`, root IPC `systemcall`, unauthenticated BLE GATT `lbh_server` (`sec_en: 0`), hardcoded global wildcard private key `rtspkey.key` (`*.ipcamera.vip`), hardcoded `vstarcam2017` DES root account, and all Eye4/VeePai/MQTT/PPCS/China cloud call-home endpoints.
- **Open ISP & Native Helix Media Stack (`Lu-Fi/open-tx-isp` + `Lu-Fi/openimp`):**
  - `tx-isp-t23.ko` (**GPL-3.0**, pinned commit `d60f181b51b582132a864a6c3f667c48a82575ce` + `patches/patch_open_tx_isp_t23.py`): exact vermagic match to stock `mtd1` Linux `3.10.14__isvp_pike_1.0__`, 100% kernel & dual-sensor ABI match, VIC IRQ locking, safe secondary-sensor teardown, `25 fps` dual-GC1084 timing, and live dual-lens MIPI mux switching (`mipi_switch_gpio=7` / `PA07`, `/sys/module/tx_isp_t23/parameters/mipi_active_lens`).
  - `libopenimp_t23.a` & `openimp-tuningd` (pinned commit `e1ce6c787fdfa813cef758b4ffd0c067b47849f1`, static MIPS32r1 musl, `OPENIMP_T23_DEFAULT_NATIVE=1`, `OPENIMP_T23_HELIX_BRIDGE=0`, `OPENIMP_SW_JPEG=1` — zero OEM `libimp.so`).
- **On-Board Atomic A/B SPI NOR Persistence (`t23-persist`, Zero MicroSD Card Required) & Strict LAN-Only Supervision (`t23-supervise` + `t23-netmgr`):**
  - `t23-persist` stores Wi-Fi credentials, camera config, admin password hash, Active Lens & IR-cut/LED state (`hw.conf`), PTZ presets/home, TLS CA/certs, SSH keys, and Fuss-Cam/NVR settings atomically across the two unused `64 KiB` halves of `mtd5` (`0x10000..0x1FFFF` Slot A & `0x30000..0x3FFFF` Slot B; `XM25QH64C` `32 KiB` erase blocks, IEEE CRC-32 + read-back verification + wear-leveling skip-if-unchanged), leaving factory `PCAM` Copy A (`0x00000..0x0FFFF`) and Copy B (`0x20000..0x2FFFF`) strictly untouched and `wlan0`'s derived MAC bit-exact. Settings survive cold reboots, power loss, and OTA upgrades with **zero MicroSD card** (~`2.4 KiB / 65,504 B` used), with optional MicroSD sync/migration fallback (`/mnt/sd/.open-t23-dual/persist/`, mounted `noexec,nosuid,nodev`).
  - `rcS` synchronously restores persisted config and hardware state (`t23-netmgr --restore-persist` + `t23-hw restore`) **before** starting capture or network daemons (preventing cold-boot auth bypass).
  - `udhcpc-lan.script` flushes default routes on every DHCP event and keeps the camera strictly LAN-only (zero WAN gateway, empty `/tmp/resolv.conf`) unless explicitly enabled by the owner.
  - `t23-supervise` supervises all services with bounded BusyBox `svlogd` log rotation (`/var/log/<svc>/current`) and drops `cctv-mediad`, `cctv-tlsd`, and opt-in `cctv-fusslink` to unprivileged UID `65534` (`nobody`). Dropbear key-only SSH and `cctv-fusslink` are **OFF by default**, while UART (`ttyS1`) opens a local recovery shell immediately at boot.
- **Full Hardware Parity (10 Clean-Room GPL-2.0-or-later C11 Daemons, Static MIPS32r1 Musl):**
  - `t23-capture`: Statically linked against `Lu-Fi/openimp` (`libopenimp_t23.a`) + `vf_ring.h`; encodes **`1280×720@25fps` Main (HD)** + **`640×368@25fps` Sub (SD)** + hardware JPEG snapshots in **Single-Lens (`Lens 0` PTZ / `Lens 1` Fixed)**, **Side-by-Side (`Lens 2`)**, and **Top / Bottom Stacked (`Lens 3`, native `640×720` HD / `320×368` SD)** dual-camera modes, with live bottom-left OSD date/time + custom label watermark (thread-safe POSIX TZ evaluator) and `/run/vf/ring/{main.h264,view.h264,snap.jpg}` rings.
  - `t23-ptz`: Native TMI8150B I2C PTZ over `/dev/key_gpio` (exact 24-byte `motor_ioctl` ABI matching OEM `motor_iic.ko` + `vp_project` disassembly: `HMotor.Dir=1`/`VMotor.Dir=1`, `CMD 212 flag=0` -> `coordinate_turn_flag=1`, `CMD 100` position seed, `CMD 25` `motor_center` mechanical calibration, OEM `privacy` `V_max+700=2500` tuck/restore, OEM default speed `8` / fast `10`, `H: 6300/3150`, `V: 1800/1100`, live-verified optical geometry `355°` pan / `90°` tilt / `+10°` zero pitch / `HFOV 66°`, presets 1–8 + slot 0 custom Home), wired to Web UI `/api/ptz`, `/api/ptz/presets`, `/api/ptz/calibrate`, `/api/ptz/t23`, and ONVIF SOAP PTZ.
  - `t23-hw`: `flock`-serialized hardware controller for TMI8150B IR-cut (`cmd=98`, signal-protected 100 ms pulse then idle), dual-lens PA07 MIPI mux (`0`/`1`/`2`/`3`), IR & white floodlight PWM LEDs (`/dev/pwm`), audible siren (`t23-audio`), SARADC LDR, and persistent `hw.conf` (`t23-hw restore`).
  - `t23-persist`: Atomic A/B `mtd5` SPI NOR config store (`load` | `save` | `erase` | `status`) with `MEMGETINFO`/`MEMERASE`, full read-back CRC-32 verification, strict path allowlist, `O_NOFOLLOW` symlink rejection, `0600` secret permissions, and clean erase on `POST /api/factory-reset` (`cctv-factory-reset`).
  - **Front Hardware Buttons (`onvifd`):** Front Button 1 (`PB22` / GPIO 54) reports short presses as ONVIF/Web events and toggles the white floodlight on a 2 s hold; Front Button 2 (`PB19` / GPIO 51) reports short presses as events and triggers/toggles the siren on a 2 s hold.
  - `t23-audio` & `t23-audiod`: Clean-room 8 kHz G.711 mu-law voice prompt & siren engine (`t23-audio`) plus **full-duplex 2-way audio daemon (`t23-audiod`)** over refcounted multi-open `/dev/dsp` (`InputAigain=25`, `OutputAigain=28`, HPF + `-24 dB` echo ducking), feeding `/run/vf/ring/mic.pcmu` (RTSP `track2`, WSS `/ws/audio`) and consuming `/run/vf/audio/talk.sock` (ONVIF `track3` backchannel, password-gated WSS `/ws/talk`).
  - `t23-qrsetup`: Camera-lens Wi-Fi QR quick setup & general QR reader (`quirc` ISC + `wifi_qr` MIT + clean-room baseline JPEG luma decoder `t23_jpeg_luma.h`), running automatically in Setup Mode (`CCTV-Setup-T23`) and on demand via `GET /api/qr/status` / `POST /api/qr`; writes PBKDF2-SHA1 hashed `wpa.conf.try` (`0600`, plaintext password never stored or returned).
  - `t23-wifi`: Zero-shell `AIC8800DC` `wlan0` STA + `CCTV-Setup-T23` AP via `wpa_supplicant v2.12` (`libnl-tiny`), atomic `0600` config writes.
  - `t23-ota` + `cctv-ota`: RAM-staged (`mlockall`) SHA-256 + CRC-32 + SquashFS verified updater (`mtd4 -> mtd3 -> mtd2` only, verified XM25QH64C `sfc_lock` unlock/relock, `flock` mutex, signal-masked flashing, never touches `mtd0`/`mtd1`/`mtd5`) supporting both **HTTP & HTTPS Web UI Wi-Fi OTA** (`POST /api/ota/upload`, up to 6.6 MiB) and **Reset-button-gated MicroSD recovery** (`t23-ota --sd-boot`).
  - `t23-hwprobe`: Read-only hardware, `/proc/jz/sinfo/info`, deterministic `--derive-mac` (hashes factory PCAM only), and `PCAM` NVS (`mtd5` Copy A + Copy B fallback) CRC-32 diagnostics (secrets redacted).
  - **Hardened Base, Web UI, `#pano` 360° Panorama & OpenAPI 3.0.3:** BusyBox `1.38.0` (`watchdog` + `svlogd`, `/tmp` mounted `noexec,nosuid,nodev`, `fs.protected_symlinks=1`, `fs.protected_hardlinks=1`), Dropbear `2026.94`, `wpa_supplicant`/`wpa_cli 2.12`, `openimp-tuningd`, `vf-rtspd` (Digest auth + `track2`/`track3` audio on `:554`), `vf-ringcat`, `onvifd` (active `/dev/watchdog` video-liveness handoff, offline interactive `/docs`, OpenAPI 3.0.3 `/openapi.json` with 36 paths, 1-click Active Lens switcher next to Sub/Main, `#pano` client-side OpenCV WASM 4.3 360° room panorama stitcher, Web UI Factory Reset), `cctv-mediad` (`:8081` MSE/PCMU/password-gated 2-way talk, HMAC `X-CCTV-Peer` per-IP limits), `cctv-tlsd` (`:443` mbedTLS `3.6.3` persisted ECDSA P-256 CA + dynamic SAN), and optional `cctv-fusslink`.

## Build Prerequisites & Environment Variables
- Linux / WSL2 host with: `gcc`, `make`, `patch`, `git`, `curl`, `gpg`, `squashfs-tools` (`mksquashfs`/`unsquashfs`), `qemu-mipsel-static`, `python3`, `node` (optional UI JS check), and Zig `0.17.1` Python venv (`ZIG_PY` / `ZIG_VENV`, default `$HOME/cctv-zig-0.17.1`).
- Optional Thingino T23 kernel / U-Boot tree (`THINGINO_T23_OUT`, `T23_KDIR`, `T23_UBOOT_SRC`, `T23_CROSS_COMPILE`) for building `tx-isp-t23.ko` and optional `mtd0_boot_openuboot.bin`.
- Owner's local stock dump & extracted hardware modules/IQ blobs: `STOCK_ROM` (default `../cctv_dual_xm25qh64c_t48_rom.bin`), `EXTRACTED_DIR` (default `../extracted`), `CCTV_REF` (default `/mnt/c/cctv-1-fuss-cam`).
- Optional local git caches: `OPEN_TX_ISP_SRC_CACHE` (default `$HOME/.cache/open-tx-isp`), `OPENIMP_SRC_CACHE` (default `$HOME/.cache/openimp`), `WPA_SRC_CACHE` (default `$HOME/.cache/wpa_src`).
- For XGecu T48 hardware flashing (`tools/t48_write_t23_dual.py --execute`): set `T48_TOOLS_DIR` to the directory containing `t48_read.py` and `t48_write.py`.

## Reproducible Build & 10-Gate Verification
```bash
bash build_open_t23_dual_fw.sh
```

## Flashing Options (Manual Only)

### Option A — Web UI Wi-Fi OTA over HTTP or HTTPS (Fastest, Zero Disassembly, Zero Serial)
1. Ensure a camera password is set (Settings → Password) — `POST /api/ota/upload` enforces authentication and `X-CCTV-Request: 1`.
2. Open **System → Firmware Update (Wi-Fi OTA)** in `http://<camera-ip>/` or `https://<camera-ip>/`, select `release/VP_OTA_open_t23_dual.bin`, optionally paste the 64-hex SHA-256 from `release/VP_OTA_open_t23_dual.bin.sha256`, and click **Upload & Flash Firmware**.
3. `cctv-ota` stages the image + static `t23-ota` & `busybox` into root-only `/run/ota.XXXXXX` RAM tmpfs, verifies CRC-32, SquashFS headers, and SHA-256 before touching SPI NOR, keeps `cctv-tlsd` alive until the HTTP/HTTPS response completes, flashes `mtd4 -> mtd3 -> mtd2` (leaving `mtd0`/`mtd1`/`mtd5` untouched), verifies read-back, unmounts `/mnt/sd` cleanly, and reboots automatically.

### Option B — MicroSD Card (Zero Disassembly, Bidirectional via Stock `tfUpgrade` & `t23-ota --sd-boot`)
`release/VP_OTA_open_t23_dual.bin` + `.sha256` flashes **only `mtd2` (`root`), `mtd3` (`system`), and `mtd4` (`www`)** while leaving stock `mtd0` (boot), `mtd1` (kernel), and `mtd5` (`PCAM` factory calibration) 100% untouched. Both stock `/usr/sbin/tfUpgrade` and open `/usr/sbin/t23-ota --sd-boot` support Reset-button-gated flashing on FAT32 or exFAT MicroSD cards, including one-step stock revert via `release/VP_OTA_restore_stock.bin` + `.sha256`.
1. Copy `release/VP_OTA_open_t23_dual.bin` AND `release/VP_OTA_open_t23_dual.bin.sha256` to the **root directory** of a FAT32 or exFAT MicroSD card (keep only one `VP_OTA_*.bin` file at root).
2. Insert the MicroSD card into the powered-off camera.
3. **Hold down the physical Reset button** (`PB26` / GPIO 58), apply power, and keep holding for ~8–10 seconds until the voice cue (`"Updating firmware from SD card"`) starts.
4. Release the button and wait ~60–90 seconds without removing power. Remove `VP_OTA_*.bin` from the MicroSD card afterwards (normal boots with Reset released never touch flash).

### Option C — XGecu T48 Hardware Flasher (Dry-Run Default, 3.3V Erase/Program)
> **Note:** XGecu T48 performs a full Chip Erase and re-writes the complete 8 MiB flash image, preserving verified stock `mtd0`/`mtd1`/`mtd5` byte-for-byte from your backup. `XM25QH64C` requires **3.3V** for erase/program (`1.8V` is read-only safe).
```bash
# Dry-run check (safest default — writes 0 bytes):
python tools/t48_write_t23_dual.py

# Physical write via XGecu T48 (open mtd2/mtd3/mtd4 + preserved stock mtd0/mtd1/mtd5):
python tools/t48_write_t23_dual.py --mode open-fs --voltage 3.3 --execute --i-verified-backup

# Optional T48-only: ALSO update mtd0 to open-source Thingino T23N U-Boot (mtd1 & mtd5 preserved):
python tools/t48_write_t23_dual.py --mode open-uboot-full --voltage 3.3 --execute --i-verified-backup

# One-command full stock revert:
python tools/t48_write_t23_dual.py --mode restore-stock --voltage 3.3 --execute --i-verified-backup
```

## Related Documentation & Thingino Profile
- Hardware, GPIO, TMI8150B, Dual-Sensor, Audio & `mtd5` Persistence Reference: [docs/ROM_AND_HARDWARE_REFERENCE.md](docs/ROM_AND_HARDWARE_REFERENCE.md)
- Device Hardware Capability Profile: [profiles/veepai_qc6_t23n_dual.json](profiles/veepai_qc6_t23n_dual.json)
- Thingino Upstream Dual-Sensor Board Profile: [thingino_board/veepai_qc6_t23n_dual_aic8800u/README.md](thingino_board/veepai_qc6_t23n_dual_aic8800u/README.md)
- GPL & OpenIMP Compliance Matrix: [GPL_COMPLIANCE.md](GPL_COMPLIANCE.md)

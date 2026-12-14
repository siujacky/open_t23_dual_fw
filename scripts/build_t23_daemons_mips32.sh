#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build & verify all 7 clean-room GPL-2.0-or-later Ingenic T23N Dual-Lens hardware daemons:
#   1. Native host GCC ASan + UBSan (-Wall -Wextra -Werror -Wshadow) functional test suite
#   2. Double-build bit-exact MIPS32r1 static musl cross-compilation via Zig 0.17.1
#   3. Live qemu-mipsel-static E2E verification against real extracted mtd5_param.bin & mtd4_www.sqsh
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
REF="${CCTV_REF:-/mnt/c/cctv-1-fuss-cam}"
ROM_EXT="${EXTRACTED_DIR:-$REPO/../extracted}"
OUT="$REPO/build/t23"
Z="${ZIG_PY:-$HOME/cctv-zig-0.17.1/bin/python}"
VF_INC="$REF/sdimage/vf/include"
OPENIMP_DIR="$REPO/build/openimp"

[ -f "$OPENIMP_DIR/libopenimp_t23.a" ] || {
  echo "ERROR: $OPENIMP_DIR/libopenimp_t23.a missing; run scripts/build_openimp_t23.sh first"
  exit 1
}

mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-daemons.XXXXXX")
BG_PIDS=()
cleanup() {
  for p in "${BG_PIDS[@]}"; do
    kill "$p" 2>/dev/null || true
    wait "$p" 2>/dev/null || true
  done
  rm -rf "$W"
}
trap cleanup EXIT

WARN=(-std=gnu11 -Wall -Wextra -Werror -Wshadow)
DAEMONS=(
  "t23-ptz:src/t23_ptz/t23_ptz.c:"
  "t23-hw:src/t23_hw/t23_hw.c:"
  "t23-hwprobe:src/t23_hwprobe/t23_hwprobe.c:"
  "t23-ota:src/t23_ota/t23_ota.c:"
  "t23-persist:src/t23_persist/t23_persist.c:"
  "t23-wifi:src/t23_wifi/t23_wifi.c:"
  "t23-audio:src/t23_audio/t23_audio.c:-lm"
  "t23-audiod:src/t23_audio/t23_audiod.c:-lpthread -lm"
  "t23-qrsetup:src/t23_qrsetup/t23_qrsetup.c:"
  "t23-capture:src/t23_capture/t23_capture.c:"
)

QR_EXTRA_SRCS=(
  "$REPO/src/t23_qrsetup/wifi_qr.c"
  "$REPO/src/t23_qrsetup/quirc/quirc.c"
  "$REPO/src/t23_qrsetup/quirc/decode.c"
  "$REPO/src/t23_qrsetup/quirc/identify.c"
  "$REPO/src/t23_qrsetup/quirc/version_db.c"
  "$REF/sdimage/onvif/cctv_crypto.c"
)

echo "=== [1/3] Enforce zero system()/popen() across all GPL T23 C sources ==="
if grep -En '\b(system|popen)\s*\(' "$REPO"/src/*/*.c "$REPO"/src/include/*.h; then
  echo "FAIL: forbidden shell execution call found!"
  exit 1
fi
echo "   [OK] Zero system()/popen() calls in src/"

echo "=== [2/3] Native ASan + UBSan build & test ==="
for item in "${DAEMONS[@]}"; do
  IFS=':' read -r name src libs <<< "$item"
  extra_inc=()
  extra_srcs=()
  extra_warn=()
  lib_arr=()
  if [ "$name" = "t23-capture" ] || [ "$name" = "t23-audiod" ]; then
    extra_inc=(-I"$VF_INC")
  elif [ "$name" = "t23-qrsetup" ]; then
    extra_inc=(-I"$VF_INC" -I"$REF/sdimage/onvif" -I"$REPO/src/t23_qrsetup")
    extra_srcs=("${QR_EXTRA_SRCS[@]}")
    extra_warn=(-Wno-shadow -Wno-sign-compare -Wno-unused-parameter)
  fi
  [ -n "$libs" ] && read -r -a lib_arr <<< "$libs"
  gcc "${WARN[@]}" "${extra_warn[@]}" -O1 -g -fsanitize=address,undefined -I"$REPO/src/include" "${extra_inc[@]}" \
    "$REPO/$src" "${extra_srcs[@]}" "${lib_arr[@]}" -o "$W/${name}.asan"
done

run_functional_suite() {
  local runner=$1
  local suffix=$2
  local td="$W/test_${suffix}"
  mkdir -p "$td"
  local -a run_cmd=()
  [ -n "$runner" ] && run_cmd=("$runner")

  # t23-ptz: init, goto, dir/stop, invalid int rejection, preset-set/list/go/del, set-home, privacy
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" init | grep -q '"h_max":6300'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" goto 1234 567 | grep -q '"x":1234,"y":567'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" dir left 5 | grep -q '"action":"left"'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" dir stop | grep -q '"action":"stop"'
  if T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" goto abc 100 >/dev/null 2>&1; then
    echo "FAIL: t23-ptz accepted non-integer coordinate!"
    exit 1
  fi
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" goto 1234 567 | grep -q '"x":1234,"y":567'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" preset-set 1 | grep -q '"ok":true'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" preset-list | grep -q '"token":"preset1"'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" set-home | grep -q '"ok":true'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" privacy | grep -q '"x":3150,"y":2500.*"privacy":true'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" preset-go 1 | grep -q '"x":1234,"y":567'
  T23_PTZ_MOCK="$td/ptz.state" T23_PTZ_PRESETS="$td/presets.conf" \
    "${run_cmd[@]}" "$W/t23-ptz.${suffix}" preset-del 1 | grep -q '"ok":true'

  # t23-hw: ircut day/night, white_led, ir_led toggle, lens switch, invalid arg rejection
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" ircut night | grep -q '"ircut":"night"'
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" ircut day | grep -q '"ircut":"day"'
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" white_led 80 | grep -q '"white_led":80'
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" ir_led toggle | grep -q '"ir_led":100'
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" ir_led toggle | grep -q '"ir_led":0'
  T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" lens 1 | grep -q '"lens":1'
  if T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" white_led badpct >/dev/null 2>&1; then
    echo "FAIL: t23-hw accepted non-integer PWM!"
    exit 1
  fi
  if T23_HW_STATE="$td/hw.state" "${run_cmd[@]}" "$W/t23-hw.${suffix}" siren bogus >/dev/null 2>&1; then
    echo "FAIL: t23-hw accepted invalid siren argument!"
    exit 1
  fi

  # t23-hwprobe: verify real extracted PCAM mtd5 CRC-32, /dev/key_gpio map, --derive-mac & dynamic secret redaction
  local hp_out mac1 mac2
  hp_out=$("${run_cmd[@]}" "$W/t23-hwprobe.${suffix}" "$ROM_EXT/partitions/mtd5_param.bin")
  echo "$hp_out" | grep -q '"header_crc_ok":true,"items_crc_ok":true'
  echo "$hp_out" | grep -q '"motor_dev":"/dev/key_gpio"'
  echo "$hp_out" | grep -q '"rst_btn":58'
  python3 -B - "$ROM_EXT/partitions/mtd5_param.bin" "$hp_out" << 'PY'
import json, pathlib, re, sys
raw = pathlib.Path(sys.argv[1]).read_bytes()
hp_text = sys.argv[2]
hp = json.loads(hp_text)
pcam = hp.get("pcam_nvs", {})
if not (pcam.get("present") is True and pcam.get("header_crc_ok") is True and pcam.get("items_crc_ok") is True and pcam.get("item_count", 0) >= 1):
    raise SystemExit(f"FAIL: bad t23-hwprobe pcam_nvs: {pcam}")
# Dynamically verify no raw VP_DEV_KEY / secret value from mtd5_param.bin leaked into t23-hwprobe output
for m in re.finditer(rb"VP_DEV_KEY\x00+([A-Za-z0-9_-]{8,64})\x00", raw):
    secret = m.group(1).decode("ascii", "ignore")
    if secret and secret in hp_text:
        raise SystemExit("FAIL: t23-hwprobe leaked raw VP_DEV_KEY from mtd5_param.bin!")
PY
  mac1=$("${run_cmd[@]}" "$W/t23-hwprobe.${suffix}" --derive-mac "$ROM_EXT/partitions/mtd5_param.bin")
  mac2=$("${run_cmd[@]}" "$W/t23-hwprobe.${suffix}" --derive-mac "$ROM_EXT/partitions/mtd5_param.bin")
  grep -Eq '^02:54:23:[0-9a-f]{2}:[0-9a-f]{2}:[0-9a-f]{2}$' <<< "$mac1"
  [ "$mac1" = "$mac2" ] || { echo "FAIL: --derive-mac not deterministic ($mac1 vs $mac2)!"; exit 1; }

  # t23-persist: full A/B ping-pong, PCAM immutability, stable MAC, torn-write recovery, skip-unchanged & erase
  local pdev="$td/mock_mtd5.bin" pdir="$td/persist_src" pout="$td/persist_dst" plock="$td/persist.lock"
  cp "$ROM_EXT/partitions/mtd5_param.bin" "$pdev"
  mkdir -p "$pdir/tls" "$pdir/ssh" "$pout"
  printf 'name=QC6-Test\nadmin_user=admin\nadmin_pass=TestPass1234\nwatermark=1\n' > "$pdir/camera.conf"
  printf '#ssid=MyHomeWiFi\nnetwork={\n\tssid=4d79486f6d6557694669\n\tpsk=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n}\n' > "$pdir/wpa.conf"
  printf 'ircut_night=0\nir_led=0\nwhite_led=50\nlens=3\n' > "$pdir/hw.conf"
  printf '1 2000 900\n' > "$pdir/ptz_presets.conf"
  printf 'mic_gain=25\nspk_vol=90\n' > "$pdir/vf.conf"
  printf -- 'SYNTHETIC-TEST-CERT-FIXTURE\n' > "$pdir/tls/ca.crt"
  printf -- 'SYNTHETIC-TEST-KEY-FIXTURE\n' > "$pdir/tls/ca.key"
  printf 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey user@host\n' > "$pdir/ssh/authorized_keys"
  ln -s /etc/passwd "$pdir/tls/evil.crt"
  # 1) Save #1 -> Slot A seq=1
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pdir" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" save | grep -q '"changed":true,"slot":"A","seq":1'
  # 2) Identical save -> zero-wear skip (changed:false, seq stays 1)
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pdir" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" save | grep -q '"changed":false,"slot":"A","seq":1'
  # 3) Save #2 after modification -> Slot B seq=2
  printf 'ircut_night=1\nir_led=80\nwhite_led=0\nlens=2\n' > "$pdir/hw.conf"
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pdir" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" save | grep -q '"changed":true,"slot":"B","seq":2'
  # 4) Verify t23-hwprobe PCAM CRC & derived MAC are 100% UNCHANGED after writing BOTH Slot A and Slot B!
  local mac_after
  mac_after=$("${run_cmd[@]}" "$W/t23-hwprobe.${suffix}" --derive-mac "$pdev")
  [ "$mac_after" = "$mac1" ] || { echo "FAIL: --derive-mac drifted after persist write ($mac1 -> $mac_after)!"; exit 1; }
  "${run_cmd[@]}" "$W/t23-hwprobe.${suffix}" "$pdev" | grep -q '"header_crc_ok":true,"items_crc_ok":true'
  # 5) Load into clean dir -> byte-exact match, 0600 on secrets, symlink rejected
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pout" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" load | grep -q '"empty":false,"slot":"B","seq":2,"files":8'
  cmp -s "$pdir/camera.conf" "$pout/camera.conf"
  cmp -s "$pdir/wpa.conf" "$pout/wpa.conf"
  cmp -s "$pdir/hw.conf" "$pout/hw.conf"
  cmp -s "$pdir/tls/ca.key" "$pout/tls/ca.key"
  cmp -s "$pdir/ssh/authorized_keys" "$pout/ssh/authorized_keys"
  [ ! -e "$pout/tls/evil.crt" ] || { echo "FAIL: t23-persist followed symlink!"; exit 1; }
  [ "$(stat -c %a "$pout/wpa.conf")" = "600" ] && [ "$(stat -c %a "$pout/camera.conf")" = "600" ]
  [ "$(stat -c %a "$pout/tls/ca.key")" = "600" ] && [ "$(stat -c %a "$pout/ssh/authorized_keys")" = "600" ]
  # 6) Simulate sudden power-cut tearing Slot B -> must seamlessly fall back to intact Slot A (seq=1, lens=3)!
  python3 -B - "$pdev" << 'PY'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
b = bytearray(p.read_bytes())
b[0x30040] ^= 0xFF  # corrupt payload byte inside Slot B
p.write_bytes(b)
PY
  rm -rf "$pout" && mkdir -p "$pout"
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pout" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" load | grep -q '"empty":false,"slot":"A","seq":1'
  grep -q '^lens=3$' "$pout/hw.conf"
  # 7) Verify factory PCAM Copy A (0x00000..0x0FFFF) & Copy B (0x20000..0x2FFFF) untouched, then erase -> 100% stock match!
  python3 -B - "$ROM_EXT/partitions/mtd5_param.bin" "$pdev" << 'PY'
import pathlib, sys
orig = pathlib.Path(sys.argv[1]).read_bytes()
mod = pathlib.Path(sys.argv[2]).read_bytes()
assert orig[0x00000:0x10000] == mod[0x00000:0x10000], "PCAM Copy A modified!"
assert orig[0x20000:0x30000] == mod[0x20000:0x30000], "PCAM Copy B modified!"
PY
  T23_PERSIST_DEV="$pdev" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" erase | grep -q '"pcam_untouched":true'
  cmp -s "$ROM_EXT/partitions/mtd5_param.bin" "$pdev" || { echo "FAIL: post-erase mtd5 differs from stock!"; exit 1; }
  T23_PERSIST_DEV="$pdev" T23_PERSIST_DIR="$pout" T23_PERSIST_LOCK="$plock" \
    "${run_cmd[@]}" "$W/t23-persist.${suffix}" load | grep -q '"empty":true'

  # t23-ota: refuse mtd0/mtd1/mtd5, refuse unknown CLI flag, reject empty --sha256, accept valid SquashFS dry-run on mtd4
  if "${run_cmd[@]}" "$W/t23-ota.${suffix}" --part mtd0 --image "$ROM_EXT/partitions/mtd4_www.sqsh" >/dev/null 2>&1; then
    echo "FAIL: t23-ota allowed protected mtd0!"
    exit 1
  fi
  if "${run_cmd[@]}" "$W/t23-ota.${suffix}" --part mtd5 --image "$ROM_EXT/partitions/mtd4_www.sqsh" >/dev/null 2>&1; then
    echo "FAIL: t23-ota allowed protected mtd5!"
    exit 1
  fi
  if "${run_cmd[@]}" "$W/t23-ota.${suffix}" --unknown-flag >/dev/null 2>&1; then
    echo "FAIL: t23-ota accepted unknown CLI flag!"
    exit 1
  fi
  if "${run_cmd[@]}" "$W/t23-ota.${suffix}" --part mtd4 --image "$ROM_EXT/partitions/mtd4_www.sqsh" --sha256 "" --dry-run >/dev/null 2>&1; then
    echo "FAIL: t23-ota accepted empty --sha256!"
    exit 1
  fi
  "${run_cmd[@]}" "$W/t23-ota.${suffix}" --part mtd4 --image "$ROM_EXT/partitions/mtd4_www.sqsh" --dry-run \
    | grep -q '"mode":"dry-run","part":"mtd4"'

  # t23-ota --sd-boot: build a self-contained synthetic VP_OTA fixture inside $td so this test NEVER skips
  mkdir -p "$td/sd_mock"
  printf '1\n' > "$td/btn_up"
  printf '0\n' > "$td/btn_dn"
  : > "$td/mock_mtd2"
  : > "$td/mock_mtd3"
  : > "$td/mock_mtd4"
  python3 -B - "$td" << 'PY'
import hashlib, pathlib, struct, zlib, sys
td = pathlib.Path(sys.argv[1])
p2 = b"hsqs" + b"\x22" * (65536 - 4)
p3 = b"hsqs" + b"\x33" * (65536 - 4)
p4 = b"hsqs" + b"\x44" * (65536 - 4)
(td / "want_mtd2").write_bytes(p2)
(td / "want_mtd3").write_bytes(p3)
(td / "want_mtd4").write_bytes(p4)
hdr = struct.pack("<II32s", 0, 0, b"test-vp-ota-1.0".ljust(32, b"\x00"))
recs = [
    (3, 0x198000, p2),
    (5, 0x4A8000, p3),
    (9, 0x790000, p4),
]
chunks = [hdr]
for ptype, off, data in recs:
    crc = zlib.crc32(data) & 0xFFFFFFFF
    chunks.append(struct.pack("<4I", ptype, off, len(data), crc))
    chunks.append(data)
blob = b"".join(chunks)
out = td / "sd_mock" / "VP_OTA_synth.bin"
out.write_bytes(blob)
sha = hashlib.sha256(blob).hexdigest()
(td / "sd_mock" / "VP_OTA_synth.bin.sha256").write_text(f"{sha}  VP_OTA_synth.bin\n", encoding="utf-8")
PY
  T23_RST_BTN_PATH="$td/btn_up" T23_SD_DIR="$td/sd_mock" T23_NO_REBOOT=1 \
    T23_MTD2_DEV="$td/mock_mtd2" T23_MTD3_DEV="$td/mock_mtd3" T23_MTD4_DEV="$td/mock_mtd4" \
    "${run_cmd[@]}" "$W/t23-ota.${suffix}" --sd-boot
  [ "$(stat -c %s "$td/mock_mtd2")" -eq 0 ] || { echo "FAIL: --sd-boot flashed without Reset button!"; exit 1; }
  T23_RST_BTN_PATH="$td/btn_dn" T23_SD_DIR="$td/sd_mock" T23_NO_REBOOT=1 \
    T23_MTD2_DEV="$td/mock_mtd2" T23_MTD3_DEV="$td/mock_mtd3" T23_MTD4_DEV="$td/mock_mtd4" \
    "${run_cmd[@]}" "$W/t23-ota.${suffix}" --sd-boot | grep -q '"sidecar_verified":true,"flashed":3,"verified":true'
  cmp -s "$td/mock_mtd2" "$td/want_mtd2" || { echo "FAIL: mock_mtd2 mismatch!"; exit 1; }
  cmp -s "$td/mock_mtd3" "$td/want_mtd3" || { echo "FAIL: mock_mtd3 mismatch!"; exit 1; }
  cmp -s "$td/mock_mtd4" "$td/want_mtd4" || { echo "FAIL: mock_mtd4 mismatch!"; exit 1; }
  printf '0000000000000000000000000000000000000000000000000000000000000000  VP_OTA_synth.bin\n' \
    > "$td/sd_mock/VP_OTA_synth.bin.sha256"
  if T23_RST_BTN_PATH="$td/btn_dn" T23_SD_DIR="$td/sd_mock" T23_NO_REBOOT=1 \
    T23_MTD2_DEV="$td/mock_mtd2" T23_MTD3_DEV="$td/mock_mtd3" T23_MTD4_DEV="$td/mock_mtd4" \
    "${run_cmd[@]}" "$W/t23-ota.${suffix}" --sd-boot >/dev/null 2>&1; then
    echo "FAIL: --sd-boot accepted bad .sha256 sidecar!"
    exit 1
  fi

  # t23-wifi: safe atomic 0600 config write + reject injection characters
  "${run_cmd[@]}" "$W/t23-wifi.${suffix}" write-sta "HomeLAN" "StrongPass123" "$td/wpa.conf" | grep -q '"mode":"sta"'
  [ "$(stat -c %a "$td/wpa.conf")" = "600" ] || { echo "FAIL: t23-wifi wpa.conf not 0600!"; exit 1; }
  if "${run_cmd[@]}" "$W/t23-wifi.${suffix}" write-sta 'Bad"SSID' "StrongPass123" "$td/wpa2.conf" >/dev/null 2>&1; then
    echo "FAIL: t23-wifi accepted quote character in SSID!"
    exit 1
  fi

  # t23-audio: G.711 mu-law self-test, voice status playback, path-traversal guard, mute & beep
  "${run_cmd[@]}" "$W/t23-audio.${suffix}" --self-test | grep -q '"self_test":"ulaw_pass"'
  T23_SOUNDS_DIR="$REPO/overlay/usr/share/sounds" "${run_cmd[@]}" "$W/t23-audio.${suffix}" list \
    | grep -q '"sd_updating"'
  T23_SOUNDS_DIR="$REPO/overlay/usr/share/sounds" T23_DSP_MOCK="$td/voice.pcm" \
    "${run_cmd[@]}" "$W/t23-audio.${suffix}" voice ready | grep -q '"voice":"ready","samples":7200'
  [ "$(stat -c %s "$td/voice.pcm")" -gt 14000 ] || { echo "FAIL: t23-audio voice PCM too short!"; exit 1; }
  printf 'voice=1\nvoice=0\n' > "$td/muted.conf"
  T23_SOUNDS_DIR="$REPO/overlay/usr/share/sounds" T23_CAMERA_CONF="$td/muted.conf" T23_DSP_MOCK="$td/muted.pcm" \
    "${run_cmd[@]}" "$W/t23-audio.${suffix}" voice ready | grep -q '"samples":0'
  if T23_SOUNDS_DIR="$REPO/overlay/usr/share/sounds" "${run_cmd[@]}" "$W/t23-audio.${suffix}" voice "../etc/passwd" >/dev/null 2>&1; then
    echo "FAIL: t23-audio accepted path traversal prompt name!"
    exit 1
  fi
  T23_DSP_MOCK="$td/beep.pcm" "${run_cmd[@]}" "$W/t23-audio.${suffix}" beep | grep -q '"tone":"beep"'
  [ "$(stat -c %s "$td/beep.pcm")" -gt 3000 ] || { echo "FAIL: t23-audio beep PCM too short!"; exit 1; }
  T23_DSP_MOCK="$td/siren.pcm" "${run_cmd[@]}" "$W/t23-audio.${suffix}" siren 1 | grep -q '"siren":"done","seconds":1,"gain":30'
  [ "$(stat -c %s "$td/siren.pcm")" -gt 16000 ] || { echo "FAIL: t23-audio siren PCM too short!"; exit 1; }

  # t23-audiod: full-duplex 2-way audio self-test (mic.pcmu VFR1 ring + talk.sock PCMU/PCMA -> mock /dev/dsp)
  VF_RUNDIR="$td/vf_aud" T23_DSP_MOCK="$td/audiod_dsp.pcm" \
    "${run_cmd[@]}" "$W/t23-audiod.${suffix}" --self-test | grep -q '"ok":true,"self_test":"audiod_duplex"'
  [ "$(stat -c %s "$td/audiod_dsp.pcm")" -gt 600 ] || { echo "FAIL: t23-audiod mock speaker PCM too short!"; exit 1; }

  # t23-qrsetup: version + real Wi-Fi QR PGM (clean + dark-mode + phone-screen) + real JPEG decode + read-any
  "${run_cmd[@]}" "$W/t23-qrsetup.${suffix}" -V | grep -q 't23-qrsetup'
  python3 -B - "$td" "$REF/webapp/qr_setup/luci_camnet_qr.js" << 'PY'
import json, pathlib, subprocess, sys
td, qrjs = pathlib.Path(sys.argv[1]), sys.argv[2]
js = r"""
const fs = require('fs');
const src = fs.readFileSync(process.argv[1], 'utf8');
const qr = (new Function(src + '\nreturn CamNetQR;'))();
const svg = qr.qrSvg(process.argv[2]);
const sz = parseInt(svg.match(/viewBox="0 0 (\d+) (\d+)"/)[1], 10);
const mat = Array.from({length: sz}, () => new Array(sz).fill(0));
const re = /M(\d+),(\d+)h1v1h-1z/g;
let m; while ((m = re.exec(svg)) !== null) mat[+m[2]][+m[1]] = 1;
process.stdout.write(JSON.stringify(mat));
"""
def make_pgm(payload, out_p, scale=8, invert=False):
    mat = json.loads(subprocess.check_output(["node", "-e", js, qrjs, payload], text=True))
    n = len(mat); q = 4; w = (n + 2 * q) * scale
    bg, fg = (20, 235) if invert else (245, 15)
    buf = bytearray([bg] * (w * w))
    for r in range(n):
        for c in range(n):
            if mat[r][c]:
                y0, x0 = (r + q) * scale, (c + q) * scale
                for dy in range(scale):
                    off = (y0 + dy) * w + x0
                    buf[off:off+scale] = bytes([fg] * scale)
    out_p.write_bytes(f"P5\n{w} {w}\n255\n".encode() + buf)
    return w, buf

make_pgm("WIFI:T:WPA;S:TestNetQR;P:SuperSecret123;;", td / "qr_wifi.pgm", scale=8, invert=False)
make_pgm("WIFI:T:WPA;S:DarkModeNet;P:NightPass456;;", td / "qr_dark.pgm", scale=8, invert=True)
make_pgm("https://open-t23-dual.local/test", td / "qr_any.pgm", scale=8, invert=False)
try:
    from PIL import Image
    Image.open(td / "qr_wifi.pgm").convert("RGB").save(td / "qr_wifi.jpg", "JPEG", quality=85)
except Exception:
    pass
PY
  "${run_cmd[@]}" "$W/t23-qrsetup.${suffix}" --pgm "$td/qr_wifi.pgm" --wpa-try "$td/qr_wpa.try" --no-beep \
    | grep -q '"ssid":"TestNetQR"'
  grep -q '^#ssid=TestNetQR$' "$td/qr_wpa.try"
  grep -q 'psk=[0-9a-f]\{64\}' "$td/qr_wpa.try"
  ! grep -q 'SuperSecret123' "$td/qr_wpa.try"
  "${run_cmd[@]}" "$W/t23-qrsetup.${suffix}" --pgm "$td/qr_dark.pgm" --wpa-try "$td/qr_wpa_dark.try" --no-beep \
    | grep -q '"ssid":"DarkModeNet"'
  "${run_cmd[@]}" "$W/t23-qrsetup.${suffix}" --pgm "$td/qr_any.pgm" --read-any --status "$td/qr_any.json" --no-beep \
    | grep -q 'https://open-t23-dual.local/test'
  if [ -f "$td/qr_wifi.jpg" ]; then
    "${run_cmd[@]}" "$W/t23-qrsetup.${suffix}" --jpeg "$td/qr_wifi.jpg" --wpa-try "$td/qr_wpa_jpg.try" --no-beep \
      | grep -q '"ssid":"TestNetQR"'
  fi

  # t23-capture: dual-sensor detection + OpenIMP/VFR1/POSIX-TZ self-test
  echo "first sensor :os02n10" > "$td/sinfo.txt"
  local cap_out
  cap_out=$(VF_RUNDIR="$td/vf" T23_SINFO_PATH="$td/sinfo.txt" T23_CAPTURE_STATUS="$td/cap.json" \
    "${run_cmd[@]}" "$W/t23-capture.${suffix}" --self-test)
  grep -q '"sensor_pair":"os02n10_double"' <<< "$cap_out"
  grep -q '"isp_driver":"open-tx-isp"' <<< "$cap_out"
  grep -q '"vfr1_ok":true' <<< "$cap_out"
  if [ "$suffix" = "mips" ]; then
    grep -q '"openimp_linked":true' <<< "$cap_out"
    grep -q '"cpu":"T23-N"' <<< "$cap_out"
    VF_RUNDIR="$td/vf_live" T23_SINFO_PATH="$td/sinfo.txt" T23_CAPTURE_STATUS="$td/cap_live.json" \
      "${run_cmd[@]}" "$W/t23-capture.mips" --synthetic 3 --hold-ms 2500 >/dev/null 2>&1 &
    local cap_pid=$!
    BG_PIDS+=("$cap_pid")
    local wait_ok=0
    for _ in $(seq 1 30); do
      if [ -f "$td/vf_live/ring/main.h264" ] && [ -f "$td/vf_live/ring/snap.jpg" ]; then
        wait_ok=1
        break
      fi
      sleep 0.1
    done
    [ "$wait_ok" = "1" ] || { echo "FAIL: VFR1 ring files not created!"; kill "$cap_pid" 2>/dev/null || true; exit 1; }
    local h264_bytes jpeg_bytes
    h264_bytes=$(VF_RUNDIR="$td/vf_live" "${run_cmd[@]}" "$REPO/build/core/vf-ringcat" -n 1 main.h264 | wc -c)
    jpeg_bytes=$(VF_RUNDIR="$td/vf_live" "${run_cmd[@]}" "$REPO/build/core/vf-ringcat" -n 1 snap.jpg | wc -c)
    kill "$cap_pid" 2>/dev/null || true
    wait "$cap_pid" 2>/dev/null || true
    [ "$h264_bytes" -gt 20 ] || { echo "FAIL: vf-ringcat read 0 H.264 bytes ($h264_bytes)!"; exit 1; }
    [ "$jpeg_bytes" -gt 50 ] || { echo "FAIL: vf-ringcat read 0 JPEG bytes ($jpeg_bytes)!"; exit 1; }
    echo "   [OK] Live QEMU VFR1 ring E2E: t23-capture -> vf-ringcat (main.h264=${h264_bytes}B, snap.jpg=${jpeg_bytes}B)"
  fi
  echo "   [PASS] Functional suite ($suffix) — all 10 GPL daemons passed"
}

run_functional_suite "" "asan"

echo "=== [3/3] Double-build reproducible MIPS32r1 static musl + QEMU verification ==="
for item in "${DAEMONS[@]}"; do
  IFS=':' read -r name src libs <<< "$item"
  extra_flags=()
  extra_srcs=()
  extra_libs=()
  lib_arr=()
  [ -n "$libs" ] && read -r -a lib_arr <<< "$libs"
  if [ "$name" = "t23-capture" ]; then
    extra_flags=(-DT23_WITH_OPENIMP -DPLATFORM_T23 -I"$OPENIMP_DIR/include" -I"$VF_INC" -Wno-atomic-alignment)
    extra_libs=("$OPENIMP_DIR/libopenimp_t23.a" -lpthread -lm -lrt)
  elif [ "$name" = "t23-audiod" ]; then
    extra_flags=(-I"$VF_INC" -Wno-atomic-alignment)
  elif [ "$name" = "t23-qrsetup" ]; then
    extra_flags=(-I"$VF_INC" -I"$REF/sdimage/onvif" -I"$REPO/src/t23_qrsetup" -Wno-shadow -Wno-sign-compare -Wno-unused-parameter)
    extra_srcs=("${QR_EXTRA_SRCS[@]}")
  fi
  for pass in 1 2; do
    "$Z" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 -Os \
      -ffile-prefix-map="$W"=/work -ffile-prefix-map="$REPO"=/repo -ffile-prefix-map="$REF"=/ref \
      "${WARN[@]}" "${extra_flags[@]}" -ffunction-sections -fdata-sections -static -s \
      -Wl,--gc-sections -Wl,--build-id=none \
      -I"$REPO/src/include" "$REPO/$src" "${extra_srcs[@]}" "${lib_arr[@]}" "${extra_libs[@]}" -o "$W/${name}.${pass}"
  done
  cmp -s "$W/${name}.1" "$W/${name}.2"
  cp "$W/${name}.1" "$OUT/$name"
  cp "$W/${name}.1" "$W/${name}.mips"
  FINFO=$(file "$OUT/$name")
  grep -q "32-bit LSB.*MIPS.*statically linked, stripped" <<< "$FINFO"
  echo "   [OK] $name: $(stat -c %s "$OUT/$name") bytes (MIPS32r1 static musl, bit-exact)"
done

run_functional_suite "qemu-mipsel-static" "mips"
(cd "$OUT" && sha256sum t23-ptz t23-hw t23-hwprobe t23-ota t23-persist t23-wifi t23-audio t23-audiod t23-qrsetup t23-capture > SHA256SUMS && cat SHA256SUMS)
echo "=== ALL 10 CLEAN-ROOM GPL-2.0 T23 DAEMONS BUILT & VERIFIED ==="

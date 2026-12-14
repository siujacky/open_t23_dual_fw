#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Build Lu-Fi/openimp for Ingenic T23N as static MIPS32r1 musl archive (libopenimp_t23.a)
# plus static openimp-tuningd & openimp-t23-helix-selftest using Zig 0.17.1.
# Strictly 100% open-source native Helix encoder (T23_DEFAULT_ENCODER=native,
# OPENIMP_T23_HELIX_BRIDGE=0, T23_BUILD_OEM_WORKER=0 — ZERO OEM libimp blobs).
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
OUT="$REPO/build/openimp"
RESEARCH_CACHE="${OPENIMP_SRC_CACHE:-$HOME/.cache/openimp}"
PINNED_COMMIT="${OPENIMP_COMMIT:-e1ce6c787fdfa813cef758b4ffd0c067b47849f1}"
Z="${ZIG_PY:-$HOME/cctv-zig-0.17.1/bin/python}"

[ -x "$Z" ] || { echo "ERROR: zig venv missing at $Z"; exit 1; }

mkdir -p "$HOME/.cache" "$OUT/include/imp" "$OUT/include/openimp"
W=$(mktemp -d "$HOME/.cache/t23dual-openimp.XXXXXX")
trap 'rm -rf "$W"' EXIT

if [ -d "$RESEARCH_CACHE/.git" ]; then
  cp -a "$RESEARCH_CACHE/." "$W/"
  git -C "$W" reset --hard "$PINNED_COMMIT" >/dev/null
  git -C "$W" clean -fdx >/dev/null
else
  git clone https://github.com/Lu-Fi/openimp.git "$W"
  git -C "$W" checkout "$PINNED_COMMIT" >/dev/null
fi

COMMIT=$(git -C "$W" rev-parse HEAD)
[ "$COMMIT" = "$PINNED_COMMIT" ] || { echo "ERROR: openimp HEAD $COMMIT != pinned $PINNED_COMMIT"; exit 1; }
[ -z "$(git -C "$W" status --porcelain)" ] || { echo "ERROR: openimp working tree is dirty"; exit 1; }
echo "$COMMIT" > "$OUT/GIT_COMMIT.txt"
echo "=== Building Lu-Fi/openimp T23 Native Helix (commit ${COMMIT:0:12}, MIPS32r1 static musl) ==="

python3 -B "$REPO/patches/patch_openimp_t23_safe_cpuinfo.py" "$W/src/t40/openimp_p0.c"
python3 -B "$REPO/patches/patch_openimp_t23_yuv_leak.py" "$W/src/t23/openimp_t23_yuv.c"

OBJ="$W/obj_t23"
mkdir -p "$OBJ"

# Static MIPS32r1 musl flags matching openimp/build-t23.sh native mode
BASE_FLAGS=(
  -target mipsel-linux-musleabi -mcpu=mips32
  -std=gnu99 -D_GNU_SOURCE -Os
  -ffile-prefix-map="$W"=/openimp -ffile-prefix-map="$REPO"=/repo
  -fno-stack-protector
  -ffunction-sections -fdata-sections
  -DPLATFORM_T23
  -DOPENIMP_MXU2_MODEL=1
  -DOPENIMP_DEBUG=0
  -DOPENIMP_SW_JPEG=1
  -DOPENIMP_T23_DEFAULT_NATIVE=1
  -DOPENIMP_T23_HELIX_BRIDGE=0
  -I"$W/include" -I"$W/src"
  -Wno-unused-command-line-argument -Wno-atomic-alignment
  -Wno-unused-function -Wno-unused-parameter -Wno-sign-compare -Wno-missing-field-initializers
)

compile() {
  local name=$1
  local src=$2
  shift 2
  "$Z" -m ziglang cc "${BASE_FLAGS[@]}" "$@" -c "$W/$src" -o "$OBJ/${name}.o"
}

compile openimp_p0         src/t40/openimp_p0.c
compile openimp_profile    src/openimp_profile.c
compile openimp_testpattern src/openimp_testpattern.c
compile openimp_tuning     src/openimp_tuning.c
compile openimp_p2_encoder src/t40/openimp_p2_encoder.c
compile openimp_avc        src/t40/openimp_avc.c
compile t40_ep1            src/t40/t40_ep1.c
compile enc_hw_scaling     src/alcodec/EncHwScalingList.c
compile codec              src/t40/codec-t40.c
compile al_avpu            src/al_avpu.c
compile device_pool        src/device_pool.c
compile fifo               src/fifo.c
compile hw_encoder         src/hw_encoder.c -O2
# Note: Do NOT compile src/time64_shim.c into static musl (musl 1.2 already handles time64).
compile kernel_interface   src/kernel_interface.c
compile dma_alloc          src/dma_alloc.c
compile core_device        src/core/device.c
compile core_group         src/core/group.c
compile core_module        src/core/module.c
compile core_imp_log       src/core/imp_log.c
compile core_imp_log_emit  src/core/imp_log_emit.c
compile core_video_drop    src/core/video_drop.c
compile core_su_base_shutdown src/core/su_base_shutdown.c
compile framesource        src/framesource/framesource_tseries.c
compile nv12_rotate        src/framesource/nv12_rotate.c -O2
compile core_mxu2          src/core/openimp_mxu2.c
compile isp                src/isp/isp_tseries.c
compile isp_t23_tuning     src/isp/isp_t23_tuning.c
compile isp_mid_ref        src/isp/isp_mid_ref.c
compile t23_compat         src/t31/openimp_t31_compat.c
compile t23_state          src/t31/openimp_t31_state.c
compile t23_services       src/t31/openimp_t31_services.c -O2
compile t23_ivs            src/t31/openimp_t31_ivs.c
compile t23_ivs_move       src/t31/openimp_t31_ivs_move.c -O2
compile t23_ivs_move_v2    src/t31/openimp_ivs_move_v2.c -O2
compile t23_platform_services src/t23/openimp_t23_services.c
compile t23_persist        src/t23/openimp_t23_persist.c
compile t23_audio          src/t31/openimp_t31_audio.c
compile openimp_aec        src/audio/openimp_aec.c -O2 -I"$W/src/audio"
compile t23_yuv            src/t23/openimp_t23_yuv.c
compile t23_osd            src/t23/openimp_t23_osd.c -O2
compile t23_isp_osd        src/t23/openimp_t23_isp_osd.c
compile audio_codec        src/audio/openimp_audio_codec.c
compile audio_enc_dec      src/audio/openimp_audio_enc_dec.c
compile t23_audio_ext      src/t23/openimp_t23_audio_ext.c
compile t23_encoder        src/t23/openimp_t23_encoder.c
compile t23_decoder        src/t23/openimp_t23_decoder.c
compile t23_jpegdec        src/t23/openimp_t23_jpegdec.c
compile t23_misc           src/t23/openimp_t23_misc.c
compile t23_ivdc           src/t23/openimp_t23_ivdc.c
compile t23_helix_native   src/t30/t30_helix_encoder.c
compile t23_h264_descriptor src/t21/t21_h264_descriptor.c
compile t23_h264_common    src/t30/h264enc/common.c
compile t23_h264_cabac     src/t30/h264enc/cabac.c
compile t23_h264_set       src/t30/h264enc/set.c
compile t23_h264_slice     src/t30/h264enc/slice.c
compile t23_rate_control   src/t40/t31_rate_control.c
compile t23_eprc           src/eprc/eprc.c -O2 -ffp-contract=off
compile t23_eprc_mbrc      src/eprc/eprc_mbrc.c -O2 -ffp-contract=off
compile t23_fisheye        src/fisheye/fisheye.c
compile t23_helix_jpeg     src/t30/helix_jpeg.c
compile watermark          src/watermark/watermark.c -ffp-contract=off

rm -f "$OUT/libopenimp_t23.a"
"$Z" -m ziglang ar rcsD "$OUT/libopenimp_t23.a" "$OBJ"/*.o

# Build openimp-tuningd (static MIPS32r1 musl, double-build reproducible)
for pass in 1 2; do
  "$Z" -m ziglang cc "${BASE_FLAGS[@]}" -static -s -Wl,--gc-sections -Wl,--build-id=none \
    "$W/tools/openimp-tuningd.c" "$OBJ/openimp_tuning.o" -lpthread -o "$W/openimp-tuningd.$pass"
done
cmp -s "$W/openimp-tuningd.1" "$W/openimp-tuningd.2"
cp "$W/openimp-tuningd.1" "$OUT/openimp-tuningd"

# Build openimp-t23-helix-selftest (static MIPS32r1 musl, double-build reproducible)
for pass in 1 2; do
  "$Z" -m ziglang cc "${BASE_FLAGS[@]}" -static -s -Wl,--gc-sections -Wl,--build-id=none \
    "$W/tools/t23_helix_selftest.c" \
    "$OBJ/t23_helix_native.o" "$OBJ/t23_h264_descriptor.o" \
    "$OBJ/t23_h264_common.o" "$OBJ/t23_h264_cabac.o" \
    "$OBJ/t23_h264_set.o" "$OBJ/t23_h264_slice.o" \
    "$OBJ/t23_rate_control.o" "$OBJ/t23_eprc.o" "$OBJ/t23_eprc_mbrc.o" \
    "$OBJ/t23_fisheye.o" "$OBJ/watermark.o" "$OBJ/dma_alloc.o" \
    "$OBJ/t23_ivdc.o" "$OBJ/core_imp_log.o" "$OBJ/core_imp_log_emit.o" \
    -lpthread -lm -o "$W/openimp-t23-helix-selftest.$pass"
done
cmp -s "$W/openimp-t23-helix-selftest.1" "$W/openimp-t23-helix-selftest.2"
cp "$W/openimp-t23-helix-selftest.1" "$OUT/openimp-t23-helix-selftest"

# Copy headers and required upstream license/notice files
cp "$W"/include/imp/*.h "$OUT/include/imp/"
cp "$W"/include/openimp/*.h "$OUT/include/openimp/"
cp "$W/NOTICE" "$OUT/NOTICE"
cp "$W/src/audio/webrtc/LICENSE" "$OUT/WEBRTC_LICENSE"

echo "=== Verifying libopenimp_t23.a symbols & MIPS32 QEMU binaries ==="
SYMS=$(nm -g --defined-only "$OUT/libopenimp_t23.a")
for sym in IMP_System_Init IMP_ISP_Open IMP_ISP_AddSensor IMP_ISP_EnableSensor \
           IMP_FrameSource_CreateChn IMP_Encoder_CreateGroup IMP_Encoder_CreateChn \
           IMP_Encoder_GetStream IMP_AI_GetFrame IMP_AO_SendFrame OpenIMP_P0_GetState; do
  grep -q " T ${sym}$" <<< "$SYMS" || {
    echo "FAIL: symbol $sym missing in libopenimp_t23.a!"
    exit 1
  }
done
echo "  [OK] All 11 required IMP/OpenIMP API symbols verified in libopenimp_t23.a"

for bin in openimp-tuningd openimp-t23-helix-selftest; do
  FINFO=$(file "$OUT/$bin")
  grep -q "32-bit LSB.*MIPS.*statically linked, stripped" <<< "$FINFO" || {
    echo "FAIL: unexpected binary format for $bin: $FINFO"
    exit 1
  }
  echo "  [OK] $bin: $(stat -c %s "$OUT/$bin") bytes (MIPS32r1 static musl)"
done
HELP_RC=0
HELP_OUT=$(qemu-mipsel-static "$OUT/openimp-tuningd" --help 2>&1) || HELP_RC=$?
grep -qiE "usage|tuning|openimp" <<< "$HELP_OUT" || { echo "FAIL: unexpected openimp-tuningd --help (rc=$HELP_RC): $HELP_OUT"; exit 1; }
head -n 5 <<< "$HELP_OUT"

(cd "$OUT" && sha256sum libopenimp_t23.a openimp-tuningd openimp-t23-helix-selftest > SHA256SUMS && cat SHA256SUMS)
echo "== OK: Lu-Fi/openimp T23 static musl stack built & verified =="

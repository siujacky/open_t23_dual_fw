#!/bin/bash
# SPDX-License-Identifier: MIT
# Cross-compile all open-source core daemons from cctv-1-fuss-cam for Ingenic T23N Dual-Lens
# (MIPS32r1 little-endian, static musl) using pinned Zig 0.17.1, with independent double-build
# reproducibility checks and live qemu-mipsel-static test suites.
set -euo pipefail

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
REF="${CCTV_REF:-/mnt/c/cctv-1-fuss-cam}"
OUT="$REPO/build/core"
MBED="$HOME/.cache/cctv-mbedtls/mbedtls-3.6.3"
Z="${ZIG_PY:-$HOME/cctv-zig-0.17.1/bin/python}"

[ -x "$Z" ] || { echo "ERROR: zig venv missing at $Z"; exit 1; }
[ -d "$MBED/library" ] || MBED=$(bash "$REF/webapp/tlsd/fetch_mbedtls.sh" | tail -n 1)
grep -q 'MBEDTLS_VERSION_STRING[[:space:]]*"3\.6\.3"' "$MBED/include/mbedtls/build_info.h" || {
  echo "ERROR: cached mbedTLS at $MBED is not version 3.6.3!"
  exit 1
}
if [ -f "$HOME/.cache/cctv-mbedtls/mbedtls-3.6.3.tar.bz2" ]; then
  MBED_SHA=$(sed -n 's/^SHA256=\([0-9a-f]\{64\}\).*/\1/p' "$REF/webapp/tlsd/fetch_mbedtls.sh" | head -n 1)
  if [ -n "$MBED_SHA" ]; then
    printf '%s  %s\n' "$MBED_SHA" "$HOME/.cache/cctv-mbedtls/mbedtls-3.6.3.tar.bz2" | sha256sum -c - >/dev/null
  fi
fi

mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-core.XXXXXX")
trap 'rm -rf "$W"' EXIT

mips_cc() {
  "$Z" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 -Os \
    -ffile-prefix-map="$W"=/work -ffile-prefix-map="$REPO"=/repo \
    -ffile-prefix-map="$REF"=/ref -ffile-prefix-map="$MBED"=/mbed \
    -ffunction-sections -fdata-sections "$@"
}
mips_link() {
  "$Z" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 -Os \
    -ffile-prefix-map="$W"=/work -ffile-prefix-map="$REPO"=/repo \
    -ffile-prefix-map="$REF"=/ref -ffile-prefix-map="$MBED"=/mbed \
    -static -s -Wl,--gc-sections -Wl,--build-id=none "$@"
}

check_mips32() {
  local bin=$1
  file "$bin" | grep -q "32-bit LSB.*MIPS.*statically linked, stripped" || {
    echo "FAIL: $bin is not a stripped static MIPS32 ELF: $(file "$bin")"
    exit 1
  }
  echo "   [OK] $(basename "$bin"): $(stat -c %s "$bin") bytes (MIPS32r1 static musl)"
}

echo "=== [1/5] Build vf-rtspd & vf-ringcat (MIPS32r1 static musl) ==="
RTSP_DIR="$REF/sdimage/vf/rtspd"
cp "$RTSP_DIR/src/vf_rtspd.c" "$W/vf_rtspd.c"
python3 -B "$REPO/patches/adapt_rtspd_t23.py" "$W/vf_rtspd.c"
RTSP_SRCS=(
  "$W/vf_rtspd.c"
  "$RTSP_DIR/src/rtp_h264.c"
  "$REF/sdimage/onvif/cctv_auth.c"
  "$REF/sdimage/onvif/cctv_crypto.c"
)
WARN=(-std=c11 -D_GNU_SOURCE -Wall -Wextra -Werror -Wshadow -Wno-unused-parameter)
sed 's|VF_RING_MAX_CAP / 2|(1u << 20)|g' "$REF/sdimage/vf/tools/vf-ringcat.c" > "$W/vf-ringcat.c"
for pass in 1 2; do
  mips_link "${WARN[@]}" -I"$RTSP_DIR/src" -I"$REF/sdimage/vf/include" -I"$REF/sdimage/onvif" -o "$W/vf-rtspd.$pass" "${RTSP_SRCS[@]}"
  mips_link "${WARN[@]}" -I"$REF/sdimage/vf/tools" -o "$W/vf-ringcat.$pass" "$W/vf-ringcat.c"
done
cmp -s "$W/vf-rtspd.1" "$W/vf-rtspd.2" && cmp -s "$W/vf-ringcat.1" "$W/vf-ringcat.2"
cp "$W/vf-rtspd.1" "$OUT/vf-rtspd"
cp "$W/vf-ringcat.1" "$OUT/vf-ringcat"
check_mips32 "$OUT/vf-rtspd"
check_mips32 "$OUT/vf-ringcat"
qemu-mipsel-static "$OUT/vf-rtspd" -V

echo "=== [2/5] Build onvifd + open-t23-dual Web UI (MIPS32r1 static musl) ==="
CCTV_REF="$REF" python3 -B "$REPO/web/build_web_ui.py"
mkdir -p "$W/onvif_tree/sdimage"
cp -r "$REF/sdimage/onvif" "$W/onvif_tree/sdimage/onvif"
rm -rf "$W/onvif_tree/sdimage/onvif/build"
(cd "$W/onvif_tree" && patch -p1 --fuzz=0 < "$REF/webapp/on_camera/onvifd-nonvendor-api.diff" >/dev/null)
(cd "$W/onvif_tree" && patch -p1 --fuzz=0 < "$REF/sdimage/vf/onvifd/onvifd-vf-health.diff" >/dev/null)
python3 -B "$REPO/patches/adapt_onvifd_t23.py" "$W/onvif_tree/sdimage/onvif/onvifd.c"
if grep -En '\b(system|popen)\s*\(' "$W/onvif_tree/sdimage/onvif/onvifd.c" "$REPO/patches/t23_onvif_ext.h"; then
  echo "FAIL: forbidden system()/popen() call found in onvifd!"
  exit 1
fi
cp "$REPO/web/index.html" "$W/onvif_tree/sdimage/onvif/web/index.html"
cp "$REPO/web/setup.html" "$W/onvif_tree/sdimage/onvif/web/setup.html"
(cd "$W/onvif_tree/sdimage/onvif" && python3 -BI web/embed.py >/dev/null && \
 for pass in 1 2; do
   mips_link -Wall -Wextra -Werror -I"$REPO/src/include" -I"$REPO/patches" -o "$W/onvifd.$pass" \
     onvifd.c cctv_crypto.c cctv_auth.c dhcpd_min.c dnscap_min.c mdns_min.c wpactl_min.c gpio_min.c
 done && cmp -s "$W/onvifd.1" "$W/onvifd.2" && cp "$W/onvifd.1" "$OUT/onvifd")
check_mips32 "$OUT/onvifd"
cp "$REPO/web/openapi.json" "$OUT/openapi.json"
cp "$REPO/web/docs.html" "$OUT/docs.html"

echo "=== [3/5] Build cctv-mediad (MIPS32r1 static musl) ==="
cp "$REF/webapp/on_camera/cctv_mediad.c" "$W/cctv_mediad.c"
python3 -B "$REPO/patches/adapt_mediad_t23.py" "$W/cctv_mediad.c"
for pass in 1 2; do
  mips_link -Wall -Wextra -Werror -I"$REF/sdimage/onvif" \
    "$W/cctv_mediad.c" "$REF/sdimage/onvif/cctv_crypto.c" -lm -o "$W/cctv-mediad.$pass"
done
cmp -s "$W/cctv-mediad.1" "$W/cctv-mediad.2"
cp "$W/cctv-mediad.1" "$OUT/cctv-mediad"
check_mips32 "$OUT/cctv-mediad"

echo "=== [4/5] Build cctv-tlsd + mbedTLS 3.6.3 (MIPS32r1 static musl, separate-pass reproducible) ==="
TLSD_DIR="$REF/webapp/tlsd"
TLSD_MBED=(
  aes.c asn1parse.c asn1write.c base64.c bignum.c bignum_core.c bignum_mod.c bignum_mod_raw.c
  cipher.c cipher_wrap.c constant_time.c ctr_drbg.c ecdh.c ecdsa.c ecp.c ecp_curves.c
  ecp_curves_new.c entropy.c entropy_poll.c gcm.c md.c oid.c pem.c pk.c pk_ecc.c pk_wrap.c
  pkparse.c pkwrite.c platform.c platform_util.c sha1.c sha256.c sha512.c
  ssl_ciphersuites.c ssl_msg.c ssl_srv.c ssl_tls.c ssl_tls12_server.c
  x509.c x509_create.c x509_crt.c x509write.c x509write_crt.c
)
TLSD_CFLAGS=(-I"$TLSD_DIR" -I"$MBED/include" -I"$MBED/library" '-DMBEDTLS_CONFIG_FILE="cctv_mbedtls_config.h"')
cp "$TLSD_DIR/cctv_tlsd.c" "$W/cctv_tlsd.c"
python3 -B "$REPO/patches/adapt_tlsd_t23.py" "$W/cctv_tlsd.c"
for pass in 1 2; do
  mkdir -p "$W/tlsd_pass.$pass"
  for f in "${TLSD_MBED[@]}"; do
    [ -f "$MBED/library/$f" ] || continue
    mips_cc "${TLSD_CFLAGS[@]}" -c "$MBED/library/$f" -o "$W/tlsd_pass.$pass/${f%.c}.o"
  done
  mips_cc -Wall -Wextra -Werror "${TLSD_CFLAGS[@]}" -c "$W/cctv_tlsd.c" -o "$W/tlsd_pass.$pass/cctv_tlsd.o"
  mips_link "$W/tlsd_pass.$pass/"*.o -o "$W/cctv-tlsd.$pass"
done
cmp -s "$W/cctv-tlsd.1" "$W/cctv-tlsd.2"
cp "$W/cctv-tlsd.1" "$OUT/cctv-tlsd"
check_mips32 "$OUT/cctv-tlsd"

echo "=== [5/5] Build cctv-fusslink + mbedTLS 3.6.3 (MIPS32r1 static musl, disabled by default) ==="
FL_DIR="$REF/webapp/fusslink"
FL_MBED=(
  aes.c asn1parse.c asn1write.c base64.c bignum.c bignum_core.c bignum_mod.c bignum_mod_raw.c
  cipher.c cipher_wrap.c constant_time.c ctr_drbg.c ecdh.c ecdsa.c ecp.c ecp_curves.c
  ecp_curves_new.c entropy.c entropy_poll.c gcm.c md.c oid.c pem.c pk.c pk_ecc.c
  pk_wrap.c pkparse.c platform.c platform_util.c rsa.c rsa_alt_helpers.c
  sha1.c sha256.c sha512.c ssl_ciphersuites.c ssl_client.c ssl_msg.c ssl_tls.c
  ssl_tls12_client.c x509.c x509_crt.c
)
FL_CFLAGS=(-I"$FL_DIR" -I"$REF/sdimage/onvif" -I"$MBED/include" -I"$MBED/library" '-DMBEDTLS_CONFIG_FILE="fusslink_mbedtls_config.h"')
cp "$FL_DIR/cctv_fusslink.c" "$W/cctv_fusslink.c"
python3 -B "$REPO/patches/adapt_fusslink_t23.py" "$W/cctv_fusslink.c"
for pass in 1 2; do
  mkdir -p "$W/fl_pass.$pass"
  for f in "${FL_MBED[@]}"; do
    [ -f "$MBED/library/$f" ] || continue
    mips_cc "${FL_CFLAGS[@]}" -c "$MBED/library/$f" -o "$W/fl_pass.$pass/${f%.c}.o"
  done
  mips_cc -Wall -Wextra -Werror "${FL_CFLAGS[@]}" -c "$REF/sdimage/onvif/cctv_crypto.c" -o "$W/fl_pass.$pass/cctv_crypto.o"
  mips_cc -Wall -Wextra -Werror "${FL_CFLAGS[@]}" -c "$W/cctv_fusslink.c" -o "$W/fl_pass.$pass/cctv_fusslink.o"
  mips_link "$W/fl_pass.$pass/"*.o -o "$W/cctv-fusslink.$pass"
done
cmp -s "$W/cctv-fusslink.1" "$W/cctv-fusslink.2"
cp "$W/cctv-fusslink.1" "$OUT/cctv-fusslink"
check_mips32 "$OUT/cctv-fusslink"

echo "=== Running MIPS32 QEMU verification suites on cctv-tlsd and cctv-fusslink ==="
mkdir -p "$W/bin"
cp "$OUT/cctv-tlsd" "$W/bin/cctv-tlsd"
cp "$OUT/cctv-fusslink" "$W/bin/cctv-fusslink"
python3 -B "$TLSD_DIR/test_tlsd.py" "qemu-mipsel-static $W/bin/cctv-tlsd" "MIPS32-T23N-QEMU"
# Run full upstream 16/16 UDCP/TLS/WSS/PTZ suite in swann-se3kpt compat mode, then verify default open-t23-dual caps
cat > "$W/bin/fusslink_compat.sh" <<EOF
#!/bin/sh
if [ "\${1:-}" = "daemon" ]; then
  exec qemu-mipsel-static "$W/bin/cctv-fusslink" "\$@" --platform swann-se3kpt
fi
exec qemu-mipsel-static "$W/bin/cctv-fusslink" "\$@"
EOF
chmod +x "$W/bin/fusslink_compat.sh"
python3 -B "$FL_DIR/test_fusslink.py" "$W/bin/fusslink_compat.sh" "MIPS32-T23N-QEMU"
# Verify default open-t23-dual platform identity & O-KAM QC6 controls in binary
grep -qa 'O-KAM QC6 T23N Dual-Lens PTZ' "$OUT/cctv-fusslink"
grep -qa '"front_led":\[\]' "$OUT/cctv-fusslink"
grep -qa '"factory_reset":false' "$OUT/cctv-fusslink"
echo "   [OK] cctv-fusslink open-t23-dual default platform & QC6 controls verified"

(cd "$OUT" && sha256sum vf-rtspd vf-ringcat onvifd cctv-mediad cctv-tlsd cctv-fusslink > SHA256SUMS && cat SHA256SUMS)
echo "=== ALL 5 CORE MIPS32 DAEMONS BUILT & VERIFIED ==="

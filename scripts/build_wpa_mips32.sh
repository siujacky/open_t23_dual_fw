#!/bin/bash
# SPDX-License-Identifier: BSD-3-Clause
# Build static MIPS32r1 musl libnl-tiny + wpa_supplicant + wpa_cli v2.12 (with CONFIG_AP=y)
# for AIC8800DC / AIC8800D80 (wlan0 STA + Setup AP CCTV-Setup-T23).
set -euo pipefail

PINNED_LIBNL_COMMIT="${LIBNL_TINY_COMMIT:-40493a655d8caa2ccf5206dde1e733abe2920432}"
PINNED_HOSTAP_COMMIT="${HOSTAP_COMMIT:-831364bf02710ad09c2f27d3efa92abeeb5634c0}"

SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
OUT="$REPO/build/wpa"
SRC_CACHE="${WPA_SRC_CACHE:-$HOME/.cache/wpa_src}"
Z="${ZIG_VENV:-$HOME/cctv-zig-0.17.1}"
[ -x "$Z/bin/python" ] || Z="$HOME/cctv-zig"

[ -x "$Z/bin/python" ] || { echo "ERROR: zig venv missing"; exit 1; }
mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-wpa.XXXXXX")
trap 'rm -rf "$W"' EXIT
mkdir -p "$W/tools" "$W/lib/pkgconfig" "$W/include/libnl-tiny"

cat > "$W/tools/zcc" <<EOF
#!/bin/sh
exec "$Z/bin/python" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 "\$@"
EOF
cat > "$W/tools/zar" <<EOF
#!/bin/sh
exec "$Z/bin/python" -m ziglang ar "\$@"
EOF
chmod +x "$W/tools/zcc" "$W/tools/zar"

fetch_pinned_git() {
  local cache_dir=$1 url=$2 commit=$3 dst=$4
  if [ -d "$cache_dir/.git" ]; then
    cp -a "$cache_dir" "$dst"
    git -C "$dst" reset --hard "$commit" >/dev/null
    git -C "$dst" clean -fdx >/dev/null
  else
    git clone "$url" "$dst"
    git -C "$dst" checkout "$commit" >/dev/null
  fi
  local got
  got=$(git -C "$dst" rev-parse HEAD)
  [ "$got" = "$commit" ] || { echo "ERROR: $dst HEAD $got != pinned $commit"; exit 1; }
}

fetch_pinned_git "$SRC_CACHE/libnl-tiny" "https://github.com/openwrt/libnl-tiny.git" "$PINNED_LIBNL_COMMIT" "$W/libnl-tiny"
fetch_pinned_git "$SRC_CACHE/hostap" "https://w1.fi/hostap.git" "$PINNED_HOSTAP_COMMIT" "$W/hostap"

cd "$W/libnl-tiny"
"$W/tools/zcc" -Os -ffunction-sections -fdata-sections -Iinclude -c \
  nl.c handlers.c msg.c attr.c cache.c cache_mngt.c object.c socket.c error.c genl.c genl_family.c genl_ctrl.c genl_mngt.c unl.c
"$W/tools/zar" rcsD "$W/lib/libnl-tiny.a" *.o
cp -r include/* "$W/include/libnl-tiny/"

for pc in libnl-3.0 libnl-genl-3.0; do
  cat > "$W/lib/pkgconfig/${pc}.pc" << EOF
prefix=$W
includedir=\${prefix}/include/libnl-tiny
libdir=\${prefix}/lib
Name: $pc
Version: 3.5.0
Cflags: -I\${includedir}
Libs: -L\${libdir} -lnl-tiny
EOF
done

cd "$W/hostap/wpa_supplicant"
cat > .config << 'EOF'
CONFIG_DRIVER_NL80211=y
CONFIG_DRIVER_WEXT=y
CONFIG_LIBNL_TINY=y
CONFIG_AP=y
CONFIG_IEEE80211N=y
CONFIG_CTRL_IFACE=y
CONFIG_CTRL_IFACE_UNIX=y
CONFIG_TLS=internal
CONFIG_INTERNAL_LIBTOMMATH=y
CONFIG_NO_RANDOM_POOL=y
CONFIG_NO_CONFIG_WRITE=y
CONFIG_NO_CONFIG_BLOBS=y
CONFIG_BACKEND=file
CONFIG_DEBUG_FILE=y
CONFIG_NO_VLAN=y
CONFIG_NO_RADIUS=y
EOF
make clean >/dev/null 2>&1 || true
PKG_CONFIG_PATH="$W/lib/pkgconfig" \
PKG_CONFIG_LIBDIR="$W/lib/pkgconfig" \
make -s CC="$W/tools/zcc" \
  EXTRA_CFLAGS="-D_GNU_SOURCE -Os -ffunction-sections -fdata-sections -I$W/include/libnl-tiny -Wno-deprecated-declarations -Wno-unused-command-line-argument" \
  LDFLAGS="-static -s -Wl,--gc-sections -Wl,--build-id=none -L$W/lib" \
  LIBS="-lnl-tiny" \
  -j"$(nproc)" wpa_supplicant wpa_cli > "$W/make.log" 2>&1 \
  || { tail -n 40 "$W/make.log"; exit 1; }

test -x wpa_supplicant && test -x wpa_cli
cp wpa_supplicant wpa_cli "$OUT/"
chmod 755 "$OUT/wpa_supplicant" "$OUT/wpa_cli"
file "$OUT/wpa_supplicant" | grep -q "32-bit LSB.*MIPS.*statically linked, stripped"
file "$OUT/wpa_cli" | grep -q "32-bit LSB.*MIPS.*statically linked, stripped"
qemu-mipsel-static "$OUT/wpa_supplicant" -v | sed -n '1p'
qemu-mipsel-static "$OUT/wpa_cli" -v | sed -n '1p'
echo "== OK: $OUT/wpa_supplicant ($(stat -c %s "$OUT/wpa_supplicant") B), wpa_cli ($(stat -c %s "$OUT/wpa_cli") B)"

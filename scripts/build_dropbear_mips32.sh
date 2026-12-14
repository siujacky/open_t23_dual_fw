#!/bin/bash
# SPDX-License-Identifier: MIT
# Build Dropbear 2026.94 (static musl, MIPS32r1, Ed25519 key-only SSH) for Ingenic T23N Dual-Lens.
set -euo pipefail

VER=2026.94
SHA256=e098034a843699200c8c977a991fff73159735bf795d5f72ef672c41a6b1ae81
KEY_FPR=F7347EF2EE2E07A267628CA944931494F29C6773
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
REF="${CCTV_REF:-/mnt/c/cctv-1-fuss-cam}"
OUT="$REPO/build/dropbear"
REF_DB="$REF/sdimage/dropbear"
DL_CACHE="$HOME/cctv-dropbear/dl"
Z="${ZIG_VENV:-$HOME/cctv-zig-0.17.1}"
[ -x "$Z/bin/python" ] || Z="$HOME/cctv-zig"
PROGRAMS="dropbear dropbearkey scp"

[ -x "$Z/bin/python" ] || { echo "ERROR: zig venv missing"; exit 1; }
mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-dropbear.XXXXXX")
trap 'rm -rf "$W"' EXIT
mkdir -p "$W/dl" "$W/tools" "$W/src"

cat > "$W/tools/zcc" <<EOF
#!/bin/sh
exec "$Z/bin/python" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 "\$@"
EOF
chmod +x "$W/tools/zcc"
for t in ar ranlib; do
  printf '#!/bin/sh\nexec "%s/bin/python" -m ziglang %s "$@"\n' "$Z" "$t" > "$W/tools/z$t"
  chmod +x "$W/tools/z$t"
done

if [ -f "$DL_CACHE/dropbear-$VER.tar.bz2" ] && [ -f "$DL_CACHE/dropbear-$VER.tar.bz2.asc" ]; then
  cp "$DL_CACHE/dropbear-$VER.tar.bz2" "$DL_CACHE/dropbear-$VER.tar.bz2.asc" "$W/dl/"
else
  (cd "$W/dl" && curl -fsSLO "https://matt.ucc.asn.au/dropbear/releases/dropbear-$VER.tar.bz2" && \
   curl -fsSLO "https://matt.ucc.asn.au/dropbear/releases/dropbear-$VER.tar.bz2.asc")
fi
(cd "$W/dl" && echo "$SHA256  dropbear-$VER.tar.bz2" | sha256sum -c -)

G="$W/gnupg"; mkdir -m 700 "$G"
gpg --homedir "$G" --batch --quiet --import "$REF_DB/dropbear-signing-key.asc"
status=$(gpg --homedir "$G" --batch --status-fd 1 --verify "$W/dl/dropbear-$VER.tar.bz2.asc" "$W/dl/dropbear-$VER.tar.bz2" 2>/dev/null || true)
echo "$status" | grep -qE "^\[GNUPG:\] VALIDSIG .* $KEY_FPR\$" || { echo "ERROR: GPG signature verification failed"; exit 1; }
gpgconf --homedir "$G" --kill gpg-agent 2>/dev/null || true

tar -xjf "$W/dl/dropbear-$VER.tar.bz2" -C "$W/src"
S="$W/src/dropbear-$VER"
cp "$REF_DB/localoptions.h" "$S/localoptions.h"
cd "$S"

CFLAGS="-Os -ffunction-sections -fdata-sections -Wno-unused-command-line-argument" \
LDFLAGS="-Wl,--gc-sections" \
./configure --host=mipsel-linux-musl --build=x86_64-linux-gnu \
  CC="$W/tools/zcc" AR="$W/tools/zar" RANLIB="$W/tools/zranlib" \
  --enable-static --enable-bundled-libtom --disable-zlib --disable-pam --disable-shadow \
  --disable-lastlog --disable-utmp --disable-utmpx --disable-wtmp --disable-wtmpx \
  --disable-loginfunc --disable-pututline --disable-pututxline > "$W/configure.log" 2>&1 \
  || { tail -n 30 "$W/configure.log"; exit 1; }

make -s -j"$(nproc)" PROGRAMS="$PROGRAMS" MULTI=1 > "$W/make.log" 2>&1 || { tail -n 40 "$W/make.log"; exit 1; }
rm -f dropbearmulti
make -s PROGRAMS="$PROGRAMS" MULTI=1 LDFLAGS="-Wl,--gc-sections -Wl,--build-id=none -static -s" >> "$W/make.log" 2>&1 \
  || { tail -n 40 "$W/make.log"; exit 1; }
cp dropbearmulti "$OUT/dropbear"

file "$OUT/dropbear" | grep -q "32-bit LSB.*MIPS.*statically linked, stripped"
mkdir -p "$W/bin"
for p in dropbear dropbearkey scp; do ln -sf "$OUT/dropbear" "$W/bin/$p"; done
qemu-mipsel-static "$W/bin/dropbear" -V 2>&1
qemu-mipsel-static "$W/bin/dropbearkey" -t ed25519 -f "$W/test_ed25519.key" >/dev/null
rm -f "$W/test_ed25519.key"
echo "== OK: $OUT/dropbear ($(stat -c %s "$OUT/dropbear") B, key-only SSH, MIPS32r1 static musl)"

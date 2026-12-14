#!/bin/bash
# SPDX-License-Identifier: GPL-2.0-only
# Build hardened BusyBox 1.38.0 (static musl, MIPS32r1 little-endian) for Ingenic T23N Dual-Lens (O-KAM QC6).
set -euo pipefail

VER=1.38.0
PINNED_SHA256=34f9ea6ff8636f2c9241153b9114eefa9e65674a45318ae1ef95bb5f31c53bb2
export KCONFIG_NOTIMESTAMP=1
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$SCRIPT_DIR/.." && pwd)
OUT="$REPO/build/busybox"
DL_CACHE="$HOME/cctv-bb/dl"
Z="${ZIG_VENV:-$HOME/cctv-zig-0.17.1}"
[ -x "$Z/bin/python" ] || Z="$HOME/cctv-zig"

[ -x "$Z/bin/python" ] || { echo "ERROR: zig venv missing"; exit 1; }
mkdir -p "$HOME/.cache" "$OUT"
W=$(mktemp -d "$HOME/.cache/t23dual-bb.XXXXXX")
trap 'rm -rf "$W"' EXIT
mkdir -p "$W/tools" "$W/dl"

cat > "$W/tools/zcc" <<EOF
#!/bin/sh
exec "$Z/bin/python" -m ziglang cc -target mipsel-linux-musleabi -mcpu=mips32 "\$@"
EOF
cat > "$W/tools/zar" <<EOF
#!/bin/sh
exec "$Z/bin/python" -m ziglang ar "\$@"
EOF
chmod +x "$W/tools/zcc" "$W/tools/zar"

if [ -f "$DL_CACHE/busybox-$VER.tar.bz2" ]; then
  cp "$DL_CACHE/busybox-$VER.tar.bz2" "$W/dl/"
else
  (cd "$W/dl" && curl -fsSLO "https://busybox.net/downloads/busybox-$VER.tar.bz2")
fi
(cd "$W/dl" && printf '%s  busybox-%s.tar.bz2\n' "$PINNED_SHA256" "$VER" | sha256sum -c -)
tar -xjf "$W/dl/busybox-$VER.tar.bz2" -C "$W"
cd "$W/busybox-$VER"

make -s defconfig >/dev/null
DENY=" FEATURE_WGET_HTTPS FEATURE_WGET_OPENSSL FEATURE_PREFER_APPLETS FEATURE_SH_STANDALONE \
FEATURE_SUID FEATURE_SUID_CONFIG FEATURE_SUID_CONFIG_BITS FEATURE_SUID_CONFIG_QUIET \
FEATURE_UTMP FEATURE_WTMP FEATURE_SYSTEMD FEATURE_HTTPD_BASIC_AUTH FEATURE_TLS_SHA1 FEATURE_NTPD_SERVER "
DEFFEAT=$(sed -n 's/^CONFIG_\(\(FEATURE\|ASH\)_[A-Z0-9_]*\)=y$/\1/p' .config)
make -s allnoconfig >/dev/null
enable() { for o in "$@"; do sed -i "s/^# CONFIG_$o is not set$/CONFIG_$o=y/" .config; grep -q "^CONFIG_$o=" .config || echo "CONFIG_$o=y" >> .config; done; }

# Hardened applet set: NO telnetd, NO ftpd, NO tftpd, NO httpd, NO nc, NO inetd, NO dnsd, NO login/getty, NO wget
enable BUSYBOX FEATURE_INSTALLER FLOAT_DURATION STATIC LFS SHOW_USAGE FEATURE_VERBOSE_USAGE LONG_OPTS FEATURE_DEVPTS FEATURE_PIDFILE \
  SH_IS_ASH ASH ASH_OPTIMIZE_FOR_SIZE ASH_INTERNAL_GLOB ASH_BASH_COMPAT ASH_JOB_CONTROL ASH_ALIAS \
  ASH_GETOPTS ASH_ECHO ASH_PRINTF ASH_TEST ASH_CMDCMD ASH_EXPAND_PRMT FEATURE_SH_MATH \
  FEATURE_EDITING FEATURE_TAB_COMPLETION FEATURE_EDITING_SAVEHISTORY \
  BASENAME CAT CHMOD CHOWN CP CUT DATE DD DF DIRNAME DU ECHO ENV EXPR FALSE HEAD ID INSTALL LN LS \
  MD5SUM SHA256SUM MKDIR MKNOD MKTEMP MV NICE PRINTENV PRINTF PWD READLINK REALPATH RM RMDIR SEQ \
  SLEEP FEATURE_FANCY_SLEEP SORT STAT SYNC TAIL FEATURE_FANCY_TAIL TEE TEST TEST1 TEST2 TIMEOUT \
  TOUCH TR TRUE UNAME UNIQ WC YES FEATURE_DATE_ISOFMT FEATURE_DATE_COMPAT FEATURE_LS_FILETYPES \
  FEATURE_LS_FOLLOWLINKS FEATURE_LS_RECURSIVE FEATURE_LS_SORTFILES FEATURE_LS_TIMESTAMPS \
  FEATURE_LS_USERNAME FEATURE_HUMAN_READABLE CMP \
  AWK SED VI FEATURE_VI_COLON FEATURE_VI_SEARCH FEATURE_VI_SETOPTS \
  FIND FEATURE_FIND_PRINT0 FEATURE_FIND_MTIME FEATURE_FIND_PERM FEATURE_FIND_TYPE FEATURE_FIND_EXEC \
  FEATURE_FIND_SIZE FEATURE_FIND_NOT FEATURE_FIND_PATHS FEATURE_FIND_MAXDEPTH GREP EGREP FGREP \
  FEATURE_GREP_CONTEXT XARGS \
  INIT LINUXRC FEATURE_USE_INITTAB FEATURE_KILL_REMOVED FEATURE_INIT_SCTTY HALT POWEROFF REBOOT \
  INSMOD RMMOD LSMOD \
  DMESG HEXDUMP HD MDEV FEATURE_MDEV_CONF FEATURE_MDEV_EXEC MOUNT FEATURE_MOUNT_FLAGS FEATURE_MOUNT_LOOP \
  FEATURE_MOUNT_FSTAB LOSETUP UMOUNT FEATURE_UMOUNT_ALL MOUNTPOINT MORE \
  DEVMEM LESS MKSWAP SWAPON SWAPOFF FLASH_ERASEALL FLASHCP \
  IFCONFIG FEATURE_IFCONFIG_STATUS FEATURE_IFCONFIG_HW FEATURE_IFCONFIG_BROADCAST_PLUS ROUTE PING \
  NETSTAT FEATURE_NETSTAT_WIDE FEATURE_NETSTAT_PRG HOSTNAME UDHCPC UDHCPD FEATURE_UDHCP_PORT NTPD \
  FREE KILL KILLALL PIDOF PS FEATURE_PS_WIDE TOP UPTIME WATCH WATCHDOG BB_SYSCTL LSOF SVLOGD
run_oldconfig() {
  local rc=0
  set +o pipefail
  yes "" 2>/dev/null | make -s oldconfig >/dev/null
  rc=${PIPESTATUS[1]}
  set -o pipefail
  [ "$rc" -eq 0 ] || { echo "ERROR: BusyBox make oldconfig failed (rc=$rc)"; exit 1; }
}
run_oldconfig
for f in $DEFFEAT; do case "$DENY" in *" $f "*) ;; *) enable "$f" ;; esac; done
setval() { sed -i "s|^CONFIG_$1=.*|CONFIG_$1=$2|" .config; grep -q "^CONFIG_$1=" .config || echo "CONFIG_$1=$2" >> .config; }
setval FEATURE_EDITING_HISTORY 64
setval FEATURE_LESS_MAXLINES 9999999
setval UDHCPC_SLACK_FOR_BUGGY_SERVERS 80
setval UDHCPC_DEFAULT_SCRIPT '"/etc/udhcpc-lan.script"'
setval PID_FILE_PATH '"/var/run"'
setval INIT_TERMINAL_TYPE '"linux"'
run_oldconfig

for f in FEATURE_CMDLINE_MODULE_OPTIONS FEATURE_IFCONFIG_STATUS FEATURE_MOUNT_FLAGS SH_IS_ASH FLASH_ERASEALL FLASHCP MKSWAP SWAPON; do
  grep -q "^CONFIG_$f=y" .config || { echo "ERROR: $f missing"; exit 1; }
done
if grep -Eq '^CONFIG_(TELNETD|FTPD|TFTPD|HTTPD|NC|NETCAT|INETD|DNSD|DHCPRELAY|LOGIN|GETTY|SU|PASSWD|SSL_CLIENT|SENDMAIL|WGET)=y' .config; then
  echo "ERROR: disallowed server/login/wget applet enabled"; exit 1
fi

make -s -j"$(nproc)" CC="$W/tools/zcc" AR="$W/tools/zar" HOSTCC=gcc STRIP=true \
     EXTRA_LDFLAGS="-static -s -Wl,--build-id=none" busybox_unstripped > "$W/make.log" 2>&1 \
     || { tail -n 40 "$W/make.log"; exit 1; }
test -x busybox_unstripped
cp busybox_unstripped "$OUT/busybox"
cp .config "$OUT/busybox.config"

file "$OUT/busybox" | grep -q "32-bit LSB.*MIPS.*statically linked, stripped"
qemu-mipsel-static "$OUT/busybox" --list-full > "$OUT/applets.txt"
for p in bin/sh sbin/init linuxrc bin/mount sbin/mdev bin/mknod sbin/ifconfig sbin/udhcpc usr/sbin/udhcpd usr/sbin/ntpd usr/sbin/svlogd sbin/watchdog usr/sbin/flash_eraseall usr/sbin/flashcp sbin/devmem; do
  grep -qx "$p" "$OUT/applets.txt" || { echo "ERROR: $p missing"; exit 1; }
done
echo "== OK: $OUT/busybox ($(stat -c %s "$OUT/busybox") B, $(wc -l < "$OUT/applets.txt") applets, MIPS32r1 static musl)"

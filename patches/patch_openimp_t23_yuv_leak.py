#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Patch Lu-Fi/openimp src/t23/openimp_t23_yuv.c:
Fix per-frame heap memory leak in IMP_Encoder_YuvEncode() native Helix path.

OpenIMP_T30_HelixEncode() allocates both the HWStreamBuffer descriptor and its
heap bitstream payload (stream->virt_addr with stream->phys_addr == 0). The
bound channel path (codec-t40.c) frees both in ReleaseStream, but the unbound
IMP_Encoder_YuvEncode() wrapper copied stream->virt_addr into encOut->outAddr
and returned without freeing stream->virt_addr or stream (~25 KB/frame leaked,
exhausting 42 MiB T23 RAM in ~90 s during Side-by-Side dual-lens streaming).
"""
import pathlib
import sys


TARGET = """        if (result == 0) {
            memcpy(encOut->outAddr, (const void *)(uintptr_t)stream->virt_addr,
                   stream->length);
            encOut->outLen = stream->length;
        }
        pthread_mutex_unlock(&encoder->lock);
        return result == 0 ? 0 : -1;"""

REPLACEMENT = """        if (result == 0) {
            memcpy(encOut->outAddr, (const void *)(uintptr_t)stream->virt_addr,
                   stream->length);
            encOut->outLen = stream->length;
        }
        if (stream) {
            if (stream->virt_addr != 0 && stream->phys_addr == 0)
                free((void *)(uintptr_t)stream->virt_addr);
            free(stream);
        }
        pthread_mutex_unlock(&encoder->lock);
        return result == 0 ? 0 : -1;"""


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write("Usage: patch_openimp_t23_yuv_leak.py <path/to/openimp_t23_yuv.c>\n")
        return 2
    p = pathlib.Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")
    if "if (stream->virt_addr != 0 && stream->phys_addr == 0)" in src:
        print(f"[SKIP] {p} already patched for native Helix YuvEncode stream leak")
        return 0
    cnt = src.count(TARGET)
    if cnt != 1:
        sys.stderr.write(f"ERROR: expected 1 anchor match in {p}, got {cnt}\n")
        return 1
    p.write_text(src.replace(TARGET, REPLACEMENT, 1), encoding="utf-8", newline="\n")
    print(f"[OK] Patched {p}: freed HWStreamBuffer + payload in IMP_Encoder_YuvEncode()")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

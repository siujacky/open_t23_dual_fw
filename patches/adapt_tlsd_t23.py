#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
adapt_tlsd_t23.py - Harden cctv-tlsd WebSocket proxying for open-t23-dual:
  - Wait for full HTTP upgrade headers (\r\n\r\n) on GET /ws/ requests too,
    strip spoofed X-CCTV-Peer/X-CCTV-Internal headers, and inject the HMAC-SHA256
    signed X-CCTV-Peer header so cctv-mediad enforces MAX_WS_PER_IP per real client IP.
"""
import pathlib
import sys


def rep(src: str, old: str, new: str, label: str) -> str:
    n = src.count(old)
    if n != 1:
        raise SystemExit(f"ERROR: adapt_tlsd_t23 anchor mismatch ({label}): found {n}")
    return src.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write("usage: adapt_tlsd_t23.py <path/to/cctv_tlsd.c>\n")
        return 2
    p = pathlib.Path(sys.argv[1])
    s = p.read_text(encoding="utf-8")

    s = rep(
        s,
        '    c->is_ws = (c->c2b_n >= 8 && !memcmp(c->c2b, "GET /ws/", 8));\n'
        '    if (!c->is_ws) {\n'
        '        if (rewrite_http_peer_headers(c) != 0) { conn_close(c); return; }\n'
        '    }\n',
        '    c->is_ws = (c->c2b_n >= 8 && !memcmp(c->c2b, "GET /ws/", 8));\n'
        '    if (rewrite_http_peer_headers(c) != 0) { conn_close(c); return; }\n',
        "rewrite_peer_on_ws",
    )
    s = rep(
        s,
        '                int fast_route = (c->c2b_n >= 12 && !memcmp(c->c2b, "GET /ca.crt ", 12)) ||\n'
        '                                 (c->c2b_n >= 8 && !memcmp(c->c2b, "GET /ws/", 8));\n',
        '                int fast_route = (c->c2b_n >= 12 && !memcmp(c->c2b, "GET /ca.crt ", 12));\n',
        "wait_ws_headers",
    )

    p.write_text(s, encoding="utf-8", newline="\n")
    print(f"[OK] adapt_tlsd_t23.py patched {p}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

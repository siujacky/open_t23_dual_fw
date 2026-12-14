#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
adapt_mediad_t23.py - Clean adaptation of cctv-1-fuss-cam cctv_mediad.c
for open-t23-dual (Ingenic T23N Dual-Lens, 42 MiB Linux RAM).
  - Keeps password requirement on /ws/talk consistent with onvifd & Web UI.
  - Verifies HMAC-SHA256 signed X-CCTV-Peer from cctv-tlsd on 127.0.0.1 loopback
    and enforces MAX_WS_PER_IP against the real remote client IP (eliminating
    the loopback MAX_WS_PER_IP DoS bypass for WSS clients).
"""
import pathlib
import sys


def rep(src: str, old: str, new: str, label: str) -> str:
    n = src.count(old)
    if n != 1:
        raise SystemExit(f"ERROR: adapt_mediad_t23 anchor mismatch ({label}): found {n}")
    return src.replace(old, new, 1)


PEER_VERIFY_HELPER = """
/* open-t23-dual: verify HMAC-SHA256 X-CCTV-Peer injected by cctv-tlsd on loopback */
static uint8_t g_t23_peer_key[32];
static int     g_t23_peer_key_ok = 0;
static int64_t g_t23_peer_key_chk = 0;

static void t23_hmac_sha256(const uint8_t key[32], const void *msg, size_t mlen, uint8_t out[32]) {
    uint8_t kpad[64];
    memset(kpad, 0x36, 64);
    for (int i = 0; i < 32; i++) kpad[i] ^= key[i];
    sha256_ctx c;
    sha256_init(&c);
    sha256_update(&c, kpad, 64);
    sha256_update(&c, msg, mlen);
    uint8_t inner[32];
    sha256_final(&c, inner);
    memset(kpad, 0x5c, 64);
    for (int i = 0; i < 32; i++) kpad[i] ^= key[i];
    sha256_init(&c);
    sha256_update(&c, kpad, 64);
    sha256_update(&c, inner, 32);
    sha256_final(&c, out);
    memset(kpad, 0, sizeof kpad);
    memset(inner, 0, sizeof inner);
}

static void t23_resolve_ws_peer(struct client *c, const char *req) {
    if (c->peer.s_addr != htonl(INADDR_LOOPBACK)) return;
    char hdr[160] = "";
    if (!find_hdr(req, "X-CCTV-Peer", hdr, sizeof hdr) || !hdr[0]) return;
    int64_t now = now_ms();
    if (!g_t23_peer_key_ok || now - g_t23_peer_key_chk > 10000) {
        g_t23_peer_key_chk = now;
        const char *kp = getenv("CCTV_PEER_KEY");
        if (!kp || !kp[0]) kp = "/run/cctv_peer.key";
        uint8_t kb[33];
        if (read_all(kp, kb, sizeof kb, NULL) == 32) {
            memcpy(g_t23_peer_key, kb, 32);
            g_t23_peer_key_ok = 1;
        }
        memset(kb, 0, sizeof kb);
    }
    if (!g_t23_peer_key_ok) return;
    char ip[40] = "", hex[80] = "";
    long long ts = 0;
    if (sscanf(hdr, "%39s %lld %79s", ip, &ts, hex) != 3 || strlen(hex) != 64) return;
    long long now_s = (long long)(now / 1000);
    if (ts < now_s - 60 || ts > now_s + 60) return;
    struct in_addr real_ip;
    if (inet_pton(AF_INET, ip, &real_ip) != 1) return;
    char msg[96];
    int mn = snprintf(msg, sizeof msg, "peer:%s:%lld", ip, ts);
    if (mn <= 0 || (size_t)mn >= sizeof msg) return;
    uint8_t mac[32];
    char want[65];
    t23_hmac_sha256(g_t23_peer_key, msg, (size_t)mn, mac);
    hex_encode(mac, 32, want);
    memset(mac, 0, sizeof mac);
    if (ct_equal(want, hex, 64)) c->peer = real_ip;
}
"""


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write("usage: adapt_mediad_t23.py <path/to/cctv_mediad.c>\n")
        return 2
    p = pathlib.Path(sys.argv[1])
    s = p.read_text(encoding="utf-8")

    s = rep(
        s,
        '    int feed_idx = want == CK_WS_AUDIO ? FEED_AUDIO : q && strstr(q, "stream=hd") ? FEED_HD : FEED_SD;\n',
        '    t23_resolve_ws_peer(c, req);\n'
        '    int feed_idx = want == CK_WS_AUDIO ? FEED_AUDIO : q && strstr(q, "stream=hd") ? FEED_HD : FEED_SD;\n',
        "resolve_ws_peer_before_limit",
    )
    s = rep(
        s,
        'static void client_handle_http(struct client *c) {\n',
        PEER_VERIFY_HELPER + '\nstatic void client_handle_http(struct client *c) {\n',
        "inject_peer_verify_helper",
    )

    p.write_text(s, encoding="utf-8", newline="\n")
    print(f"[OK] adapt_mediad_t23.py patched {p} (HMAC X-CCTV-Peer MAX_WS_PER_IP enforcement)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
adapt_rtspd_t23.py - Self-contained open-t23-dual adaptation of upstream vf_rtspd.c
(zero external cross-repo patch dependencies):
  1. Path-only HD/hd stream_of() matching (ignores hostname).
  2. Queue sizing from actual ring max_frame (saves ~5 MiB RAM on 64 MiB T23N).
  3. Loopback per-IP allowance (up to 8 on 127.0.0.1 so cctv-mediad HD+View+Audio+Talk coexist).
  4. Live G.711 mu-law microphone audio track (track2, PT=0 PCMU/8000) reading /run/vf/ring/mic.pcmu.
  5. ONVIF 2-way audio backchannel (Require: www.onvif.org/ver20/backchannel, track3 a=sendonly)
     bridging incoming RTP PCMU/PCMA frames via /run/vf/audio/talk.sock.
"""
import pathlib
import sys


def rep(src: str, old: str, new: str, label: str) -> str:
    n = src.count(old)
    if n != 1:
        raise SystemExit(f"ERROR: adapt_rtspd_t23 anchor mismatch ({label}): found {n}")
    return src.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        sys.stderr.write("usage: adapt_rtspd_t23.py <path/to/vf_rtspd.c>\n")
        return 2
    p = pathlib.Path(sys.argv[1])
    s = p.read_text(encoding="utf-8")

    # 1. Include vf_audio.h and update version + connection limits
    s = rep(
        s,
        '#include "../../include/vf_events.h"\n',
        '#include "../../include/vf_events.h"\n#include "../../include/vf_audio.h"\n',
        "include_vf_audio",
    )
    s = rep(
        s,
        '#define VERSION      "0.1.1"\n#define REALM        "cctv-sd"\n#define MAX_CONN     10\n',
        '#define VERSION      "0.2.0-t23dual"\n#define REALM        "open-t23-dual"\n#define MAX_CONN     14\n',
        "version_max_conn",
    )

    # 2. Extend struct sess with video/audio/backchannel track state
    s = rep(
        s,
        """enum { ST_VIEW = 0, ST_MAIN = 1 };
enum { S_INIT = 0, S_READY, S_PENDING, S_PLAYING };

struct sess {
    int used, stream, state, tcp;
    char id[17];
    int ch_rtp, ch_rtcp;
    int udp_rtp, udp_rtcp;
    uint16_t sport;
    struct sockaddr_in dst_rtp, dst_rtcp;
    struct vf_ring_r r;
    int ring_open, wait_key;
    struct rtp_state rtp;""",
        """enum { ST_VIEW = 0, ST_MAIN = 1 };
enum { TRK_VIDEO = 0, TRK_AUDIO = 2, TRK_BACK = 3 };
enum { S_INIT = 0, S_READY, S_PENDING, S_PLAYING };

struct sess {
    int used, stream, state, tcp;
    int has_v, has_a, has_back;
    char id[17];
    int ch_rtp, ch_rtcp;
    int udp_rtp, udp_rtcp;
    uint16_t sport;
    struct sockaddr_in dst_rtp, dst_rtcp;
    struct vf_ring_r r;
    int ring_open, wait_key;
    struct rtp_state rtp;
    int a_tcp, ch_a_rtp, ch_a_rtcp;
    int a_udp_rtp, a_udp_rtcp;
    uint16_t a_sport;
    struct sockaddr_in a_dst_rtp, a_dst_rtcp;
    struct vf_ring_r ar;
    int a_ring_open, a_sent_first;
    uint64_t a_retry_ms;
    struct rtp_state a_rtp;
    uint32_t a_frames;
    int ch_back_rtp, ch_back_rtcp;
    int talk_fd, talk_started;
    uint32_t talker_id;
    uint16_t talk_seq;""",
        "struct_sess",
    )

    # 3. Reset helper + sess_end + conn_close with audio & talk-back teardown
    s = rep(
        s,
        """static void sess_end(struct sess *s)
{
    if (!s->used)
        return;
    if (s->ring_open)
        vf_ring_close_r(&s->r);
    if (s->udp_rtp >= 0) close(s->udp_rtp);
    if (s->udp_rtcp >= 0) close(s->udp_rtcp);
    if (S.verbose)
        logf_("session %s ended: %u frames, %llu bytes, %u dropped (%u while lagging)", s->id, s->frames,
              (unsigned long long)s->bytes, s->drops, s->lag_drops);
    bq_free_all(&s->uq);
    memset(s, 0, sizeof *s);
    s->udp_rtp = s->udp_rtcp = -1;
}

static void conn_close(struct conn *c)
{
    if (!c->used)
        return;
    sess_end(&c->s);
    close(c->fd);
    bq_free_all(&c->q);
    memset(c, 0, sizeof *c);
    c->s.udp_rtp = c->s.udp_rtcp = -1;
}""",
        """static void sess_init_fds(struct sess *s)
{
    s->udp_rtp = s->udp_rtcp = -1;
    s->a_udp_rtp = s->a_udp_rtcp = -1;
    s->talk_fd = -1;
}

static void sess_end(struct sess *s)
{
    if (!s->used)
        return;
    if (s->ring_open)
        vf_ring_close_r(&s->r);
    if (s->a_ring_open)
        vf_ring_close_r(&s->ar);
    if (s->talk_fd >= 0) {
        if (s->talk_started) {
            struct vf_talk_hdr th;
            memset(&th, 0, sizeof th);
            th.magic = VF_TALK_MAGIC;
            th.version = VF_TALK_VERSION;
            th.codec = VF_KIND_PCMU;
            th.flags = VF_TALK_F_END;
            th.source = VF_TALK_SRC_RTSP;
            th.talker = s->talker_id;
            th.seq = s->talk_seq++;
            th.len = 0;
            (void)vf_talk_send(s->talk_fd, &th, NULL);
        }
        close(s->talk_fd);
    }
    if (s->udp_rtp >= 0) close(s->udp_rtp);
    if (s->udp_rtcp >= 0) close(s->udp_rtcp);
    if (s->a_udp_rtp >= 0) close(s->a_udp_rtp);
    if (s->a_udp_rtcp >= 0) close(s->a_udp_rtcp);
    if (S.verbose)
        logf_("session %s ended: %u vframes, %u aframes, %llu bytes, %u dropped (%u while lagging)", s->id,
              s->frames, s->a_frames, (unsigned long long)s->bytes, s->drops, s->lag_drops);
    bq_free_all(&s->uq);
    memset(s, 0, sizeof *s);
    sess_init_fds(s);
}

static void conn_close(struct conn *c)
{
    if (!c->used)
        return;
    sess_end(&c->s);
    close(c->fd);
    bq_free_all(&c->q);
    memset(c, 0, sizeof *c);
    sess_init_fds(&c->s);
}""",
        "sess_end_conn_close",
    )

    # 4. Audio ring open helper + maxf fix
    s = rep(
        s,
        """static int ring_open_for(struct sess *s)
{
    char p[128];
    if (vf_ring_path(p, sizeof p, s->stream == ST_MAIN ? VF_RING_MAIN : VF_RING_VIEW) != 0)
        return -1;
    if (vf_ring_open(&s->r, p) != 0)
        return -1;
    s->ring_open = 1;
    vf_ring_seek(&s->r, VF_SEEK_NEXT);
    s->wait_key = 1;
    return 0;
}""",
        """static int ring_open_for(struct sess *s)
{
    char p[128];
    if (vf_ring_path(p, sizeof p, s->stream == ST_MAIN ? VF_RING_MAIN : VF_RING_VIEW) != 0)
        return -1;
    if (vf_ring_open(&s->r, p) != 0)
        return -1;
    s->ring_open = 1;
    vf_ring_seek(&s->r, VF_SEEK_NEXT);
    s->wait_key = 1;
    return 0;
}

static int audio_ring_open_for(struct sess *s)
{
    char p[128];
    if (vf_ring_path(p, sizeof p, VF_RING_MIC) != 0)
        return -1;
    if (vf_ring_open(&s->ar, p) != 0)
        return -1;
    s->a_ring_open = 1;
    vf_ring_seek(&s->ar, VF_SEEK_NEXT);
    return 0;
}

static int audio_ring_available(void)
{
    char p[128];
    return vf_ring_path(p, sizeof p, VF_RING_MIC) == 0 && access(p, R_OK) == 0;
}

static int talk_sock_available(void)
{
    char p[128];
    return vf_path(p, sizeof p, VF_SUB_AUDIO, VF_TALK_SOCK) == 0 && access(p, F_OK) == 0;
}""",
        "audio_ring_helpers",
    )

    s = rep(
        s,
        "    uint32_t maxf = s->stream == ST_MAIN ? VF_RING_MAIN_MAXF : VF_RING_VIEW_MAXF;",
        "    uint32_t maxf = s->r.max_frame ? s->r.max_frame : (s->stream == ST_MAIN ? VF_RING_MAIN_MAXF : VF_RING_VIEW_MAXF);",
        "stream_queues_maxf",
    )

    # 5. Path-only stream_of + track_of + Require header parser + generic udp_pair_fds
    s = rep(
        s,
        'static int stream_of(const char *url) { return strstr(url, "HD") || strstr(url, "hd") ? ST_MAIN : ST_VIEW; }',
        """static int stream_of(const char *url)
{
    const char *p = strstr(url, "://");
    p = p ? strchr(p + 3, '/') : url;
    return p && (strstr(p, "HD") || strstr(p, "hd")) ? ST_MAIN : ST_VIEW;
}

static int track_of(const char *url)
{
    const char *p = strstr(url, "://");
    p = p ? strchr(p + 3, '/') : url;
    if (!p) p = url;
    const char *q = strchr(p, '?');
    size_t plen = q ? (size_t)(q - p) : strlen(p);
    while (plen > 0 && p[plen - 1] == '/') plen--;
    if (plen >= 7 && !memcmp(p + plen - 7, "/track3", 7)) return TRK_BACK;
    if (plen >= 7 && !memcmp(p + plen - 7, "/track2", 7)) return TRK_AUDIO;
    if (plen == 6 && !memcmp(p, "track3", 6)) return TRK_BACK;
    if (plen == 6 && !memcmp(p, "track2", 6)) return TRK_AUDIO;
    return TRK_VIDEO;
}

static int check_require(const char *req, char *unsup, size_t un)
{
    char v[512];
    if (!hdr_get(req, "Require", v, sizeof v))
        return 0;
    int back = 0;
    char *save = NULL;
    for (char *tok = strtok_r(v, ",", &save); tok; tok = strtok_r(NULL, ",", &save)) {
        while (*tok == ' ' || *tok == '\\t') tok++;
        size_t l = strlen(tok);
        while (l && (tok[l - 1] == ' ' || tok[l - 1] == '\\t')) tok[--l] = 0;
        if (!*tok) continue;
        if (!strcasecmp(tok, "www.onvif.org/ver20/backchannel")) {
            back = 1;
        } else {
            snprintf(unsup, un, "%.200s", tok);
            return -1;
        }
    }
    return back;
}""",
        "stream_and_track_of",
    )

    s = rep(
        s,
        """static int udp_pair(struct sess *s)
{
    for (int p = UDP_BASE; p < UDP_BASE + 2 * 32; p += 2) {
        int a = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        int b = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        struct sockaddr_in sa = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_ANY) };
        sa.sin_port = htons((uint16_t)p);
        int ok = a >= 0 && b >= 0 && bind(a, (struct sockaddr *)&sa, sizeof sa) == 0;
        sa.sin_port = htons((uint16_t)(p + 1));
        ok = ok && bind(b, (struct sockaddr *)&sa, sizeof sa) == 0;
        if (ok) {
            int sz = 512 * 1024;
            setsockopt(a, SOL_SOCKET, SO_SNDBUF, &sz, sizeof sz);
            s->udp_rtp = a;
            s->udp_rtcp = b;
            s->sport = (uint16_t)p;
            return 0;
        }
        if (a >= 0) close(a);
        if (b >= 0) close(b);
    }
    return -1;
}""",
        """static int udp_pair_fds(int *rtp_fd, int *rtcp_fd, uint16_t *sport, int sndbuf)
{
    for (int p = UDP_BASE; p < UDP_BASE + 2 * 64; p += 2) {
        int a = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        int b = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
        struct sockaddr_in sa = { .sin_family = AF_INET, .sin_addr.s_addr = htonl(INADDR_ANY) };
        sa.sin_port = htons((uint16_t)p);
        int ok = a >= 0 && b >= 0 && bind(a, (struct sockaddr *)&sa, sizeof sa) == 0;
        sa.sin_port = htons((uint16_t)(p + 1));
        ok = ok && bind(b, (struct sockaddr *)&sa, sizeof sa) == 0;
        if (ok) {
            setsockopt(a, SOL_SOCKET, SO_SNDBUF, &sndbuf, sizeof sndbuf);
            *rtp_fd = a;
            *rtcp_fd = b;
            *sport = (uint16_t)p;
            return 0;
        }
        if (a >= 0) close(a);
        if (b >= 0) close(b);
    }
    return -1;
}

static int udp_pair(struct sess *s)
{
    return udp_pair_fds(&s->udp_rtp, &s->udp_rtcp, &s->sport, 512 * 1024);
}""",
        "udp_pair_fds",
    )

    # 6. Upgrade handle_request: Require backchannel, SDP audio+backchannel, multi-track SETUP, audio/back PLAY
    s = rep(
        s,
        """    if (hdr_get(req, "Require", v, sizeof v)) {
        char ex[300];
        snprintf(ex, sizeof ex, "Unsupported: %.200s\\r\\n", v);
        reply(c, 551, "Option not supported", cseq, ex, NULL);
        return;
    }""",
        """    char unsup[220] = "";
    int req_back = check_require(req, unsup, sizeof unsup);
    if (req_back < 0) {
        char ex[300];
        snprintf(ex, sizeof ex, "Unsupported: %.200s\\r\\n", unsup);
        reply(c, 551, "Option not supported", cseq, ex, NULL);
        return;
    }
    if (req_back > 0 && !talk_sock_available()) {
        reply(c, 551, "Option not supported", cseq, "Unsupported: www.onvif.org/ver20/backchannel\\r\\n", NULL);
        return;
    }""",
        "require_backchannel",
    )

    s = rep(
        s,
        """        if (rtp_h264_sdp(sdp, sizeof sdp, rnd32(), ip, d.sps_len ? d.sps : NULL, d.sps_len, d.pps_len ? d.pps : NULL,
                         d.pps_len, d.width, d.height, d.fps_den ? d.fps_num / d.fps_den : 20) < 0) {
            reply(c, 500, "Internal Server Error", cseq, NULL, NULL);
            return;
        }
        size_t ul = strlen(url);""",
        """        if (rtp_h264_sdp(sdp, sizeof sdp, rnd32(), ip, d.sps_len ? d.sps : NULL, d.sps_len, d.pps_len ? d.pps : NULL,
                         d.pps_len, d.width, d.height, d.fps_den ? d.fps_num / d.fps_den : 15) < 0) {
            reply(c, 500, "Internal Server Error", cseq, NULL, NULL);
            return;
        }
        if (audio_ring_available()) {
            size_t sl = strlen(sdp);
            int an = snprintf(sdp + sl, sizeof sdp - sl,
                     "m=audio 0 RTP/AVP 0\\r\\n"
                     "a=rtpmap:0 PCMU/8000\\r\\n"
                     "a=recvonly\\r\\n"
                     "a=control:track2\\r\\n");
            if (an < 0 || sl + (size_t)an >= sizeof sdp) {
                reply(c, 500, "Internal Server Error", cseq, NULL, NULL);
                return;
            }
        }
        if (req_back && talk_sock_available()) {
            size_t sl = strlen(sdp);
            int bn = snprintf(sdp + sl, sizeof sdp - sl,
                     "m=audio 0 RTP/AVP 0\\r\\n"
                     "a=rtpmap:0 PCMU/8000\\r\\n"
                     "a=sendonly\\r\\n"
                     "a=control:track3\\r\\n");
            if (bn < 0 || sl + (size_t)bn >= sizeof sdp) {
                reply(c, 500, "Internal Server Error", cseq, NULL, NULL);
                return;
            }
        }
        size_t ul = strlen(url);""",
        "describe_sdp_audio_back",
    )

    s = rep(
        s,
        """    if (!strcmp(method, "SETUP")) {
        char tr[256];
        if (!hdr_get(req, "Transport", tr, sizeof tr)) {
            reply(c, 400, "Bad Request", cseq, NULL, NULL);
            return;
        }
        if (s->used) {
            reply(c, 459, "Aggregate Operation Not Allowed", cseq, NULL, NULL);
            return;
        }
        if (playing_count() >= S.max_play) {
            reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
            return;
        }
        int st = stream_of(url);
        if (st == ST_VIEW && c->described && !strstr(url, "/live/"))   /* relative "track0": the described one */
            st = c->desc_stream;
        memset(s, 0, sizeof *s);
        s->udp_rtp = s->udp_rtcp = -1;
        s->stream = st;
        char ex[400];
        const char *il = strstr(tr, "interleaved=");
        if (strstr(tr, "RTP/AVP/TCP") || il) {
            int a = 0, b = 1;
            if (il)
                sscanf(il + 12, "%d-%d", &a, &b);
            if (a < 0 || a > 254 || b < 0 || b > 255) {
                reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                return;
            }
            s->tcp = 1;
            s->ch_rtp = a;
            s->ch_rtcp = b;
            snprintf(ex, sizeof ex, "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\\r\\n", a, b);
        } else {
            const char *cp = strstr(tr, "client_port=");
            int a = 0, b = 0;
            if (!S.udp_ok || !cp || sscanf(cp + 12, "%d-%d", &a, &b) < 1 || a <= 0 || a > 65534) {
                reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                return;
            }
            if (b <= 0) b = a + 1;
            if (udp_pair(s) != 0) {
                reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
                return;
            }
            s->dst_rtp = c->peer;
            s->dst_rtp.sin_port = htons((uint16_t)a);
            s->dst_rtcp = c->peer;
            s->dst_rtcp.sin_port = htons((uint16_t)b);
            snprintf(ex, sizeof ex, "Transport: RTP/AVP;unicast;client_port=%d-%d;server_port=%u-%u\\r\\n", a, b, s->sport,
                     s->sport + 1);
        }
        uint32_t r1 = rnd32(), r2 = rnd32();
        snprintf(s->id, sizeof s->id, "%08x%08x", r1, r2);
        s->rtp.ssrc = rnd32();
        s->rtp.seq = (uint16_t)rnd32();
        s->rtp.ts_offset = rnd32();
        s->used = 1;
        s->state = S_READY;
        s->alive_ms = now;
        S.sessions_total++;
        size_t l = strlen(ex);
        snprintf(ex + l, sizeof ex - l, "Session: %s;timeout=60\\r\\n", s->id);
        reply(c, 200, "OK", cseq, ex, NULL);
        return;
    }
    if (!strcmp(method, "PLAY")) {
        if (!s->used || !hdr_get(req, "Session", v, sizeof v) || strncmp(v, s->id, 16)) {
            reply(c, 454, "Session Not Found", cseq, NULL, NULL);
            return;
        }
        if (s->state == S_PLAYING) {
            char ex[64];
            snprintf(ex, sizeof ex, "Session: %s\\r\\n", s->id);
            reply(c, 200, "OK", cseq, ex, NULL);
            return;
        }
        if (!s->ring_open && ring_open_for(s) != 0) {
            reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
            return;
        }
        if (stream_queues(c, s) != 0) {
            logf_("%s: no memory for the stream queue", inet_ntoa(c->peer.sin_addr));
            reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
            return;
        }
        vf_ring_seek(&s->r, VF_SEEK_NEXT);
        s->wait_key = 1;
        s->state = S_PENDING;                       /* answered with the first IDR (RTP-Info) */
        s->play_ms = now;
        s->pend_cseq = cseq;
        snprintf(s->pend_url, sizeof s->pend_url, "%.199s", url);
        return;
    }""",
        """    if (!strcmp(method, "SETUP")) {
        char tr[256];
        if (!hdr_get(req, "Transport", tr, sizeof tr)) {
            reply(c, 400, "Bad Request", cseq, NULL, NULL);
            return;
        }
        int trk = track_of(url);
        int is_agg = 0;
        if (s->used) {
            if (!hdr_get(req, "Session", v, sizeof v) || strncmp(v, s->id, 16) ||
                (v[16] != '\\0' && v[16] != ';' && v[16] != ' ')) {
                reply(c, 459, "Aggregate Operation Not Allowed", cseq, NULL, NULL);
                return;
            }
            if (s->state != S_READY) {
                reply(c, 455, "Method Not Valid in This State", cseq, NULL, NULL);
                return;
            }
            if ((trk == TRK_VIDEO && s->has_v) || (trk == TRK_AUDIO && s->has_a) || (trk == TRK_BACK && s->has_back)) {
                reply(c, 459, "Aggregate Operation Not Allowed", cseq, NULL, NULL);
                return;
            }
            is_agg = 1;
        } else {
            if (playing_count() >= S.max_play) {
                reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
                return;
            }
            int st = stream_of(url);
            if (st == ST_VIEW && c->described && !strstr(url, "/live/"))
                st = c->desc_stream;
            memset(s, 0, sizeof *s);
            sess_init_fds(s);
            s->stream = st;
        }
        char ex[400];
        const char *il = strstr(tr, "interleaved=");
        int is_tcp = (strstr(tr, "RTP/AVP/TCP") != NULL) || (il != NULL);
        if (trk == TRK_BACK) {
            if (!talk_sock_available()) {
                if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
                return;
            }
            if (!is_tcp) {
                if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                return;
            }
            int a = is_agg ? 4 : 0, b = is_agg ? 5 : 1;
            if (il) {
                int nil = sscanf(il + 12, "%d-%d", &a, &b);
                if (nil == 1) b = a + 1;
                if (nil < 1) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                    return;
                }
            }
            if (a < 0 || a > 254 || b < 0 || b > 255 || a == b ||
                (s->has_v && s->tcp && (a == s->ch_rtp || a == s->ch_rtcp || b == s->ch_rtp || b == s->ch_rtcp)) ||
                (s->has_a && s->a_tcp && (a == s->ch_a_rtp || a == s->ch_a_rtcp || b == s->ch_a_rtp || b == s->ch_a_rtcp))) {
                if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                return;
            }
            int tfd = vf_talk_open();
            if (tfd < 0) {
                if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
                return;
            }
            if (!is_agg) s->tcp = 1;
            s->has_back = 1;
            s->ch_back_rtp = a;
            s->ch_back_rtcp = b;
            s->talk_fd = tfd;
            s->talker_id = rnd32();
            if (!s->talker_id) s->talker_id = 1;
            s->talk_seq = 0;
            s->talk_started = 0;
            snprintf(ex, sizeof ex, "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\\r\\n", a, b);
        } else if (trk == TRK_AUDIO) {
            if (!audio_ring_available()) {
                if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
                return;
            }
            if (is_tcp) {
                int a = is_agg ? 2 : 0, b = is_agg ? 3 : 1;
                if (il) {
                    int nil = sscanf(il + 12, "%d-%d", &a, &b);
                    if (nil == 1) b = a + 1;
                    if (nil < 1) {
                        if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                        reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                        return;
                    }
                }
                if (a < 0 || a > 254 || b < 0 || b > 255 || a == b ||
                    (s->has_v && s->tcp && (a == s->ch_rtp || a == s->ch_rtcp || b == s->ch_rtp || b == s->ch_rtcp)) ||
                    (s->has_back && (a == s->ch_back_rtp || a == s->ch_back_rtcp || b == s->ch_back_rtp || b == s->ch_back_rtcp))) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                    return;
                }
                if (!is_agg) s->tcp = 1;
                s->a_tcp = 1;
                s->ch_a_rtp = a;
                s->ch_a_rtcp = b;
                snprintf(ex, sizeof ex, "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\\r\\n", a, b);
            } else {
                const char *cp = strstr(tr, "client_port=");
                int a = 0, b = 0;
                int np = cp ? sscanf(cp + 12, "%d-%d", &a, &b) : 0;
                if (np == 1) b = a + 1;
                if (!S.udp_ok || np < 1 || a <= 0 || a > 65534 || b <= 0 || b > 65535) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                    return;
                }
                if (udp_pair_fds(&s->a_udp_rtp, &s->a_udp_rtcp, &s->a_sport, 64 * 1024) != 0) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
                    return;
                }
                s->a_tcp = 0;
                s->a_dst_rtp = c->peer;
                s->a_dst_rtp.sin_port = htons((uint16_t)a);
                s->a_dst_rtcp = c->peer;
                s->a_dst_rtcp.sin_port = htons((uint16_t)b);
                snprintf(ex, sizeof ex, "Transport: RTP/AVP;unicast;client_port=%d-%d;server_port=%u-%u\\r\\n",
                         a, b, s->a_sport, s->a_sport + 1);
            }
            s->has_a = 1;
            s->a_rtp.ssrc = rnd32();
            s->a_rtp.seq = (uint16_t)rnd32();
            s->a_rtp.ts_offset = rnd32();
        } else {
            if (is_tcp) {
                int a = 0, b = 1;
                if (il) {
                    int nil = sscanf(il + 12, "%d-%d", &a, &b);
                    if (nil == 1) b = a + 1;
                    if (nil < 1) {
                        if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                        reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                        return;
                    }
                }
                if (a < 0 || a > 254 || b < 0 || b > 255 || a == b ||
                    (s->has_a && s->a_tcp && (a == s->ch_a_rtp || a == s->ch_a_rtcp || b == s->ch_a_rtp || b == s->ch_a_rtcp)) ||
                    (s->has_back && (a == s->ch_back_rtp || a == s->ch_back_rtcp || b == s->ch_back_rtp || b == s->ch_back_rtcp))) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                    return;
                }
                s->tcp = 1;
                s->ch_rtp = a;
                s->ch_rtcp = b;
                snprintf(ex, sizeof ex, "Transport: RTP/AVP/TCP;unicast;interleaved=%d-%d\\r\\n", a, b);
            } else {
                const char *cp = strstr(tr, "client_port=");
                int a = 0, b = 0;
                int np = cp ? sscanf(cp + 12, "%d-%d", &a, &b) : 0;
                if (np == 1) b = a + 1;
                if (!S.udp_ok || np < 1 || a <= 0 || a > 65534 || b <= 0 || b > 65535) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 461, "Unsupported Transport", cseq, NULL, NULL);
                    return;
                }
                if (udp_pair(s) != 0) {
                    if (!is_agg) { memset(s, 0, sizeof *s); sess_init_fds(s); }
                    reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
                    return;
                }
                s->tcp = 0;
                s->dst_rtp = c->peer;
                s->dst_rtp.sin_port = htons((uint16_t)a);
                s->dst_rtcp = c->peer;
                s->dst_rtcp.sin_port = htons((uint16_t)b);
                snprintf(ex, sizeof ex, "Transport: RTP/AVP;unicast;client_port=%d-%d;server_port=%u-%u\\r\\n", a, b, s->sport,
                         s->sport + 1);
            }
            s->has_v = 1;
            s->rtp.ssrc = rnd32();
            s->rtp.seq = (uint16_t)rnd32();
            s->rtp.ts_offset = rnd32();
        }
        if (!is_agg) {
            uint32_t r1 = rnd32(), r2 = rnd32();
            snprintf(s->id, sizeof s->id, "%08x%08x", r1, r2);
            s->used = 1;
            s->state = S_READY;
            S.sessions_total++;
        }
        s->alive_ms = now;
        size_t l = strlen(ex);
        snprintf(ex + l, sizeof ex - l, "Session: %s;timeout=60\\r\\n", s->id);
        reply(c, 200, "OK", cseq, ex, NULL);
        return;
    }
    if (!strcmp(method, "PLAY")) {
        if (!s->used || !hdr_get(req, "Session", v, sizeof v) || strncmp(v, s->id, 16) ||
            (v[16] != '\\0' && v[16] != ';' && v[16] != ' ')) {
            reply(c, 454, "Session Not Found", cseq, NULL, NULL);
            return;
        }
        if (s->state == S_PLAYING) {
            char ex[64];
            snprintf(ex, sizeof ex, "Session: %s\\r\\n", s->id);
            reply(c, 200, "OK", cseq, ex, NULL);
            return;
        }
        if (s->state == S_PENDING) {
            reply(c, 455, "Method Not Valid in This State", cseq, NULL, NULL);
            return;
        }
        if (s->has_a && !s->a_ring_open) {
            if (audio_ring_open_for(s) != 0 && !s->has_v) {
                reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
                return;
            }
        }
        if (!s->has_v) {
            char ex[128];
            snprintf(ex, sizeof ex, "Session: %s\\r\\nRange: npt=now-\\r\\n", s->id);
            reply(c, 200, "OK", cseq, ex, NULL);
            s->state = S_PLAYING;
            s->play_ms = now;
            s->alive_ms = now;
            if (s->a_ring_open)
                vf_ring_seek(&s->ar, VF_SEEK_NEXT);
            return;
        }
        if (!s->ring_open && ring_open_for(s) != 0) {
            reply(c, 503, "Service Unavailable", cseq, NULL, NULL);
            return;
        }
        if (stream_queues(c, s) != 0) {
            logf_("%s: no memory for the stream queue", inet_ntoa(c->peer.sin_addr));
            reply(c, 453, "Not Enough Bandwidth", cseq, NULL, NULL);
            return;
        }
        vf_ring_seek(&s->r, VF_SEEK_NEXT);
        if (s->a_ring_open)
            vf_ring_seek(&s->ar, VF_SEEK_NEXT);
        s->wait_key = 1;
        s->state = S_PENDING;
        s->play_ms = now;
        s->pend_cseq = cseq;
        snprintf(s->pend_url, sizeof s->pend_url, "%.199s", url);
        return;
    }""",
        "setup_and_play_multi_track",
    )

    # 7. Add pump_audio() and guard video pump with s->has_v
    s = rep(
        s,
        """/* frames from the ring to one session; returns 1 when something was sent */
static int pump(struct conn *c, struct sess *s, uint64_t now)
{
    if (!s->ring_open) {
        if (ring_open_for(s) != 0)
            return 0;
    }
    int sent = 0;""",
        """static int pump_audio(struct conn *c, struct sess *s, uint64_t now)
{
    if (!s->has_a || s->state != S_PLAYING)
        return 0;
    if (!s->a_ring_open) {
        if (now < s->a_retry_ms)
            return 0;
        if (audio_ring_open_for(s) != 0) {
            s->a_retry_ms = now + 1000u;
            return 0;
        }
    }
    static uint8_t abuf[VF_RING_MIC_MAXF];
    static uint8_t apkt[12 + VF_RING_MIC_MAXF];
    int sent = 0;
    for (int n = 0; n < 8; n++) {
        struct vf_frame f;
        int k = vf_ring_read(&s->ar, &f, abuf, sizeof abuf);
        if (k == 0)
            break;
        if (k == VF_RING_E_GONE) {
            vf_ring_close_r(&s->ar);
            s->a_ring_open = 0;
            break;
        }
        if (k == VF_RING_E_OVERRUN || k < 0)
            continue;
        if (s->a_tcp) {
            q_flush(c);
            if (4u + 12u + (uint32_t)k + Q_HEADROOM / 2u > q_free(c)) {
                s->drops++;
                break;
            }
        }
        uint32_t ts = (uint32_t)f.pts + s->a_rtp.ts_offset;
        uint16_t seq = s->a_rtp.seq++;
        int marker = (!s->a_sent_first || (f.flags & VF_FF_DISCONT)) ? 1 : 0;
        apkt[0] = 0x80;
        apkt[1] = (uint8_t)((marker ? 0x80 : 0) | 0);
        apkt[2] = (uint8_t)(seq >> 8);
        apkt[3] = (uint8_t)seq;
        apkt[4] = (uint8_t)(ts >> 24);
        apkt[5] = (uint8_t)(ts >> 16);
        apkt[6] = (uint8_t)(ts >> 8);
        apkt[7] = (uint8_t)ts;
        apkt[8] = (uint8_t)(s->a_rtp.ssrc >> 24);
        apkt[9] = (uint8_t)(s->a_rtp.ssrc >> 16);
        apkt[10] = (uint8_t)(s->a_rtp.ssrc >> 8);
        apkt[11] = (uint8_t)s->a_rtp.ssrc;
        memcpy(apkt + 12, abuf, (size_t)k);
        uint16_t plen = (uint16_t)(12 + k);
        if (s->a_tcp) {
            uint8_t h[4] = { '$', (uint8_t)s->ch_a_rtp, (uint8_t)(plen >> 8), (uint8_t)plen };
            q_put(c, h, 4);
            q_put(c, apkt, plen);
        } else if (s->a_udp_rtp >= 0) {
            (void)sendto(s->a_udp_rtp, apkt, plen, MSG_DONTWAIT,
                         (struct sockaddr *)&s->a_dst_rtp, sizeof s->a_dst_rtp);
        }
        s->a_sent_first = 1;
        s->a_frames++;
        s->a_rtp.packets++;
        s->a_rtp.octets += (uint64_t)k;
        s->bytes += (uint64_t)k;
        s->alive_ms = now;
        sent = 1;
    }
    return sent;
}

static void send_audio_rtcp_sr(struct conn *c, struct sess *s, uint64_t now)
{
    if (!s->has_a || !s->a_sent_first) return;
    uint8_t b[64];
    struct timespec rt;
    clock_gettime(CLOCK_REALTIME, &rt);
    uint32_t ntp_s = (uint32_t)rt.tv_sec + 2208988800u;
    uint32_t ntp_f = (uint32_t)(((uint64_t)rt.tv_nsec << 32) / 1000000000u);
    uint32_t ts = (uint32_t)((vf_mono_us() * 8u) / 1000u) + s->a_rtp.ts_offset;
#define PA32(o, v) do { b[o] = (uint8_t)((v) >> 24); b[o + 1] = (uint8_t)((v) >> 16); b[o + 2] = (uint8_t)((v) >> 8); b[o + 3] = (uint8_t)(v); } while (0)
    b[0] = 0x80; b[1] = 200; b[2] = 0; b[3] = 6;
    PA32(4, s->a_rtp.ssrc); PA32(8, ntp_s); PA32(12, ntp_f); PA32(16, ts);
    PA32(20, s->a_rtp.packets); PA32(24, (uint32_t)s->a_rtp.octets);
    b[28] = 0x81; b[29] = 202; b[30] = 0; b[31] = 4;
    PA32(32, s->a_rtp.ssrc);
    b[36] = 1; b[37] = 7; memcpy(b + 38, "cctv-sd", 7); b[45] = 0; b[46] = 0; b[47] = 0;
#undef PA32
    if (s->a_tcp) {
        uint8_t h[4] = { '$', (uint8_t)s->ch_a_rtcp, 0, 48 };
        if (q_free(c) >= 52 + Q_HEADROOM / 4) {
            q_put(c, h, 4);
            q_put(c, b, 48);
        }
    } else if (s->a_udp_rtcp >= 0) {
        (void)sendto(s->a_udp_rtcp, b, 48, MSG_DONTWAIT, (struct sockaddr *)&s->a_dst_rtcp, sizeof s->a_dst_rtcp);
    }
    (void)now;
}

static int pump(struct conn *c, struct sess *s, uint64_t now)
{
    int sent = 0;
    if (!s->has_v) {
        sent = pump_audio(c, s, now);
        if (s->state == S_PLAYING && now - s->sr_ms >= 5000) {
            send_audio_rtcp_sr(c, s, now);
            s->sr_ms = now;
        }
        return sent;
    }
    if (!s->ring_open) {
        if (ring_open_for(s) != 0)
            return pump_audio(c, s, now);
    }""",
        "pump_audio_and_video",
    )

    s = rep(
        s,
        """    if (s->state == S_PLAYING && now - s->sr_ms >= 5000)
        send_rtcp_sr(c, s, now);
    return sent;""",
        """    if (s->state == S_PLAYING && now - s->sr_ms >= 5000) {
        send_rtcp_sr(c, s, now);
        send_audio_rtcp_sr(c, s, now);
    }
    if (s->has_a && s->state == S_PLAYING)
        sent |= pump_audio(c, s, now);
    return sent;""",
        "pump_tail_audio",
    )

    s = rep(
        s,
        """    if (!strcmp(method, "PAUSE")) {
        if (s->used)
            s->state = S_READY;
        reply(c, 200, "OK", cseq, NULL, NULL);
        return;
    }""",
        """    if (!strcmp(method, "PAUSE")) {
        if (!s->used || !hdr_get(req, "Session", v, sizeof v) || strncmp(v, s->id, 16) ||
            (v[16] != '\\0' && v[16] != ';' && v[16] != ' ')) {
            reply(c, 454, "Session Not Found", cseq, NULL, NULL);
            return;
        }
        s->state = S_READY;
        if (s->talk_fd >= 0 && s->talk_started) {
            struct vf_talk_hdr th;
            memset(&th, 0, sizeof th);
            th.magic = VF_TALK_MAGIC;
            th.version = VF_TALK_VERSION;
            th.codec = VF_KIND_PCMU;
            th.flags = VF_TALK_F_END;
            th.source = VF_TALK_SRC_RTSP;
            th.talker = s->talker_id;
            th.seq = s->talk_seq++;
            th.len = 0;
            (void)vf_talk_send(s->talk_fd, &th, NULL);
            s->talk_started = 0;
        }
        reply(c, 200, "OK", cseq, NULL, NULL);
        return;
    }""",
        "pause_end_backchannel",
    )

    # 8. Interleaved backchannel RTP input -> vf_talk_send()
    s = rep(
        s,
        """        if (c->in[0] == '$') {                       /* interleaved data from the client (RTCP RR) */
            if (c->in_len < 4)
                break;
            size_t l = 4u + ((size_t)(uint8_t)c->in[2] << 8 | (uint8_t)c->in[3]);
            if (c->in_len < l)
                break;
            if (c->s.used && (uint8_t)c->in[1] == c->s.ch_rtcp)
                c->s.alive_ms = now;
            memmove(c->in, c->in + l, c->in_len - l);
            c->in_len -= l;
            continue;
        }""",
        """        if (c->in[0] == '$') {                       /* interleaved data (RTCP RR or ONVIF backchannel RTP) */
            if (c->in_len < 4)
                break;
            size_t plen = ((size_t)(uint8_t)c->in[2] << 8) | (uint8_t)c->in[3];
            size_t l = 4u + plen;
            if (l > IN_MAX) {
                c->closing = 1;
                break;
            }
            if (c->in_len < l)
                break;
            uint8_t ch = (uint8_t)c->in[1];
            if (c->s.used) {
                if ((c->s.has_v && ch == (uint8_t)c->s.ch_rtcp) ||
                    (c->s.has_a && ch == (uint8_t)c->s.ch_a_rtcp) ||
                    (c->s.has_back && ch == (uint8_t)c->s.ch_back_rtcp))
                    c->s.alive_ms = now;
                if (c->s.has_back && c->s.state == S_PLAYING && c->s.talk_fd >= 0 &&
                    ch == (uint8_t)c->s.ch_back_rtp && plen > 12) {
                    c->s.alive_ms = now;
                    const uint8_t *pkt = (const uint8_t *)c->in + 4;
                    if ((pkt[0] >> 6) == 2) {
                        size_t off = 12u + (size_t)(pkt[0] & 0x0fu) * 4u;
                        int rtp_ok = (off <= plen);
                        if (rtp_ok && (pkt[0] & 0x10u)) {
                            if (off + 4u > plen) rtp_ok = 0;
                            else {
                                size_t ext_len = 4u + (size_t)(((uint16_t)pkt[off + 2] << 8) | pkt[off + 3]) * 4u;
                                if (ext_len > plen - off) rtp_ok = 0;
                                else off += ext_len;
                            }
                        }
                        size_t end = plen;
                        if (rtp_ok && (pkt[0] & 0x20u)) {
                            if (end <= off) rtp_ok = 0;
                            else {
                                size_t pad = pkt[end - 1];
                                if (pad == 0 || pad > end - off) rtp_ok = 0;
                                else end -= pad;
                            }
                        }
                        uint8_t pt = pkt[1] & 0x7fu;
                        uint8_t codec = (pt == 0) ? VF_KIND_PCMU : (pt == 8 ? VF_KIND_PCMA : 0);
                        if (rtp_ok && codec && end > off) {
                            const uint8_t *pl = pkt + off;
                            size_t rem = end - off;
                            while (rem > 0) {
                                size_t chunk = rem > VF_TALK_MAX_PAYLOAD ? VF_TALK_MAX_PAYLOAD : rem;
                                struct vf_talk_hdr th;
                                memset(&th, 0, sizeof th);
                                th.magic = VF_TALK_MAGIC;
                                th.version = VF_TALK_VERSION;
                                th.codec = codec;
                                th.flags = c->s.talk_started ? 0 : VF_TALK_F_START;
                                th.source = VF_TALK_SRC_RTSP;
                                th.talker = c->s.talker_id;
                                th.seq = c->s.talk_seq;
                                th.len = (uint16_t)chunk;
                                if (vf_talk_send(c->s.talk_fd, &th, pl) == 0) {
                                    c->s.talk_seq++;
                                    c->s.talk_started = 1;
                                }
                                pl += chunk;
                                rem -= chunk;
                            }
                        }
                    }
                }
            }
            memmove(c->in, c->in + l, c->in_len - l);
            c->in_len -= l;
            c->in[c->in_len] = 0;
            continue;
        }""",
        "conn_input_backchannel",
    )

    # 9. Init all session fds in main() & accept(), allow up to 8 local loopback conns, poll audio UDP RTCP
    s = rep(
        s,
        """    for (int i = 0; i < MAX_CONN; i++)
        S.c[i].s.udp_rtp = S.c[i].s.udp_rtcp = -1;""",
        """    for (int i = 0; i < MAX_CONN; i++)
        sess_init_fds(&S.c[i].s);""",
        "main_init_fds",
    )

    s = rep(
        s,
        """        struct pollfd pf[1 + 2 * MAX_CONN];
        int who[1 + 2 * MAX_CONN], n = 0, active = 0;""",
        """        struct pollfd pf[1 + 3 * MAX_CONN];
        int who[1 + 3 * MAX_CONN], n = 0, active = 0;""",
        "pollfd_size",
    )

    s = rep(
        s,
        """            if (cn->s.used && cn->s.udp_rtcp >= 0) {
                pf[n].fd = cn->s.udp_rtcp;
                pf[n].events = POLLIN;
                who[n++] = 1000 + i;
            }""",
        """            if (cn->s.used && cn->s.udp_rtcp >= 0) {
                pf[n].fd = cn->s.udp_rtcp;
                pf[n].events = POLLIN;
                who[n++] = 1000 + i;
            }
            if (cn->s.used && cn->s.a_udp_rtcp >= 0) {
                pf[n].fd = cn->s.a_udp_rtcp;
                pf[n].events = POLLIN;
                who[n++] = 2000 + i;
            }""",
        "poll_audio_udp_rtcp",
    )

    s = rep(
        s,
        """                if (same >= MAX_PER_IP) {            /* R14: one address cannot take every slot */""",
        """                int ip_lim = (pa.sin_addr.s_addr == htonl(INADDR_LOOPBACK)) ? 8 : MAX_PER_IP;
                if (same >= ip_lim) {                /* R14: one address cannot take every slot */""",
        "loopback_per_ip",
    )

    s = rep(
        s,
        """                memset(cn, 0, sizeof *cn);
                cn->s.udp_rtp = cn->s.udp_rtcp = -1;""",
        """                memset(cn, 0, sizeof *cn);
                sess_init_fds(&cn->s);""",
        "accept_init_fds",
    )

    s = rep(
        s,
        """            if (who[k] >= 1000) {                    /* RTCP from a UDP client: alive */
                struct conn *cn = &S.c[who[k] - 1000];
                if (!cn->used || !cn->s.used || cn->s.udp_rtcp != pf[k].fd)
                    continue;                        /* closed (or replaced) earlier in this pass */
                uint8_t tmp[1500];
                while (recv(pf[k].fd, tmp, sizeof tmp, MSG_DONTWAIT) > 0)
                    cn->s.alive_ms = now;
                continue;
            }""",
        """            if (who[k] >= 2000) {                    /* audio RTCP from a UDP client: alive */
                struct conn *cn = &S.c[who[k] - 2000];
                if (!cn->used || !cn->s.used || cn->s.a_udp_rtcp != pf[k].fd)
                    continue;
                uint8_t tmp[1500];
                while (recv(pf[k].fd, tmp, sizeof tmp, MSG_DONTWAIT) > 0)
                    cn->s.alive_ms = now;
                continue;
            }
            if (who[k] >= 1000) {                    /* RTCP from a UDP client: alive */
                struct conn *cn = &S.c[who[k] - 1000];
                if (!cn->used || !cn->s.used || cn->s.udp_rtcp != pf[k].fd)
                    continue;                        /* closed (or replaced) earlier in this pass */
                uint8_t tmp[1500];
                while (recv(pf[k].fd, tmp, sizeof tmp, MSG_DONTWAIT) > 0)
                    cn->s.alive_ms = now;
                continue;
            }""",
        "handle_audio_udp_rtcp",
    )

    s = rep(s, "    S.max_play = 6;\n", "    S.max_play = 10;\n", "raise_max_play_10")
    s = rep(
        s,
        """                    (cn->s.used && !cn->s.tcp && now - cn->s.alive_ms > SESS_TIMEOUT) ||  /* R2: no RR, no request */
                    (cn->q.len && now - cn->tx_ms > SESS_TIMEOUT)) {                       /* TCP: not read for 60 s */""",
        """                    (cn->s.used && ((cn->s.has_v && !cn->s.tcp) || (cn->s.has_a && !cn->s.a_tcp)) &&
                     now - cn->s.alive_ms > SESS_TIMEOUT) ||                               /* R2: UDP no RR, no request */
                    (cn->s.used && !cn->s.has_v && (cn->s.has_back || cn->s.has_a) &&
                     now - cn->s.alive_ms > SESS_TIMEOUT) ||                              /* idle TCP backchannel/audio */
                    (cn->q.len && now - cn->tx_ms > SESS_TIMEOUT)) {                       /* TCP: not read for 60 s */""",
        "timeout_idle_backchannel_session",
    )
    s = rep(
        s,
        's->used ? (s->stream == ST_MAIN ? "main" : "view") : "-"',
        's->used ? (s->has_v ? (s->stream == ST_MAIN ? "main" : "view") : (s->has_back ? "talk" : "audio")) : "-"',
        "status_stream_label",
    )

    p.write_text(s, encoding="utf-8", newline="\n")
    print(f"[OK] adapt_rtspd_t23.py patched {p} (self-contained, 0.2.0-t23dual)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

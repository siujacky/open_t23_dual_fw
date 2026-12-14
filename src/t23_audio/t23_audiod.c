/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_audiod.c - Clean-room GPL-2.0-or-later full-duplex 2-way audio daemon
 * for Ingenic T23N Dual-Lens (O-KAM QC6, audio.ko T23 AMIC /dev/dsp ABI).
 *
 *  1. Microphone AI producer (thread):
 *     Opens /dev/dsp O_RDONLY, configures 8 kHz S16LE mono (OEM InputAigain=25),
 *     runs DC-blocking HPF + soft-limited software gain + echo ducking while
 *     speaker talkback is active, encodes ITU-T G.711 mu-law (20 ms / 160 B),
 *     and publishes to VFR1 ring $VF_RUNDIR/ring/mic.pcmu (consumed by vf-rtspd
 *     track2 & cctv-mediad /ws/audio).
 *  2. Speaker AO talkback consumer (thread):
 *     Binds SOCK_DGRAM Unix socket $VF_RUNDIR/audio/talk.sock (0600 root-only),
 *     validates struct vf_talk_hdr datagrams (PCMU, PCMA, S16LE @ 8 kHz mono),
 *     enforces single-talker arbitration + 1000 ms idle release, acquires
 *     /run/t23/audio.lock only while a talk burst is active (cooperating cleanly
 *     with t23-audio voice prompts & siren), and plays 20 ms fragments on
 *     /dev/dsp O_WRONLY (OEM OutputAigain=28, Speaker PA PB31/GPIO 63).
 *
 * Strictly zero shell execution. Supports --self-test for host ASan/UBSan and
 * qemu-mipsel-static E2E verification without /dev/dsp hardware.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include "t23_audio_ao.h"
#include "t23_dual_hw_map.h"
#include "vf_audio.h"
#include "vf_ring.h"

#define T23_VF_CONF_DEFAULT "/mnt/persist/cctv/vf.conf"
#define T23_MIC_RING_SLOTS  256u
#define T23_MIC_RING_CAP    (48u << 10)
#define T23_TALK_PCM_CAP    4096u /* 512 ms @ 8 kHz */
#define T23_DUCK_TAIL_MS    250ULL
#define T23_MIC_SOFT_GAIN   3.5f  /* ~+11 dB software boost matching OEM InputBaseVol */

static volatile sig_atomic_t g_stop = 0;
static uint64_t g_spk_active_ms = 0;

struct aud_cfg {
    int mic_en;
    int mic_gain;
    int talk_en;
    int spk_vol;
    uint64_t last_load_ms;
};

static pthread_mutex_t g_cfg_mu = PTHREAD_MUTEX_INITIALIZER;
static struct aud_cfg g_cfg = {
    .mic_en = 1,
    .mic_gain = (int)T23_AI_DEFAULT_GAIN,
    .talk_en = 1,
    .spk_vol = 90,
    .last_load_ms = 0,
};

static void on_sig(int sig) {
    (void)sig;
    g_stop = 1;
}

static void sleep_ms(uint32_t ms) {
    struct timespec ts;
    ts.tv_sec = (time_t)(ms / 1000u);
    ts.tv_nsec = (long)((ms % 1000u) * 1000000u);
    nanosleep(&ts, NULL);
}

static const char *vf_conf_path(void) {
    const char *p = getenv("T23_VF_CONF");
    return (p && p[0]) ? p : T23_VF_CONF_DEFAULT;
}

static void cfg_reload_if_due(uint64_t now_ms, struct aud_cfg *out) {
    pthread_mutex_lock(&g_cfg_mu);
    if (g_cfg.last_load_ms == 0 || (now_ms >= g_cfg.last_load_ms && now_ms - g_cfg.last_load_ms >= 2000u)) {
        g_cfg.last_load_ms = now_ms ? now_ms : 1u;
        int mic_en = 1, mic_gain = (int)T23_AI_DEFAULT_GAIN, talk_en = 1, spk_vol = 90;
        FILE *f = fopen(vf_conf_path(), "r");
        if (f) {
            char line[256];
            while (fgets(line, sizeof line, f)) {
                size_t len = strlen(line);
                if (len > 0 && line[len - 1] != '\n') {
                    int ch;
                    while ((ch = fgetc(f)) != EOF && ch != '\n') {}
                }
                while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r' ||
                                   line[len - 1] == ' ' || line[len - 1] == '\t')) {
                    line[--len] = '\0';
                }
                if (line[0] == '\0' || line[0] == '#') continue;
                char *eq = strchr(line, '=');
                if (!eq) continue;
                *eq++ = '\0';
                char *end = NULL;
                errno = 0;
                long v = strtol(eq, &end, 10);
                if (errno != 0 || end == eq || *end != '\0') continue;
                if (!strcmp(line, "audio.mic")) mic_en = (v != 0);
                else if (!strcmp(line, "audio.mic_gain") && v >= 0 && v <= 31) mic_gain = (int)v;
                else if (!strcmp(line, "audio.talk")) talk_en = (v != 0);
                else if (!strcmp(line, "audio.spk_volume") && v >= 0 && v <= 100) spk_vol = (int)v;
            }
            fclose(f);
        }
        g_cfg.mic_en = mic_en;
        g_cfg.mic_gain = mic_gain;
        g_cfg.talk_en = talk_en;
        g_cfg.spk_vol = spk_vol;
    }
    if (out) *out = g_cfg;
    pthread_mutex_unlock(&g_cfg_mu);
}

static int16_t soft_clip_i32(int32_t v) {
    if (v > 32767) return 32767;
    if (v < -32768) return -32768;
    return (int16_t)v;
}

static uint32_t compute_dbfs_x10(const int16_t *pcm, size_t n) {
    if (!pcm || n == 0) return 900u;
    double sum_sq = 0.0;
    for (size_t i = 0; i < n; i++) {
        double s = (double)pcm[i] / 32768.0;
        sum_sq += s * s;
    }
    double rms = sqrt(sum_sq / (double)n);
    if (rms < 3.1623e-5) return 900u; /* <= -90 dBFS */
    double db = 20.0 * log10(rms);
    if (db >= 0.0) return 0u;
    if (db <= -90.0) return 900u;
    return (uint32_t)(-db * 10.0 + 0.5);
}

/* ---------------- Microphone AI capture (8 kHz S16LE -> VFR1 mic.pcmu) ---------------- */
static int ai_open_hw(int gain) {
    int fd = open(T23_DEV_DSP, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    struct t23_ao_param p;
    p.rate = T23_AO_RATE_8K;
    p.format = T23_AO_FMT_S16;
    p.channel = T23_AO_CHAN_MONO_LEFT;
    if (ioctl(fd, T23_AI_SET_PARAM, &p) != 0) {
        fprintf(stderr, "t23-audiod: AI SET_PARAM failed (%s)\n", strerror(errno));
        close(fd);
        return -1;
    }
    if (ioctl(fd, T23_AI_ENABLE_STREAM, 1) != 0) {
        fprintf(stderr, "t23-audiod: AI ENABLE_STREAM failed (%s)\n", strerror(errno));
        close(fd);
        return -1;
    }
    struct t23_ao_volume vol;
    vol.channel = T23_AO_CHAN_MONO_LEFT;
    vol.gain = (uint32_t)(gain < 0 ? 0 : (gain > 31 ? 31 : gain));
    (void)ioctl(fd, T23_AI_SET_GAIN, &vol);
    return fd;
}

static void ai_close_hw(int fd) {
    if (fd >= 0) {
        (void)ioctl(fd, T23_AI_DISABLE_STREAM, 1);
        close(fd);
    }
}

struct ai_ctx {
    struct vf_ring_w *mic_r;
    int mock_mode;
    uint32_t mock_frames_limit;
    uint32_t frames_pub;
};

static void *ai_thread_fn(void *arg) {
    struct ai_ctx *ctx = (struct ai_ctx *)arg;
    int ai_fd = -1;
    int cur_gain = -1;
    int16_t raw[VF_AUDIO_FRAME_SMP];
    int16_t proc[VF_AUDIO_FRAME_SMP];
    uint8_t ulaw[VF_AUDIO_FRAME_SMP];
    float hpf_x1 = 0.0f, hpf_y1 = 0.0f;
    uint64_t pts = 0;
    uint32_t seq = 0;
    uint32_t consec_err = 0;
    double synth_phase = 0.0;

    while (!g_stop) {
        if (ctx->mock_mode && ctx->mock_frames_limit > 0 && ctx->frames_pub >= ctx->mock_frames_limit)
            break;

        uint64_t now_ms = vf_mono_ms();
        struct aud_cfg cfg;
        cfg_reload_if_due(now_ms, &cfg);

        int got_pcm = 0;
        if (ctx->mock_mode) {
            for (size_t i = 0; i < VF_AUDIO_FRAME_SMP; i++) {
                synth_phase += 2.0 * 3.14159265358979323846 * 440.0 / (double)VF_AUDIO_RATE;
                if (synth_phase > 6.28318530717958647692) synth_phase -= 6.28318530717958647692;
                raw[i] = (int16_t)(sin(synth_phase) * 4000.0);
            }
            got_pcm = 1;
            sleep_ms(5u);
        } else {
            if (ai_fd < 0) {
                ai_fd = ai_open_hw(cfg.mic_gain);
                if (ai_fd < 0) {
                    sleep_ms(500u);
                    vf_ring_heartbeat(ctx->mic_r);
                    continue;
                }
                cur_gain = cfg.mic_gain;
                consec_err = 0;
                fprintf(stderr, "t23-audiod: AI mic active on %s (8000 Hz S16 mono, gain=%d)\n",
                        T23_DEV_DSP, cur_gain);
                fflush(stderr);
            } else if (cfg.mic_gain != cur_gain) {
                struct t23_ao_volume vol;
                vol.channel = T23_AO_CHAN_MONO_LEFT;
                vol.gain = (uint32_t)cfg.mic_gain;
                if (ioctl(ai_fd, T23_AI_SET_GAIN, &vol) == 0)
                    cur_gain = cfg.mic_gain;
            }

            struct t23_ai_timeval tv;
            memset(&tv, 0, sizeof tv);
            struct t23_ai_stream st;
            memset(&st, 0, sizeof st);
            st.data = raw;
            st.size = (uint32_t)sizeof raw;
            st.timestamp = &tv;
            if (ioctl(ai_fd, T23_AI_GET_STREAM, &st) == 0) {
                got_pcm = 1;
                consec_err = 0;
            } else {
                if (errno == EINTR) continue;
                consec_err++;
                if (consec_err >= 25u) {
                    fprintf(stderr, "t23-audiod: AI GET_STREAM errors (%s); reopening %s\n",
                            strerror(errno), T23_DEV_DSP);
                    fflush(stderr);
                    ai_close_hw(ai_fd);
                    ai_fd = -1;
                }
                sleep_ms(20u);
                vf_ring_heartbeat(ctx->mic_r);
                continue;
            }
        }

        if (!got_pcm) continue;

        uint64_t spk_ms = __atomic_load_n(&g_spk_active_ms, __ATOMIC_ACQUIRE);
        int ducked = (spk_ms > 0 && now_ms >= spk_ms && (now_ms - spk_ms) < T23_DUCK_TAIL_MS);
        uint32_t auf = 0u;

        if (!cfg.mic_en) {
            auf |= VF_AUF_MUTED;
            memset(proc, 0, sizeof proc);
            memset(ulaw, 0xFF, sizeof ulaw); /* ITU-T G.711 mu-law digital silence */
        } else {
            float gain = ducked ? (T23_MIC_SOFT_GAIN * 0.0625f) : T23_MIC_SOFT_GAIN;
            if (ducked) auf |= VF_AUF_DUCKED;
            for (size_t i = 0; i < VF_AUDIO_FRAME_SMP; i++) {
                float x = (float)raw[i];
                /* 1st-order DC-blocking high-pass filter (~13 Hz @ 8 kHz) */
                float y = x - hpf_x1 + 0.99f * hpf_y1;
                hpf_x1 = x;
                hpf_y1 = y;
                float boosted = y * gain;
                if (boosted > 32767.0f || boosted < -32768.0f) auf |= VF_AUF_CLIPPED;
                int16_t s = soft_clip_i32((int32_t)boosted);
                proc[i] = s;
                ulaw[i] = vf_ulaw_encode(s);
            }
        }

        struct vf_frame fr;
        memset(&fr, 0, sizeof fr);
        fr.flags = VF_FF_KEY;
        fr.src_seq = ++seq;
        fr.pts = pts;
        fr.mono_us = vf_mono_us();
        fr.meta[0] = VF_AUDIO_FRAME_SMP;
        fr.meta[1] = cfg.mic_en ? compute_dbfs_x10(proc, VF_AUDIO_FRAME_SMP) : 900u;
        fr.meta[2] = auf;
        pts += VF_AUDIO_FRAME_SMP;

        if (vf_ring_put(ctx->mic_r, ulaw, sizeof ulaw, &fr) >= 0)
            ctx->frames_pub++;
        vf_ring_heartbeat(ctx->mic_r);
    }

    ai_close_hw(ai_fd);
    return NULL;
}

/* ---------------- Speaker AO talkback (/run/vf/audio/talk.sock -> /dev/dsp) ---------------- */
struct talk_ctx {
    int sock_fd;
    int mock_mode;
    uint32_t rx_pkts;
    uint32_t played_frags;
};

static int talk_bind_sock(char *out_path, size_t cap) {
    if (vf_mkdirs(VF_SUB_AUDIO, 0755) != 0) return -1;
    if (vf_path(out_path, cap, VF_SUB_AUDIO, VF_TALK_SOCK) != 0) return -1;
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    (void)unlink(out_path);
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof addr);
    addr.sun_family = AF_UNIX;
    if (strlen(out_path) >= sizeof addr.sun_path) {
        close(fd);
        return -1;
    }
    memcpy(addr.sun_path, out_path, strlen(out_path) + 1u);
    if (bind(fd, (struct sockaddr *)&addr, sizeof addr) != 0) {
        close(fd);
        return -1;
    }
    (void)chmod(out_path, 0600);
    int rcvbuf = 64 * 1024;
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &rcvbuf, sizeof rcvbuf);
    return fd;
}

static void talk_finish_burst(struct t23_ao_handle *ao, int *ao_open,
                              int16_t *q, size_t *qn, uint32_t *cur_talker,
                              int abort_now, uint32_t *played_frags) {
    if (!abort_now && *qn > 0 && !*ao_open) {
        if (t23_ao_open_stop(ao, T23_AO_RATE_8K, (int)T23_AO_DEFAULT_GAIN, &g_stop) == 0)
            *ao_open = 1;
    }
    if (*ao_open) {
        int16_t frag[T23_AO_FRAG_SAMPLES_8K];
        while (!abort_now && *qn > 0) {
            size_t take = *qn < T23_AO_FRAG_SAMPLES_8K ? *qn : T23_AO_FRAG_SAMPLES_8K;
            memcpy(frag, q, take * sizeof(int16_t));
            if (take < T23_AO_FRAG_SAMPLES_8K)
                memset(frag + take, 0, (T23_AO_FRAG_SAMPLES_8K - take) * sizeof(int16_t));
            if (t23_ao_write_frag(ao, frag, T23_AO_FRAG_SAMPLES_8K) != 0) break;
            if (played_frags) (*played_frags)++;
            if (*qn > take) memmove(q, q + take, (*qn - take) * sizeof(int16_t));
            *qn -= take;
        }
        if (!abort_now) {
            memset(frag, 0, sizeof frag);
            for (int i = 0; i < 3; i++)
                (void)t23_ao_write_frag(ao, frag, T23_AO_FRAG_SAMPLES_8K);
        }
        t23_ao_close_abort(ao, abort_now);
        *ao_open = 0;
    }
    *qn = 0;
    *cur_talker = 0;
}

static void *talk_thread_fn(void *arg) {
    struct talk_ctx *ctx = (struct talk_ctx *)arg;
    struct t23_ao_handle ao;
    memset(&ao, 0, sizeof ao);
    ao.fd = -1;
    ao.lock_fd = -1;
    int ao_open = 0;
    uint32_t cur_talker = 0;
    uint64_t last_rx_ms = 0;
    int16_t q[T23_TALK_PCM_CAP];
    size_t qn = 0;
    uint8_t dgram[sizeof(struct vf_talk_hdr) + VF_TALK_MAX_PAYLOAD + 16u];

    while (!g_stop) {
        struct pollfd pfd = { .fd = ctx->sock_fd, .events = POLLIN };
        int wait_ms = ao_open ? 20 : 100;
        int pr = poll(&pfd, 1, wait_ms);
        uint64_t now_ms = vf_mono_ms();

        struct aud_cfg cfg;
        cfg_reload_if_due(now_ms, &cfg);

        if (pr > 0 && (pfd.revents & POLLIN)) {
            for (int burst = 0; burst < 16; burst++) {
                ssize_t n = recv(ctx->sock_fd, dgram, sizeof dgram, MSG_DONTWAIT);
                if (n <= 0) break;
                struct vf_talk_hdr hdr;
                const uint8_t *pay = NULL;
                int plen = vf_talk_parse(dgram, (size_t)n, &hdr, &pay);
                if (plen < 0) continue;
                if (!cfg.talk_en) {
                    if (ao_open)
                        talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 1, &ctx->played_frags);
                    continue;
                }

                uint32_t tid = hdr.talker ? hdr.talker : 1u;
                if (cur_talker != 0 && cur_talker != tid) {
                    if (now_ms >= last_rx_ms && (now_ms - last_rx_ms) >= VF_TALK_IDLE_MS) {
                        talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 0, &ctx->played_frags);
                    } else {
                        continue; /* single-talker lock active */
                    }
                }
                cur_talker = tid;
                last_rx_ms = now_ms;
                ctx->rx_pkts++;

                /* Decode payload into PCM S16LE queue */
                size_t samples = 0;
                if (hdr.codec == VF_KIND_PCMU || hdr.codec == VF_KIND_PCMA) {
                    samples = (size_t)plen;
                } else if (hdr.codec == VF_KIND_S16LE) {
                    samples = (size_t)plen / 2u;
                }
                if (samples > 0) {
                    if (qn + samples > T23_TALK_PCM_CAP) {
                        /* Bound latency by keeping the newest audio if sender outpaces 8 kHz */
                        size_t drop = (qn + samples) - T23_TALK_PCM_CAP;
                        if (drop >= qn) qn = 0;
                        else {
                            memmove(q, q + drop, (qn - drop) * sizeof(int16_t));
                            qn -= drop;
                        }
                    }
                    int vol = cfg.spk_vol;
                    if (vol < 0) vol = 0;
                    if (vol > 100) vol = 100;
                    for (size_t i = 0; i < samples && qn < T23_TALK_PCM_CAP; i++) {
                        int16_t s = 0;
                        if (hdr.codec == VF_KIND_PCMU) {
                            s = vf_ulaw_decode(pay[i]);
                        } else if (hdr.codec == VF_KIND_PCMA) {
                            s = vf_alaw_decode(pay[i]);
                        } else {
                            uint16_t lo = pay[i * 2u];
                            uint16_t hi = pay[i * 2u + 1u];
                            s = (int16_t)(lo | (hi << 8));
                        }
                        int32_t scaled = ((int32_t)s * vol) / 100;
                        q[qn++] = soft_clip_i32(scaled);
                    }
                }

                if (hdr.flags & VF_TALK_F_END) {
                    talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 0, &ctx->played_frags);
                    break;
                }
            }
        }

        /* Drain full 20 ms (160-sample) fragments to /dev/dsp */
        while (!g_stop && qn >= T23_AO_FRAG_SAMPLES_8K) {
            if (!ao_open) {
                if (t23_ao_open_stop(&ao, T23_AO_RATE_8K, (int)T23_AO_DEFAULT_GAIN, &g_stop) != 0) {
                    qn = 0;
                    cur_talker = 0;
                    break;
                }
                ao_open = 1;
                __atomic_store_n(&g_spk_active_ms, vf_mono_ms(), __ATOMIC_RELEASE);
                /* 40 ms PA wake-up silence lead-in so PB31 speaker amp unmutes cleanly */
                int16_t sil[T23_AO_FRAG_SAMPLES_8K];
                memset(sil, 0, sizeof sil);
                for (int i = 0; i < 2 && !g_stop; i++)
                    (void)t23_ao_write_frag(&ao, sil, T23_AO_FRAG_SAMPLES_8K);
            }
            __atomic_store_n(&g_spk_active_ms, vf_mono_ms(), __ATOMIC_RELEASE);
            if (t23_ao_write_frag(&ao, q, T23_AO_FRAG_SAMPLES_8K) == 0) {
                ctx->played_frags++;
            } else {
                talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 1, &ctx->played_frags);
                break;
            }
            qn -= T23_AO_FRAG_SAMPLES_8K;
            if (qn > 0) memmove(q, q + T23_AO_FRAG_SAMPLES_8K, qn * sizeof(int16_t));
        }

        /* Release speaker after VF_TALK_IDLE_MS (1000 ms) of talker silence */
        if (ao_open && cur_talker != 0 && now_ms >= last_rx_ms && (now_ms - last_rx_ms) >= VF_TALK_IDLE_MS) {
            talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 0, &ctx->played_frags);
        }
    }

    talk_finish_burst(&ao, &ao_open, q, &qn, &cur_talker, 1, &ctx->played_frags);
    return NULL;
}

static int open_mic_ring(struct vf_ring_w *mic_r) {
    if (vf_mkdirs(VF_SUB_RING, 0755) != 0) return -1;
    char p_mic[160];
    if (vf_ring_path(p_mic, sizeof p_mic, VF_RING_MIC) != 0) return -1;
    struct vf_ring_desc d;
    memset(&d, 0, sizeof d);
    d.channels = 1u;
    d.frame_samples = VF_AUDIO_FRAME_SMP;
    struct vf_ring_cfg c = {
        .name = VF_RING_MIC,
        .kind = VF_KIND_PCMU,
        .stream = VF_STREAM_MIC,
        .clock_rate = VF_AUDIO_RATE,
        .nslots = T23_MIC_RING_SLOTS,
        .data_cap = T23_MIC_RING_CAP,
        .max_frame = VF_RING_MIC_MAXF,
        .desc = &d,
    };
    return vf_ring_create(mic_r, p_mic, &c);
}

static int run_self_test(void) {
    struct vf_ring_w mic_r;
    if (open_mic_ring(&mic_r) != 0) {
        fprintf(stderr, "FAIL: open_mic_ring failed under %s\n", vf_rundir());
        return 1;
    }
    char sock_path[160] = "";
    int sfd = talk_bind_sock(sock_path, sizeof sock_path);
    if (sfd < 0) {
        vf_ring_close(&mic_r);
        fprintf(stderr, "FAIL: talk_bind_sock failed (%s)\n", strerror(errno));
        return 1;
    }

    struct ai_ctx actx = { .mic_r = &mic_r, .mock_mode = 1, .mock_frames_limit = 6u, .frames_pub = 0 };
    struct talk_ctx tctx = { .sock_fd = sfd, .mock_mode = 1, .rx_pkts = 0, .played_frags = 0 };
    pthread_t ai_tid, talk_tid;
    if (pthread_create(&ai_tid, NULL, ai_thread_fn, &actx) != 0 ||
        pthread_create(&talk_tid, NULL, talk_thread_fn, &tctx) != 0) {
        g_stop = 1;
        close(sfd);
        (void)unlink(sock_path);
        vf_ring_close(&mic_r);
        return 1;
    }

    /* Send 3 talkback datagrams (PCMU, PCMA, END) via vf_talk_open()/vf_talk_send() */
    int tx = vf_talk_open();
    uint8_t ulaw[VF_AUDIO_FRAME_SMP];
    uint8_t alaw[VF_AUDIO_FRAME_SMP];
    for (size_t i = 0; i < VF_AUDIO_FRAME_SMP; i++) {
        int16_t s = (int16_t)((i & 8u) ? 6000 : -6000);
        ulaw[i] = vf_ulaw_encode(s);
        alaw[i] = 0x55u ^ 0x2au;
    }
    struct vf_talk_hdr h;
    memset(&h, 0, sizeof h);
    h.magic = VF_TALK_MAGIC;
    h.version = VF_TALK_VERSION;
    h.codec = VF_KIND_PCMU;
    h.flags = VF_TALK_F_START;
    h.source = VF_TALK_SRC_TEST;
    h.talker = 42u;
    h.seq = 1u;
    h.len = sizeof ulaw;
    int s1 = (tx >= 0) ? vf_talk_send(tx, &h, ulaw) : -1;
    h.codec = VF_KIND_PCMA;
    h.flags = 0u;
    h.seq = 2u;
    h.len = sizeof alaw;
    int s2 = (tx >= 0) ? vf_talk_send(tx, &h, alaw) : -1;
    h.codec = VF_KIND_PCMU;
    h.flags = VF_TALK_F_END;
    h.seq = 3u;
    h.len = 0u;
    int s3 = (tx >= 0) ? vf_talk_send(tx, &h, NULL) : -1;
    if (tx >= 0) close(tx);

    (void)pthread_join(ai_tid, NULL);
    for (int i = 0; i < 30 && tctx.played_frags < 2u; i++) sleep_ms(10u);
    g_stop = 1;
    (void)pthread_join(talk_tid, NULL);

    /* Verify mic.pcmu ring readability */
    char p_mic[160];
    vf_ring_path(p_mic, sizeof p_mic, VF_RING_MIC);
    struct vf_ring_r rr;
    int mic_read_ok = 0;
    if (vf_ring_open(&rr, p_mic) == 0) {
        struct vf_frame f;
        uint8_t rbuf[512];
        int n = vf_ring_read(&rr, &f, rbuf, sizeof rbuf);
        if (n == (int)VF_AUDIO_FRAME_SMP && f.meta[0] == VF_AUDIO_FRAME_SMP)
            mic_read_ok = 1;
        vf_ring_close_r(&rr);
    }

    close(sfd);
    (void)unlink(sock_path);
    vf_ring_close(&mic_r);

    int ok = (s1 == 0 && s2 == 0 && s3 == 0 && actx.frames_pub == 6u &&
              mic_read_ok && tctx.rx_pkts == 3u && tctx.played_frags >= 2u);
    printf("{\"ok\":%s,\"self_test\":\"audiod_duplex\",\"mic_frames\":%u,\"mic_read\":%s,"
           "\"talk_rx\":%u,\"talk_played\":%u,\"ai_gain\":%u,\"ao_gain\":%u}\n",
           ok ? "true" : "false", actx.frames_pub, mic_read_ok ? "true" : "false",
           tctx.rx_pkts, tctx.played_frags, T23_AI_DEFAULT_GAIN, T23_AO_DEFAULT_GAIN);
    return ok ? 0 : 1;
}

int main(int argc, char **argv) {
    int self_test = 0;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--self-test")) self_test = 1;
        else if (!strcmp(argv[i], "-V") || !strcmp(argv[i], "--version")) {
            puts("t23-audiod 1.0 (open-t23-dual, T23 AMIC 8kHz G.711 duplex)");
            return 0;
        } else {
            fprintf(stderr, "Usage: t23-audiod [--self-test|-V]\n");
            return 2;
        }
    }

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_sig;
    sigemptyset(&sa.sa_mask);
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGINT, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    if (self_test) return run_self_test();

    struct vf_ring_w mic_r;
    if (open_mic_ring(&mic_r) != 0) {
        fprintf(stderr, "t23-audiod: failed to create VFR1 mic ring under %s (%s)\n",
                vf_rundir(), strerror(errno));
        return 1;
    }

    char sock_path[160] = "";
    int sfd = talk_bind_sock(sock_path, sizeof sock_path);
    if (sfd < 0) {
        fprintf(stderr, "t23-audiod: failed to bind talk.sock (%s)\n", strerror(errno));
        vf_ring_close(&mic_r);
        return 1;
    }

    fprintf(stderr, "t23-audiod: started (mic=%s/ring/%s talk=%s ai_gain=%u ao_gain=%u)\n",
            vf_rundir(), VF_RING_MIC, sock_path, T23_AI_DEFAULT_GAIN, T23_AO_DEFAULT_GAIN);
    fflush(stderr);

    struct ai_ctx actx = { .mic_r = &mic_r, .mock_mode = 0, .mock_frames_limit = 0, .frames_pub = 0 };
    struct talk_ctx tctx = { .sock_fd = sfd, .mock_mode = 0, .rx_pkts = 0, .played_frags = 0 };
    pthread_t ai_tid, talk_tid;
    int ai_ok = (pthread_create(&ai_tid, NULL, ai_thread_fn, &actx) == 0);
    int talk_ok = (pthread_create(&talk_tid, NULL, talk_thread_fn, &tctx) == 0);
    if (!ai_ok || !talk_ok) {
        g_stop = 1;
        if (ai_ok) (void)pthread_join(ai_tid, NULL);
        if (talk_ok) (void)pthread_join(talk_tid, NULL);
        close(sfd);
        (void)unlink(sock_path);
        vf_ring_close(&mic_r);
        return 1;
    }

    while (!g_stop) sleep_ms(200u);

    (void)pthread_join(talk_tid, NULL);
    (void)pthread_join(ai_tid, NULL);
    close(sfd);
    (void)unlink(sock_path);
    vf_ring_close(&mic_r);
    return 0;
}

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_audio_ao.h - Clean-room GPL-2.0-or-later Ingenic T23N OSS3 AMIC /dev/dsp
 * playback helper and ITU-T G.711 mu-law voice prompt decoder.
 *
 * Every ioctl constant below was verified directly against stock audio.ko
 * (dsp_ioctl) and Lu-Fi/openimp src/t31/openimp_t31_audio.c (PLATFORM_T23).
 */
#ifndef T23_AUDIO_AO_H
#define T23_AUDIO_AO_H

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "t23_dual_hw_map.h"

/* Verified Ingenic T23 audio.ko AMIC /dev/dsp ioctl commands */
#define T23_AO_SET_GAIN        0x40085058UL /* AMIC_SPK_SET_GAIN */
#define T23_AI_SET_GAIN        0x4008505aUL /* AMIC_AI_SET_GAIN */
#define T23_AI_DISABLE_AEC     0x4004505cUL /* AMIC_DISABLE_AEC */
#define T23_AI_ENABLE_AEC      0x4004505dUL /* AMIC_ENABLE_AEC */
#define T23_AO_ENABLE_STREAM   0x4004505eUL /* AMIC_AO_ENABLE_STREAM */
#define T23_AO_DISABLE_STREAM  0x4004505fUL /* AMIC_AO_DISABLE_STREAM */
#define T23_AI_ENABLE_STREAM   0x40045060UL /* AMIC_AI_ENABLE_STREAM */
#define T23_AI_DISABLE_STREAM  0x40045061UL /* AMIC_AI_DISABLE_STREAM */
#define T23_AI_GET_STREAM      0x40145062UL /* AMIC_AI_GET_STREAM (20-byte struct) */
#define T23_AO_SET_STREAM      0x40085063UL /* AMIC_AO_SET_STREAM */
#define T23_AO_CLEAR_STREAM    0x40045064UL /* AMIC_AO_CLEAR_STREAM */
#define T23_AO_SYNC_STREAM     0x40045065UL /* AMIC_AO_SYNC_STREAM */
#define T23_AO_SET_PARAM       0x4008506fUL /* AMIC_AO_SET_PARAM */
#define T23_AI_SET_PARAM       0x40085071UL /* AMIC_AI_SET_PARAM */

#define T23_AO_FMT_S16         16U
#define T23_AO_CHAN_MONO_LEFT  1U
#define T23_AO_RATE_8K         8000U
#define T23_AO_FRAG_SAMPLES_8K 160U /* 20 ms @ 8 kHz = 320 bytes S16LE */
#define T23_AO_DEFAULT_GAIN    T23_AUDIO_AO_GAIN_OEM /* 28/31 from mtd5_param.bin OutputAigain */
#define T23_AI_DEFAULT_GAIN    T23_AUDIO_AI_GAIN_OEM /* 25/31 from mtd5_param.bin InputAigain */

struct t23_ai_timeval {
    int32_t seconds;
    int32_t microseconds;
};

struct t23_ai_stream {
    void *data;
    uint32_t size;
    void *aec;
    uint32_t aec_size;
    struct t23_ai_timeval *timestamp;
};

typedef char t23_ai_stream_size_check[(sizeof(struct t23_ai_stream) == 20 || sizeof(void *) != 4) ? 1 : -1];

struct t23_ao_param {
    uint32_t rate;
    uint16_t format;
    uint16_t channel;
};

struct t23_ao_volume {
    uint32_t channel;
    uint32_t gain;
};

struct t23_ao_stream {
    void *data;
    uint32_t size;
    uint32_t reserved[3]; /* audio.ko dsp_ioctl copies 20 bytes via copy_from_user */
};

struct t23_ao_handle {
    int fd;
    int lock_fd;
    int is_mock;
    uint32_t rate;
    uint32_t frag_samples;
};

static inline uint8_t t23_pcm16_to_ulaw(int16_t pcm) {
    const int bias = 0x84;
    const int clip = 32635;
    int sign = (pcm < 0) ? 0x80 : 0x00;
    int mag = (pcm < 0) ? -pcm : pcm;
    if (mag > clip) mag = clip;
    mag += bias;
    int exp = 7;
    for (int mask = 0x4000; (mag & mask) == 0 && exp > 0; exp--, mask >>= 1) {}
    int mant = (mag >> (exp + 3)) & 0x0F;
    return (uint8_t)(~(sign | (exp << 4) | mant));
}

static inline int16_t t23_ulaw_to_pcm16(uint8_t u) {
    u = (uint8_t)~u;
    int sign = u & 0x80;
    int exp = (u >> 4) & 0x07;
    int mant = u & 0x0F;
    int sample = ((mant << 3) + 0x84) << exp;
    sample -= 0x84;
    return (int16_t)(sign ? -sample : sample);
}

static inline int t23_ao_write_frag(struct t23_ao_handle *h, const int16_t *pcm, size_t samples) {
    if (h->fd < 0 || samples != h->frag_samples) return -1;
    size_t nbytes = samples * sizeof(int16_t);
    if (h->is_mock) {
        ssize_t w = write(h->fd, pcm, nbytes);
        return (w == (ssize_t)nbytes) ? 0 : -1;
    }
    struct t23_ao_stream st;
    memset(&st, 0, sizeof st);
    st.data = (void *)(uintptr_t)pcm;
    st.size = (uint32_t)nbytes;
    return ioctl(h->fd, T23_AO_SET_STREAM, &st) == 0 ? 0 : -1;
}

static inline int t23_ao_open_stop(struct t23_ao_handle *h, uint32_t rate, int gain,
                                   const volatile sig_atomic_t *stop_flag) {
    memset(h, 0, sizeof *h);
    h->fd = -1;
    h->lock_fd = -1;
    h->rate = rate ? rate : T23_AO_RATE_8K;
    h->frag_samples = (h->rate / 100U) * 2U; /* 20 ms fragment */
    if (gain < 0) gain = 0;
    if (gain > 31) gain = 31;
    if (stop_flag && *stop_flag) return -1;

    const char *mock_path = getenv("T23_DSP_MOCK");
    if (mock_path && mock_path[0]) {
        h->fd = open(mock_path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
        if (h->fd < 0) return -1;
        h->is_mock = 1;
        return 0;
    }

    int lfd = open("/run/t23/audio.lock", O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (lfd < 0 && errno == ENOENT) {
        lfd = open("/tmp/t23_audio.lock", O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    }
    if (lfd < 0) return -1;
    while (flock(lfd, LOCK_EX) < 0) {
        if (errno != EINTR || (stop_flag && *stop_flag)) {
            close(lfd);
            return -1;
        }
    }
    if (stop_flag && *stop_flag) {
        (void)flock(lfd, LOCK_UN);
        close(lfd);
        return -1;
    }
    h->lock_fd = lfd;

    int fd = open(T23_DEV_DSP, O_WRONLY | O_CLOEXEC);
    if (fd < 0) {
        if (h->lock_fd >= 0) { close(h->lock_fd); h->lock_fd = -1; }
        return -1;
    }

    struct t23_ao_param p;
    p.rate = h->rate;
    p.format = T23_AO_FMT_S16;
    p.channel = T23_AO_CHAN_MONO_LEFT;
    if (ioctl(fd, T23_AO_SET_PARAM, &p) != 0) {
        perror("t23_ao: SET_PARAM");
        close(fd);
        if (h->lock_fd >= 0) { close(h->lock_fd); h->lock_fd = -1; }
        return -1;
    }
    if (ioctl(fd, T23_AO_ENABLE_STREAM, 1) != 0) {
        perror("t23_ao: ENABLE_STREAM");
        close(fd);
        if (h->lock_fd >= 0) { close(h->lock_fd); h->lock_fd = -1; }
        return -1;
    }
    struct t23_ao_volume vol;
    vol.channel = T23_AO_CHAN_MONO_LEFT;
    vol.gain = (uint32_t)gain;
    (void)ioctl(fd, T23_AO_SET_GAIN, &vol);

    h->fd = fd;
    h->is_mock = 0;
    return 0;
}

static inline int t23_ao_open(struct t23_ao_handle *h, uint32_t rate, int gain) {
    return t23_ao_open_stop(h, rate, gain, NULL);
}

static inline void t23_ao_close_abort(struct t23_ao_handle *h, int abort_now) {
    if (h->fd >= 0) {
        if (!h->is_mock) {
            if (abort_now) {
                (void)ioctl(h->fd, T23_AO_CLEAR_STREAM, 1);
            } else {
                (void)ioctl(h->fd, T23_AO_SYNC_STREAM, 1);
            }
            (void)ioctl(h->fd, T23_AO_DISABLE_STREAM, 1);
        }
        close(h->fd);
        h->fd = -1;
    }
    if (h->lock_fd >= 0) {
        (void)flock(h->lock_fd, LOCK_UN);
        close(h->lock_fd);
        h->lock_fd = -1;
    }
}

static inline void t23_ao_close(struct t23_ao_handle *h) {
    t23_ao_close_abort(h, 0);
}

static inline int t23_voice_muted_in_conf(void) {
    const char *cfg = getenv("T23_CAMERA_CONF");
    if (!cfg || !cfg[0]) cfg = getenv("T23_CAMERA_CONF_PATH");
    if (!cfg || !cfg[0]) cfg = "/mnt/persist/cctv/camera.conf";
    FILE *fp = fopen(cfg, "r");
    if (!fp) return 0;
    char line[256];
    int muted = 0;
    while (fgets(line, sizeof line, fp)) {
        size_t len = strlen(line);
        if (len > 0 && line[len - 1] != '\n') {
            int ch;
            while ((ch = fgetc(fp)) != EOF && ch != '\n') {}
        }
        while (len > 0 && (line[len - 1] == '\n' || line[len - 1] == '\r' ||
                           line[len - 1] == ' ' || line[len - 1] == '\t')) {
            line[--len] = '\0';
        }
        if (!strcmp(line, "voice=0")) muted = 1;
        else if (!strcmp(line, "voice=1")) muted = 0;
    }
    fclose(fp);
    return muted;
}

static inline int t23_valid_prompt_name(const char *name) {
    if (!name || !name[0] || strlen(name) > 32) return 0;
    for (const char *p = name; *p; p++) {
        if (!(islower((unsigned char)*p) || isdigit((unsigned char)*p) || *p == '_')) {
            return 0;
        }
    }
    return 1;
}

/* Play an in-memory 8 kHz G.711 mu-law buffer (safe even after overwriting mtd2 rootfs). */
static inline int t23_play_ulaw_buffer_stop(const uint8_t *ulaw, size_t ulen, int gain, int vol_pct,
                                            size_t *out_samples, const volatile sig_atomic_t *stop_flag) {
    if (out_samples) *out_samples = 0;
    if (!ulaw || ulen == 0) return -1;
    struct t23_ao_handle ao;
    if (t23_ao_open_stop(&ao, T23_AO_RATE_8K, gain, stop_flag) != 0) {
        return 0; /* Graceful skip when /dev/dsp is unavailable or cancelled */
    }
    if (vol_pct < 0) vol_pct = 0;
    if (vol_pct > 100) vol_pct = 100;

    int16_t silence[T23_AO_FRAG_SAMPLES_8K];
    memset(silence, 0, sizeof silence);
    /* 60 ms PA wake-up lead-in so speaker amp unmutes before first syllable */
    for (int i = 0; i < 3 && !(stop_flag && *stop_flag); i++) {
        (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);
    }

    int16_t pbuf[T23_AO_FRAG_SAMPLES_8K];
    size_t pos = 0;
    size_t total = 0;
    while (pos < ulen && !(stop_flag && *stop_flag)) {
        size_t take = ulen - pos;
        if (take > T23_AO_FRAG_SAMPLES_8K) take = T23_AO_FRAG_SAMPLES_8K;
        for (size_t i = 0; i < take; i++) {
            int32_t s = (int32_t)t23_ulaw_to_pcm16(ulaw[pos + i]);
            s = (s * vol_pct) / 100;
            if (s > 32767) s = 32767;
            if (s < -32768) s = -32768;
            pbuf[i] = (int16_t)s;
        }
        if (take < T23_AO_FRAG_SAMPLES_8K) {
            memset(pbuf + take, 0, (T23_AO_FRAG_SAMPLES_8K - take) * sizeof(int16_t));
        }
        if (t23_ao_write_frag(&ao, pbuf, T23_AO_FRAG_SAMPLES_8K) != 0) break;
        pos += take;
        total += T23_AO_FRAG_SAMPLES_8K;
    }

    /* 100 ms tail padding before disabling speaker PA */
    for (int i = 0; i < 5 && !(stop_flag && *stop_flag); i++) {
        (void)t23_ao_write_frag(&ao, silence, T23_AO_FRAG_SAMPLES_8K);
    }

    t23_ao_close_abort(&ao, (stop_flag && *stop_flag) ? 1 : 0);
    if (out_samples) *out_samples = total;
    return 0;
}

static inline int t23_play_ulaw_buffer(const uint8_t *ulaw, size_t ulen, int gain, int vol_pct,
                                       size_t *out_samples) {
    return t23_play_ulaw_buffer_stop(ulaw, ulen, gain, vol_pct, out_samples, NULL);
}

static inline uint8_t *t23_load_prompt_ram(const char *name, size_t *out_len) {
    if (out_len) *out_len = 0;
    if (!t23_valid_prompt_name(name)) return NULL;
    const char *sdir = getenv("T23_SOUNDS_DIR");
    if (!sdir || !sdir[0]) sdir = "/usr/share/sounds";
    char path[256];
    int n = snprintf(path, sizeof path, "%s/%s.ulaw", sdir, name);
    if (n <= 0 || (size_t)n >= sizeof path) return NULL;
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return NULL;
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 256 * 1024) {
        close(fd);
        return NULL;
    }
    size_t sz = (size_t)st.st_size;
    uint8_t *buf = malloc(sz);
    if (!buf) { close(fd); return NULL; }
    size_t got = 0;
    while (got < sz) {
        ssize_t r = read(fd, buf + got, sz - got);
        if (r < 0) {
            if (errno == EINTR) continue;
            free(buf); close(fd); return NULL;
        }
        if (r == 0) { free(buf); close(fd); return NULL; }
        got += (size_t)r;
    }
    close(fd);
    if (out_len) *out_len = got;
    return buf;
}

/* Play a named 8 kHz G.711 mu-law prompt from /usr/share/sounds/<name>.ulaw (or T23_SOUNDS_DIR).
 * Returns 0 on playback (or mute/no-dsp graceful skip), -1 on invalid name or missing file. */
static inline int t23_play_voice_prompt_stop(const char *name, int gain, int vol_pct, int ignore_mute,
                                             size_t *out_samples, const volatile sig_atomic_t *stop_flag) {
    if (out_samples) *out_samples = 0;
    if (!t23_valid_prompt_name(name)) return -1;
    if (!ignore_mute && t23_voice_muted_in_conf()) return 0;
    size_t ulen = 0;
    uint8_t *buf = t23_load_prompt_ram(name, &ulen);
    if (!buf) return -1;
    int rc = t23_play_ulaw_buffer_stop(buf, ulen, gain, vol_pct, out_samples, stop_flag);
    free(buf);
    return rc;
}

static inline int t23_play_voice_prompt(const char *name, int gain, int vol_pct, int ignore_mute,
                                        size_t *out_samples) {
    return t23_play_voice_prompt_stop(name, gain, vol_pct, ignore_mute, out_samples, NULL);
}

#endif /* T23_AUDIO_AO_H */

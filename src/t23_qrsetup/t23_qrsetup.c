/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_qrsetup.c - Camera-sensor QR Code Wi-Fi Quick Setup & QR Reader daemon
 * for Ingenic T23N Dual-Lens (O-KAM QC6 / open-t23-dual).
 *
 * Adapted cleanly from ax513-qrsetup (MIT) for open-t23-dual:
 *   - Reads live 640x368 snapshots from VFR1 ring $VF_RUNDIR/ring/snap.jpg
 *     (zero /dev/tx-isp contention; creates /run/t23/qr_scan.req to boost
 *     t23-capture snapshot cadence to ~4 fps while scanning, and removes it
 *     on exit). Works in Lens 0, Lens 1, and Side-by-Side modes.
 *   - Decodes JPEG luma with clean-room t23_jpeg_decode_luma() and runs the
 *     proven 6-pass quirc decoder (2-D integral-image adaptive thresholding,
 *     raw luma, fine/wide adaptive, dark-mode inverted, 2x bilinear upscale).
 *   - On valid WIFI:T:<type>;S:<ssid>;P:<pass>;; QR code: writes PBKDF2-SHA1
 *     wpa.conf.try (mode 0600, zero plaintext password) and signals t23-netmgr
 *     via /tmp/net_request ("try\n"), plus plays confirmation chime via fork+execv
 *     of /usr/sbin/t23-audio beep (strictly zero shell execution).
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "quirc/quirc.h"
#include "t23_jpeg_luma.h"
#include "vf_ring.h"
#include "wifi_qr.h"

#define T23_QR_RUN_DIR      "/run/t23"
#define T23_QR_REQ_FLAG     "/run/t23/qr_scan.req"
#define T23_QR_STATUS_DEF   "/run/t23/qr_status.json"
#define T23_QR_PID_DEF      "/run/t23/qrsetup.pid"
#define T23_QR_LOCK_DEF     "/run/t23/qrsetup.lock"
#define T23_WPA_CONF_DEF    "/mnt/persist/cctv/wpa.conf"
#define T23_WPA_TRY_DEF     "/mnt/persist/cctv/wpa.conf.try"
#define T23_NET_REQ_DEF     "/tmp/net_request"
#define T23_NET_MODE_DEF    "/tmp/net_mode"

static volatile sig_atomic_t g_stop = 0;
static void on_sig(int s) { (void)s; g_stop = 1; }

void cctv_log(const char *fmt, ...);
void cctv_log(const char *fmt, ...) {
    va_list ap;
    fprintf(stderr, "t23-qrsetup: ");
    va_start(ap, fmt);
    vfprintf(stderr, fmt, ap);
    va_end(ap);
    fputc('\n', stderr);
    fflush(stderr);
}
#define qr_log cctv_log

static int64_t mono_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000LL + (int64_t)(ts.tv_nsec / 1000000L);
}

static void json_escape(const char *src, char *dst, size_t cap) {
    if (!dst || cap == 0) return;
    size_t o = 0;
    if (src) {
        for (const unsigned char *p = (const unsigned char *)src; *p && o + 2 < cap; p++) {
            unsigned char c = *p;
            if (c == '"' || c == '\\') {
                if (o + 3 >= cap) break;
                dst[o++] = '\\';
                dst[o++] = (char)c;
            } else if (c < 0x20u || c >= 0x7fu) {
                if (o + 7 >= cap) break;
                int w = snprintf(dst + o, cap - o, "\\u%04x", (unsigned)c);
                if (w > 0) o += (size_t)w;
            } else {
                dst[o++] = (char)c;
            }
        }
    }
    dst[o] = '\0';
}

static int write_file_atomic(const char *path, const void *buf, size_t len, mode_t mode) {
    char tmp[320];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) return -1;
    int fd = mkstemp(tmp);
    if (fd < 0) return -1;
    (void)fchmod(fd, mode);
    size_t off = 0;
    const uint8_t *p = (const uint8_t *)buf;
    while (off < len) {
        ssize_t w = write(fd, p + off, len - off);
        if (w < 0) {
            if (errno == EINTR) continue;
            close(fd);
            (void)unlink(tmp);
            return -1;
        }
        if (w == 0) {
            close(fd);
            (void)unlink(tmp);
            return -1;
        }
        off += (size_t)w;
    }
    int ok = (close(fd) == 0 && rename(tmp, path) == 0);
    if (!ok) (void)unlink(tmp);
    return ok ? 0 : -1;
}

static void play_beep_nonblocking(void) {
    const char *bin = getenv("T23_AUDIO_BIN");
    if (!bin || !bin[0]) bin = "/usr/sbin/t23-audio";
    if (access(bin, X_OK) != 0) return;
    pid_t pid = fork();
    if (pid < 0) return;
    if (pid == 0) {
        pid_t g = fork();
        if (g == 0) {
            int dn = open("/dev/null", O_RDWR);
            if (dn >= 0) {
                dup2(dn, STDIN_FILENO);
                dup2(dn, STDOUT_FILENO);
                dup2(dn, STDERR_FILENO);
                if (dn > 2) close(dn);
            }
            long maxfd = sysconf(_SC_OPEN_MAX);
            if (maxfd < 64 || maxfd > 4096) maxfd = 256;
            for (int fd = 3; fd < (int)maxfd; fd++) close(fd);
            char *argv[] = { (char *)bin, "beep", NULL };
            execv(bin, argv);
            _exit(127);
        }
        _exit(0);
    }
    int st = 0;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
}

static int file_nonempty(const char *path) {
    struct stat st;
    return (path && *path && stat(path, &st) == 0 && S_ISREG(st.st_mode) && st.st_size > 0);
}

static int net_mode_is_station(const char *path) {
    if (!path || !*path) return 0;
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    char buf[32] = "";
    int got = (fgets(buf, sizeof buf, f) != NULL);
    fclose(f);
    return got && !strncmp(buf, "station", 7);
}

struct qr_diag {
    int candidates;
    int luma_mean;
    char last_err[64];
};

static void write_qr_status(const char *status_path, int scanning, const char *mode,
                            uint32_t frames, uint32_t w, uint32_t h,
                            const struct qr_diag *diag,
                            int decoded, uint32_t decoded_count,
                            const char *ssid, const char *text, int64_t last_ts) {
    if (!status_path || !*status_path) return;
    char ssid_esc[128], text_esc[1024], err_esc[128];
    json_escape(ssid ? ssid : "", ssid_esc, sizeof ssid_esc);
    json_escape(text ? text : "", text_esc, sizeof text_esc);
    json_escape((diag && diag->last_err[0]) ? diag->last_err : "", err_esc, sizeof err_esc);
    int cand = diag ? diag->candidates : 0;
    int luma = diag ? diag->luma_mean : 0;
    char buf[1792];
    int n = snprintf(buf, sizeof buf,
        "{\"ok\":true,\"scanning\":%s,\"mode\":\"%s\",\"frames\":%u,\"width\":%u,\"height\":%u,"
        "\"candidates\":%d,\"luma\":%d,\"last_err\":\"%s\","
        "\"decoded\":%s,\"decoded_count\":%u,\"last_ssid\":\"%s\",\"last_text\":\"%s\",\"last_ts\":%lld}\n",
        scanning ? "true" : "false", (mode && *mode) ? mode : "wifi_setup",
        frames, w, h, cand, luma, err_esc,
        decoded ? "true" : "false", decoded_count, ssid_esc, text_esc, (long long)last_ts);
    if (n > 0 && (size_t)n < sizeof buf) {
        (void)write_file_atomic(status_path, buf, (size_t)n, 0644);
    }
}

/* Reusable scratch buffers for zero per-frame heap churn */
struct qr_scratch {
    uint32_t *ii;
    size_t ii_cap;
    uint8_t *bin;
    size_t bin_cap;
    uint8_t *up;
    size_t up_cap;
};

static void qr_scratch_free(struct qr_scratch *sc) {
    if (!sc) return;
    free(sc->ii);  sc->ii = NULL;  sc->ii_cap = 0;
    free(sc->bin); sc->bin = NULL; sc->bin_cap = 0;
    free(sc->up);  sc->up = NULL;  sc->up_cap = 0;
}

static int qr_scratch_ensure(struct qr_scratch *sc, int w, int h, int need_up) {
    size_t npix = (size_t)w * (size_t)h;
    size_t nii  = (size_t)(w + 1) * (size_t)(h + 1);
    if (nii > sc->ii_cap) {
        uint32_t *p = realloc(sc->ii, nii * sizeof(uint32_t));
        if (!p) return -1;
        sc->ii = p;
        sc->ii_cap = nii;
    }
    if (npix > sc->bin_cap) {
        uint8_t *p = realloc(sc->bin, npix);
        if (!p) return -1;
        sc->bin = p;
        sc->bin_cap = npix;
    }
    if (need_up && npix > sc->up_cap) {
        uint8_t *p = realloc(sc->up, npix);
        if (!p) return -1;
        sc->up = p;
        sc->up_cap = npix;
    }
    return 0;
}

static int compute_luma_mean(const uint8_t *y, int w, int h) {
    uint64_t sum = 0;
    uint32_t cnt = 0;
    for (int r = 0; r < h; r += 4) {
        const uint8_t *row = y + (size_t)r * (size_t)w;
        for (int c = 0; c < w; c += 4) {
            sum += row[c];
            cnt++;
        }
    }
    return cnt ? (int)(sum / cnt) : 0;
}

static void build_integral_image(const uint8_t *src, int w, int h, uint32_t *ii) {
    size_t iw = (size_t)(w + 1);
    memset(ii, 0, iw * sizeof(uint32_t));
    for (int y = 0; y < h; y++) {
        const uint8_t *srow = src + (size_t)y * (size_t)w;
        const uint32_t *prev = ii + (size_t)y * iw;
        uint32_t *cur = ii + (size_t)(y + 1) * iw;
        uint32_t rs = 0;
        cur[0] = 0;
        for (int x = 0; x < w; x++) {
            rs += srow[x];
            cur[x + 1] = prev[x + 1] + rs;
        }
    }
}

static void adaptive_binarize(const uint8_t *src, int w, int h, const uint32_t *ii,
                              int rad, int bias, int invert, uint8_t *dst) {
    size_t iw = (size_t)(w + 1);
    for (int y = 0; y < h; y++) {
        int y0 = y - rad; if (y0 < 0) y0 = 0;
        int y1 = y + rad + 1; if (y1 > h) y1 = h;
        const uint32_t *r0 = ii + (size_t)y0 * iw;
        const uint32_t *r1 = ii + (size_t)y1 * iw;
        const uint8_t *srow = src + (size_t)y * (size_t)w;
        uint8_t *drow = dst + (size_t)y * (size_t)w;
        uint32_t dy = (uint32_t)(y1 - y0);
        for (int x = 0; x < w; x++) {
            int x0 = x - rad; if (x0 < 0) x0 = 0;
            int x1 = x + rad + 1; if (x1 > w) x1 = w;
            uint32_t sum = r1[x1] - r0[x1] - r1[x0] + r0[x0];
            uint32_t cnt = dy * (uint32_t)(x1 - x0);
            int pix = (int)srow[x];
            int dark = !invert ? ((uint32_t)(pix + bias) * cnt < sum)
                               : (pix > bias && (uint32_t)(pix - bias) * cnt > sum);
            drow[x] = dark ? 0u : 255u;
        }
    }
}

static void upscale_2x_bilinear(const uint8_t *src, int sw, int sh, uint8_t *dst) {
    int dw = sw * 2, dh = sh * 2;
    for (int y = 0; y < dh; y++) {
        int fy = y * 128 - 64; if (fy < 0) fy = 0;
        int max_y = (sh - 1) * 256; if (fy > max_y) fy = max_y;
        int y0 = fy >> 8, y1 = (y0 + 1 < sh) ? (y0 + 1) : y0;
        int wy = fy & 255, iwy = 256 - wy;
        const uint8_t *row0 = src + (size_t)y0 * (size_t)sw;
        const uint8_t *row1 = src + (size_t)y1 * (size_t)sw;
        uint8_t *drow = dst + (size_t)y * (size_t)dw;
        for (int x = 0; x < dw; x++) {
            int fx = x * 128 - 64; if (fx < 0) fx = 0;
            int max_x = (sw - 1) * 256; if (fx > max_x) fx = max_x;
            int x0 = fx >> 8, x1 = (x0 + 1 < sw) ? (x0 + 1) : x0;
            int wx = fx & 255, iwx = 256 - wx;
            int v0 = row0[x0] * iwx + row0[x1] * wx;
            int v1 = row1[x0] * iwx + row1[x1] * wx;
            drow[x] = (uint8_t)((v0 * iwy + v1 * wy + 32768) >> 16);
        }
    }
}

static int try_quirc_pass(struct quirc *q, const uint8_t *img, int w, int h,
                          int read_any, struct wifi_qr_cfg *creds,
                          char *out_text, size_t out_text_sz, struct qr_diag *diag) {
    if (quirc_resize(q, w, h) < 0) return 0;
    int qw = 0, qh = 0;
    uint8_t *dst = quirc_begin(q, &qw, &qh);
    if (!dst || qw != w || qh != h) return 0;
    memcpy(dst, img, (size_t)w * (size_t)h);
    quirc_end(q);

    int count = quirc_count(q);
    if (diag && count > diag->candidates) diag->candidates = count;

    for (int i = 0; i < count; i++) {
        struct quirc_code code;
        struct quirc_data data;
        quirc_extract(q, i, &code);
        quirc_decode_error_t err = quirc_decode(&code, &data);
        if (err != QUIRC_SUCCESS) {
            quirc_flip(&code);
            err = quirc_decode(&code, &data);
        }
        if (err != QUIRC_SUCCESS) {
            if (diag && !diag->last_err[0])
                snprintf(diag->last_err, sizeof diag->last_err, "%s", quirc_strerror(err));
            continue;
        }
        char text[512];
        size_t n = (size_t)data.payload_len;
        if (n >= sizeof text) n = sizeof text - 1;
        memcpy(text, data.payload, n);
        text[n] = '\0';
        if (read_any) {
            while (n > 0 && (text[n - 1] == '\r' || text[n - 1] == '\n')) text[--n] = '\0';
            for (size_t j = 0; j < n; j++) {
                unsigned char c = (unsigned char)text[j];
                if (c < 0x20u && c != '\t') text[j] = ' ';
            }
            if (n > 0) {
                if (out_text && out_text_sz > 0) snprintf(out_text, out_text_sz, "%s", text);
                if (diag) diag->last_err[0] = '\0';
                return 1;
            }
        } else if (creds && wifi_qr_parse(text, n, creds, NULL, 0) == 0 && creds->ssid[0] != '\0') {
            if (out_text && out_text_sz > 0) snprintf(out_text, out_text_sz, "%s", text);
            if (diag) diag->last_err[0] = '\0';
            return 1;
        } else if (diag && !diag->last_err[0]) {
            snprintf(diag->last_err, sizeof diag->last_err, "not a WIFI: QR");
        }
    }
    return 0;
}

static int decode_luma_multi(struct quirc *q, struct qr_scratch *sc,
                             const uint8_t *y, int w, int h,
                             int allow_upscale, int read_any,
                             struct wifi_qr_cfg *creds,
                             char *out_text, size_t out_text_sz,
                             struct qr_diag *diag) {
    if (out_text && out_text_sz > 0) out_text[0] = '\0';
    if (diag) {
        diag->candidates = 0;
        diag->last_err[0] = '\0';
        diag->luma_mean = compute_luma_mean(y, w, h);
    }
    int have_ii = (sc && qr_scratch_ensure(sc, w, h, 0) == 0);
    if (have_ii) {
        build_integral_image(y, w, h, sc->ii);
        adaptive_binarize(y, w, h, sc->ii, 12, 8, 0, sc->bin);
        if (try_quirc_pass(q, sc->bin, w, h, read_any, creds, out_text, out_text_sz, diag)) return 1;
    }
    if (g_stop) return 0;
    if (try_quirc_pass(q, y, w, h, read_any, creds, out_text, out_text_sz, diag)) return 1;
    if (have_ii) {
        if (g_stop) return 0;
        adaptive_binarize(y, w, h, sc->ii, 6, 4, 0, sc->bin);
        if (try_quirc_pass(q, sc->bin, w, h, read_any, creds, out_text, out_text_sz, diag)) return 1;
        if (g_stop) return 0;
        adaptive_binarize(y, w, h, sc->ii, 24, 10, 0, sc->bin);
        if (try_quirc_pass(q, sc->bin, w, h, read_any, creds, out_text, out_text_sz, diag)) return 1;
        if (g_stop) return 0;
        adaptive_binarize(y, w, h, sc->ii, 12, 8, 1, sc->bin);
        if (try_quirc_pass(q, sc->bin, w, h, read_any, creds, out_text, out_text_sz, diag)) return 1;
        if (!g_stop && allow_upscale && w <= 640 && h <= 480) {
            int uw = w * 2, uh = h * 2;
            if (qr_scratch_ensure(sc, uw, uh, 1) == 0) {
                upscale_2x_bilinear(y, w, h, sc->up);
                build_integral_image(sc->up, uw, uh, sc->ii);
                adaptive_binarize(sc->up, uw, uh, sc->ii, 22, 7, 0, sc->bin);
                if (try_quirc_pass(q, sc->bin, uw, uh, read_any, creds, out_text, out_text_sz, diag))
                    return 1;
            }
        }
    }
    return 0;
}

static uint8_t *load_pgm(const char *path, int *out_w, int *out_h) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    char magic[4] = "";
    int w = 0, h = 0, maxv = 0;
    if (fscanf(f, "%2s %d %d %d", magic, &w, &h, &maxv) != 4 ||
        strcmp(magic, "P5") != 0 || w < 16 || h < 16 || w > 1920 || h > 1080 || maxv != 255) {
        fclose(f);
        return NULL;
    }
    (void)fgetc(f);
    size_t sz = (size_t)w * (size_t)h;
    uint8_t *buf = (uint8_t *)malloc(sz);
    if (!buf || fread(buf, 1, sz, f) != sz) {
        free(buf);
        fclose(f);
        return NULL;
    }
    fclose(f);
    *out_w = w;
    *out_h = h;
    return buf;
}

static uint8_t *load_jpeg_luma_file(const char *path, int *out_w, int *out_h) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    struct stat st;
    if (fstat(fileno(f), &st) != 0 || st.st_size < 32 || st.st_size > 512 * 1024) {
        fclose(f);
        return NULL;
    }
    size_t sz = (size_t)st.st_size;
    uint8_t *jbuf = (uint8_t *)malloc(sz);
    if (!jbuf || fread(jbuf, 1, sz, f) != sz) {
        free(jbuf);
        fclose(f);
        return NULL;
    }
    fclose(f);
    uint8_t *y = NULL;
    int ok = t23_jpeg_decode_luma(jbuf, sz, 1920u, 1080u, &y, out_w, out_h);
    free(jbuf);
    return ok == 0 ? y : NULL;
}

int main(int argc, char **argv) {
    const char *pgm_file    = NULL;
    const char *jpg_file    = NULL;
    const char *wpa_conf    = getenv("T23_WPA_CONF") ? getenv("T23_WPA_CONF") : T23_WPA_CONF_DEF;
    const char *wpa_try     = getenv("T23_WPA_TRY")  ? getenv("T23_WPA_TRY")  : T23_WPA_TRY_DEF;
    const char *net_req     = getenv("T23_NET_REQ")  ? getenv("T23_NET_REQ")  : T23_NET_REQ_DEF;
    const char *net_mode    = getenv("T23_NET_MODE") ? getenv("T23_NET_MODE") : T23_NET_MODE_DEF;
    const char *status_json = getenv("T23_QR_STATUS") ? getenv("T23_QR_STATUS") : T23_QR_STATUS_DEF;
    const char *pid_file    = getenv("T23_QR_PID")    ? getenv("T23_QR_PID")    : T23_QR_PID_DEF;
    const char *lock_path   = getenv("T23_QR_LOCK")   ? getenv("T23_QR_LOCK")   : T23_QR_LOCK_DEF;
    const char *req_flag    = getenv("T23_QR_REQ")    ? getenv("T23_QR_REQ")    : T23_QR_REQ_FLAG;
    int timeout_s = 180;
    int no_beep = 0, force_scan = 0, setup_mode = 0, read_any = 0, continuous = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--pgm") && i + 1 < argc)           pgm_file = argv[++i];
        else if (!strcmp(argv[i], "--jpeg") && i + 1 < argc)     jpg_file = argv[++i];
        else if (!strcmp(argv[i], "--wpa-conf") && i + 1 < argc) wpa_conf = argv[++i];
        else if (!strcmp(argv[i], "--wpa-try") && i + 1 < argc)  wpa_try = argv[++i];
        else if (!strcmp(argv[i], "--net-req") && i + 1 < argc)  net_req = argv[++i];
        else if (!strcmp(argv[i], "--status") && i + 1 < argc)   status_json = argv[++i];
        else if (!strcmp(argv[i], "--pid") && i + 1 < argc)      pid_file = argv[++i];
        else if (!strcmp(argv[i], "--timeout") && i + 1 < argc)  timeout_s = atoi(argv[++i]);
        else if (!strcmp(argv[i], "--no-beep"))                  no_beep = 1;
        else if (!strcmp(argv[i], "--force"))                    force_scan = 1;
        else if (!strcmp(argv[i], "--setup-mode"))               setup_mode = 1;
        else if (!strcmp(argv[i], "--read-any"))                 { read_any = 1; force_scan = 1; }
        else if (!strcmp(argv[i], "--continuous"))               continuous = 1;
        else if (!strcmp(argv[i], "-V") || !strcmp(argv[i], "--version")) {
            puts("t23-qrsetup 1.0 (open-t23-dual, quirc + 6-pass adaptive)");
            return 0;
        }
    }
    const char *mode_str = read_any ? "reader" : (setup_mode ? "setup_mode" : "wifi_setup");

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sa.sa_handler = on_sig;
    sigemptyset(&sa.sa_mask);
    (void)sigaction(SIGINT, &sa, NULL);
    (void)sigaction(SIGTERM, &sa, NULL);
    signal(SIGPIPE, SIG_IGN);

    struct quirc *q = quirc_new();
    if (!q) return 1;
    struct qr_scratch sc;
    memset(&sc, 0, sizeof sc);
    struct wifi_qr_cfg creds;
    memset(&creds, 0, sizeof creds);

    /* Offline single-image test mode (--pgm or --jpeg) */
    if (pgm_file || jpg_file) {
        int w = 0, h = 0;
        uint8_t *img = pgm_file ? load_pgm(pgm_file, &w, &h) : load_jpeg_luma_file(jpg_file, &w, &h);
        if (!img) {
            quirc_destroy(q);
            qr_log("failed to load %s", pgm_file ? pgm_file : jpg_file);
            return 2;
        }
        char qr_text[512] = "";
        struct qr_diag diag;
        memset(&diag, 0, sizeof diag);
        int ok = decode_luma_multi(q, &sc, img, w, h, 1, read_any, &creds, qr_text, sizeof qr_text, &diag);
        free(img);
        qr_scratch_free(&sc);
        quirc_destroy(q);
        if (!ok) {
            qr_log("no %s QR found (cand=%d err=%s)", read_any ? "valid" : "WIFI:",
                   diag.candidates, diag.last_err[0] ? diag.last_err : "none");
            return 1;
        }
        if (read_any) {
            write_qr_status(status_json, 0, mode_str, 1u, (uint32_t)w, (uint32_t)h, &diag,
                            1, 1u, "", qr_text, (int64_t)time(NULL));
            printf("{\"ok\":true,\"mode\":\"reader\",\"text\":\"%s\"}\n", qr_text);
            return 0;
        }
        char werr[128] = "";
        char ssid_copy[33];
        snprintf(ssid_copy, sizeof ssid_copy, "%s", creds.ssid);
        int is_wpa = (creds.sec == WIFI_SEC_WPA);
        int wr = wifi_qr_write_wpa_try(&creds, wpa_try, werr, sizeof werr);
        explicit_bzero(&creds, sizeof creds);
        if (wr != 0) {
            qr_log("write_wpa_try failed: %s", werr);
            return 3;
        }
        printf("{\"ok\":true,\"mode\":\"wifi\",\"ssid\":\"%s\",\"sec\":\"%s\"}\n",
               ssid_copy, is_wpa ? "wpa" : "open");
        return 0;
    }

    if (!force_scan && !setup_mode && !read_any && file_nonempty(wpa_conf)) {
        write_qr_status(status_json, 0, mode_str, 0, 0, 0, NULL, 0, 0, "", "", 0);
        quirc_destroy(q);
        return 0;
    }

    /* Single-instance lock */
    int lock_fd = open(lock_path, O_RDWR | O_CREAT | O_CLOEXEC, 0600);
    if (lock_fd >= 0 && flock(lock_fd, LOCK_EX | LOCK_NB) != 0) {
        close(lock_fd);
        quirc_destroy(q);
        return 0;
    }
    if (pid_file && *pid_file) {
        char pbuf[32];
        int pn = snprintf(pbuf, sizeof pbuf, "%ld\n", (long)getpid());
        if (pn > 0) (void)write_file_atomic(pid_file, pbuf, (size_t)pn, 0644);
    }

    /* Signal t23-capture to boost snapshot ring cadence to ~4 fps during scanning */
    int rfd = open(req_flag, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0644);
    if (rfd >= 0) close(rfd);

    write_qr_status(status_json, 1, mode_str, 0, 0, 0, NULL, 0, 0, "", "", 0);
    qr_log("scanning live VFR1 snap ring (mode=%s continuous=%d timeout=%ds)", mode_str, continuous, timeout_s);

    uint8_t *jbuf = (uint8_t *)malloc(196608u);
    if (!jbuf) {
        (void)unlink(req_flag);
        if (pid_file && *pid_file) (void)unlink(pid_file);
        if (lock_fd >= 0) close(lock_fd);
        quirc_destroy(q);
        return 1;
    }

    struct vf_ring_r sr;
    memset(&sr, 0, sizeof sr);
    int ring_open = 0;
    char snap_path[160] = "";
    (void)vf_ring_path(snap_path, sizeof snap_path, VF_RING_SNAP);

    int64_t deadline = (timeout_s > 0) ? (mono_ms() + (int64_t)timeout_s * 1000LL) : 0;
    int64_t last_chk = mono_ms(), last_status_ms = 0, last_dec_mono = 0, last_dec_ts = 0;
    uint32_t frames = 0, last_w = 0, last_h = 0, decoded_count = 0;
    int found = 0, external_cfg = 0;
    char last_text[512] = "";
    struct qr_diag last_diag;
    memset(&last_diag, 0, sizeof last_diag);

    while (!g_stop) {
        int64_t now = mono_ms();
        if (deadline > 0 && now >= deadline) break;

        if (!force_scan && !read_any && now - last_chk >= 2000) {
            last_chk = now;
            if (setup_mode && (net_mode_is_station(net_mode) || file_nonempty(wpa_try))) {
                qr_log("Wi-Fi configured externally; stopping setup QR scan");
                external_cfg = 1;
                break;
            }
            if (!setup_mode && file_nonempty(wpa_conf)) {
                external_cfg = 1;
                break;
            }
        }

        if (!ring_open && snap_path[0]) {
            if (vf_ring_open(&sr, snap_path) == 0) {
                ring_open = 1;
                vf_ring_seek(&sr, VF_SEEK_NEWEST);
            }
        }

        if (ring_open) {
            struct vf_frame fr;
            int n = vf_ring_read(&sr, &fr, jbuf, 196608u);
            if (n == VF_RING_E_GONE) {
                vf_ring_close_r(&sr);
                ring_open = 0;
            } else if (n > 32) {
                uint8_t *y = NULL;
                int fw = 0, fh = 0;
                if (t23_jpeg_decode_luma(jbuf, (size_t)n, 1920u, 1080u, &y, &fw, &fh) == 0 && y) {
                    frames++;
                    last_w = (uint32_t)fw;
                    last_h = (uint32_t)fh;
                    char cur_text[512] = "";
                    int allow_up = ((frames % 3u) == 0u);
                    int hit = decode_luma_multi(q, &sc, y, fw, fh, allow_up, read_any,
                                                &creds, cur_text, sizeof cur_text, &last_diag);
                    free(y);
                    if (hit) {
                        if (read_any) {
                            int dup = (last_text[0] && !strcmp(last_text, cur_text) && (now - last_dec_mono) < 4000LL);
                            if (!dup) {
                                found = 1;
                                decoded_count++;
                                last_dec_mono = now;
                                last_dec_ts = (int64_t)time(NULL);
                                snprintf(last_text, sizeof last_text, "%s", cur_text);
                                qr_log("decoded QR #%u (%ux%u f=%u)", decoded_count, last_w, last_h, frames);
                                write_qr_status(status_json, continuous ? 1 : 0, mode_str,
                                                frames, last_w, last_h, &last_diag,
                                                1, decoded_count, "", last_text, last_dec_ts);
                                last_status_ms = now;
                                if (!no_beep) play_beep_nonblocking();
                                if (!continuous) break;
                            }
                        } else {
                            found = 1;
                            decoded_count++;
                            last_dec_ts = (int64_t)time(NULL);
                            snprintf(last_text, sizeof last_text, "WIFI:%s", creds.ssid);
                            break;
                        }
                    }
                }
            }
        }

        if (frames == 1u || now - last_status_ms >= 500) {
            last_status_ms = now;
            write_qr_status(status_json, 1, mode_str, frames, last_w, last_h, &last_diag,
                            decoded_count > 0, decoded_count, "", last_text, last_dec_ts);
        }
        usleep(120000);
    }

    if (ring_open) vf_ring_close_r(&sr);
    free(jbuf);
    qr_scratch_free(&sc);
    quirc_destroy(q);
    (void)unlink(req_flag);

    int rc = (external_cfg || (read_any && found)) ? 0 : 1;
    if (read_any) {
        write_qr_status(status_json, 0, mode_str, frames, last_w, last_h, &last_diag,
                        decoded_count > 0, decoded_count, "", last_text, last_dec_ts);
    } else if (found) {
        char werr[128] = "";
        char ssid_copy[33];
        snprintf(ssid_copy, sizeof ssid_copy, "%s", creds.ssid);
        qr_log("decoded Wi-Fi QR (ssid=%s) after %u frames", ssid_copy, frames);
        if (!no_beep) play_beep_nonblocking();
        int wr = wifi_qr_write_wpa_try(&creds, wpa_try, werr, sizeof werr);
        explicit_bzero(&creds, sizeof creds);
        if (wr == 0 && wifi_qr_request_net_try(net_req) == 0) {
            write_qr_status(status_json, 0, mode_str, frames, last_w, last_h, &last_diag,
                            1, decoded_count, ssid_copy, "", last_dec_ts);
            rc = 0;
        } else {
            qr_log("failed to apply Wi-Fi QR: %s", werr);
            write_qr_status(status_json, 0, mode_str, frames, last_w, last_h, &last_diag,
                            0, 0, "", "", 0);
        }
    } else {
        write_qr_status(status_json, 0, mode_str, frames, last_w, last_h, &last_diag,
                        0, 0, "", "", 0);
    }

    if (pid_file && *pid_file) (void)unlink(pid_file);
    if (lock_fd >= 0) close(lock_fd);
    return rc;
}

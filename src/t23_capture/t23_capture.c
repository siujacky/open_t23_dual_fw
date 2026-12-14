/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_capture.c - Clean-room GPL-2.0-or-later OpenIMP + open-tx-isp dual-sensor
 * capture daemon & VFR1 frame-ring producer for Ingenic T23N Dual-Lens (O-KAM QC6).
 *
 * Pipeline (compiled with -DT23_WITH_OPENIMP -DPLATFORM_T23 against Lu-Fi/openimp
 * libopenimp_t23.a, native Helix H.264/JPEG encoder, zero OEM libimp blobs):
 *   open-tx-isp (/dev/tx-isp, mipi_switch_gpio=7)
 *     -> IMP_ISP_* (auto-detected OS02N10/OS02N10S1 or GC1084/GC1084S1)
 *     -> IMP_FrameSource_* (Chn0 Main NV12, Chn1 View NV12)
 *     -> IMP_Encoder_* (Chn0 H.264 Main, Chn1 H.264 View, Chn2 JPEG Snap)
 *     -> VFR1 shared-memory rings ($VF_RUNDIR/ring/{main.h264,view.h264,snap.jpg})
 *     -> vf-rtspd / onvifd / vf-ringcat
 *
 * Strictly zero shell execution. Supports --self-test and --synthetic <N> [--hold-ms <M>]
 * for host ASan/UBSan and qemu-mipsel-static VFR1 E2E verification without /dev/tx-isp.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include "t23_dual_hw_map.h"
#include "t23_osd_font.h"
#include "vf_ring.h"

#ifdef T23_WITH_OPENIMP
#include <imp/imp_common.h>
#include <imp/imp_encoder.h>
#include <imp/imp_framesource.h>
#include <imp/imp_isp.h>
#include <imp/imp_system.h>
#include <openimp/openimp_encoder_telemetry.h>

extern int OpenIMP_P0_GetState(uint32_t *generation, uint32_t *roots,
                               uint32_t *active_handles, uint32_t *bound_edges);
#endif

#define T23_LENS_PARAM_DEFAULT "/sys/module/tx_isp_t23/parameters/mipi_active_lens"
#define T23_LENS_MODE_DEFAULT  "/run/t23/lens_mode"
#define T23_CAPTURE_PID_PATH   "/run/t23/capture.pid"

/* Right-sized VFR1 ring budgets for 64 MiB DDR T23N (~1 MiB total tmpfs) */
#define T23_RING_MAIN_SLOTS 128u
#define T23_RING_MAIN_CAP   (512u << 10)
#define T23_RING_MAIN_MAXF  (256u << 10)
#define T23_RING_VIEW_SLOTS 128u
#define T23_RING_VIEW_CAP   (256u << 10)
#define T23_RING_VIEW_MAXF  (128u << 10)
#define T23_RING_SNAP_SLOTS 8u
#define T23_RING_SNAP_CAP   (256u << 10)
#define T23_RING_SNAP_MAXF  (128u << 10)

struct sensor_pair {
    const char *name;
    const char *sensor0;
    const char *sensor1;
    const char *mod0;
    const char *mod1;
    const char *iq0;
    const char *iq1;
    uint8_t i2c0;
    uint8_t i2c1;
    uint32_t main_w;
    uint32_t main_h;
    uint32_t view_w;
    uint32_t view_h;
    uint32_t fps;
    uint32_t main_kbps;
    uint32_t view_kbps;
};

static const struct sensor_pair PAIRS[] = {
    {
        "gc1084_double", "gc1084", "gc1084s1",
        "sensor_gc1084_t23_double.ko", "sensor_gc1084s1_t23_double.ko",
        "gc1084-t23.bin", "gc1084s1-t23.bin",
        T23_SNS_GC1084_S0_ADDR, T23_SNS_GC1084_S1_ADDR,
        1280u, 720u, 640u, 368u, 25u, 1500u, 768u
    },
    {
        "os02n10_double", "os02n10", "os02n10s1",
        "sensor_os02n10_t23_double.ko", "sensor_os02n10s1_t23_double.ko",
        "os02n10-t23.bin", "os02n10s1-t23.bin",
        T23_SNS_OS02N10_S0_ADDR, T23_SNS_OS02N10_S1_ADDR,
        1920u, 1080u, 640u, 368u, 15u, 2048u, 512u
    },
};

/* Minimal synthetic H.264 Annex-B AU (SPS + PPS + IDR slice) for QEMU/ASan VFR1 testing */
static const uint8_t SYNTH_SPS[] = {
    0x67, 0x4d, 0x00, 0x1f, 0x9a, 0x74, 0x05, 0x01,
    0xed, 0x80, 0x88, 0x00, 0x00, 0x03, 0x00, 0x08,
    0x00, 0x00, 0x03, 0x01, 0xe0, 0x78, 0xc1, 0x95
};
static const uint8_t SYNTH_PPS[] = {
    0x68, 0xee, 0x3c, 0x80
};
static const uint8_t SYNTH_H264_AU[] = {
    0x00, 0x00, 0x00, 0x01,
    0x67, 0x4d, 0x00, 0x1f, 0x9a, 0x74, 0x05, 0x01,
    0xed, 0x80, 0x88, 0x00, 0x00, 0x03, 0x00, 0x08,
    0x00, 0x00, 0x03, 0x01, 0xe0, 0x78, 0xc1, 0x95,
    0x00, 0x00, 0x00, 0x01,
    0x68, 0xee, 0x3c, 0x80,
    0x00, 0x00, 0x00, 0x01,
    0x65, 0x88, 0x84, 0x00, 0x33, 0xff
};

/* Minimal valid JFIF JPEG (SOI .. EOI) for QEMU/ASan snapshot ring testing */
static const uint8_t SYNTH_JPEG[] = {
    0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46,
    0x49, 0x46, 0x00, 0x01, 0x01, 0x00, 0x00, 0x01,
    0x00, 0x01, 0x00, 0x00, 0xff, 0xdb, 0x00, 0x43,
    0x00, 0x08, 0x06, 0x06, 0x07, 0x06, 0x05, 0x08,
    0x07, 0x07, 0x07, 0x09, 0x09, 0x08, 0x0a, 0x0c,
    0x14, 0x0d, 0x0c, 0x0b, 0x0b, 0x0c, 0x19, 0x12,
    0x13, 0x0f, 0x14, 0x1d, 0x1a, 0x1f, 0x1e, 0x1d,
    0x1a, 0x1c, 0x1c, 0x20, 0x24, 0x2e, 0x27, 0x20,
    0x22, 0x2c, 0x23, 0x1c, 0x1c, 0x28, 0x37, 0x29,
    0x2c, 0x30, 0x31, 0x34, 0x34, 0x34, 0x1f, 0x27,
    0x39, 0x3d, 0x38, 0x32, 0x3c, 0x2e, 0x33, 0x34,
    0x32, 0xff, 0xc0, 0x00, 0x0b, 0x08, 0x00, 0x01,
    0x00, 0x01, 0x01, 0x01, 0x11, 0x00, 0xff, 0xc4,
    0x00, 0x14, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0xff, 0xda, 0x00, 0x08,
    0x01, 0x01, 0x00, 0x00, 0x3f, 0x00, 0x7f, 0x00,
    0xff, 0xd9
};

static volatile sig_atomic_t g_stop = 0;
static volatile sig_atomic_t g_lens_sync = 0;

static void on_term(int sig) {
    (void)sig;
    g_stop = 1;
}

static void on_usr1(int sig) {
    (void)sig;
    g_lens_sync = 1;
}

static const struct sensor_pair *detect_pair(const char *sinfo_path) {
    FILE *f = fopen(sinfo_path, "r");
    if (!f) return &PAIRS[0];
    char buf[256];
    memset(buf, 0, sizeof buf);
    size_t n = fread(buf, 1, sizeof buf - 1, f);
    buf[n] = '\0';
    fclose(f);
    if (strstr(buf, "os02n10")) return &PAIRS[1];
    if (strstr(buf, "gc1084"))  return &PAIRS[0];
    return &PAIRS[0];
}

static int read_active_lens(const char *lens_param) {
    FILE *f = fopen(lens_param, "r");
    if (!f) return 0;
    int v = 0;
    if (fscanf(f, "%d", &v) != 1) v = 0;
    fclose(f);
    return v ? 1 : 0;
}

static int read_lens_mode(const char *lens_param) {
    const char *mpath = getenv("T23_LENS_MODE_PATH");
    if (!mpath || !mpath[0]) mpath = T23_LENS_MODE_DEFAULT;
    FILE *f = fopen(mpath, "r");
    if (f) {
        int v = 0;
        if (fscanf(f, "%d", &v) == 1 && v >= 0 && v <= 3) {
            fclose(f);
            return v;
        }
        fclose(f);
    }
    return read_active_lens(lens_param);
}

static uint64_t us_to_pts90k(uint64_t us) {
    return (us / 1000000ULL) * 90000ULL + ((us % 1000000ULL) * 9ULL) / 100ULL;
}

static int write_text_atomic(const char *path, const char *data) {
    if (!path || !path[0] || !data) return -1;
    char tmp[320];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) return -1;
    int fd = mkstemp(tmp);
    if (fd < 0) return -1;
    (void)fchmod(fd, 0644);
    size_t len = strlen(data), off = 0;
    while (off < len) {
        ssize_t w = write(fd, data + off, len - off);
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
    int close_ok = (close(fd) == 0);
    int rc = (close_ok && rename(tmp, path) == 0) ? 0 : -1;
    if (rc != 0) (void)unlink(tmp);
    return rc;
}

static void json_escape_str(const char *src, char *dst, size_t cap) {
    if (!dst || cap == 0) return;
    size_t o = 0;
    if (src) {
        for (const unsigned char *p = (const unsigned char *)src; *p && o + 2 < cap; p++) {
            unsigned char c = *p;
            if (c == '"' || c == '\\') {
                if (o + 3 >= cap) break;
                dst[o++] = '\\';
                dst[o++] = (char)c;
            } else if (c >= 0x20u && c < 0x7fu) {
                dst[o++] = (char)c;
            }
        }
    }
    dst[o] = '\0';
}

#ifdef T23_WITH_OPENIMP
static int read_mipi_lens_hw(const char *lens_param) {
    int fd = open(lens_param, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    char buf[16];
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0) return -1;
    buf[n] = '\0';
    if (buf[0] == '0') return 0;
    if (buf[0] == '1') return 1;
    return -1;
}

static int write_mipi_lens(const char *lens_param, int lens) {
    int fd = open(lens_param, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t wr = write(fd, lens ? "1\n" : "0\n", 2);
    close(fd);
    return (wr == 2) ? 0 : -1;
}
#endif

static void write_pidfile(void) {
    char buf[32];
    snprintf(buf, sizeof buf, "%ld\n", (long)getpid());
    (void)write_text_atomic(T23_CAPTURE_PID_PATH, buf);
}

static void sleep_ms(uint32_t ms) {
    struct timespec ts;
    ts.tv_sec = (time_t)(ms / 1000u);
    ts.tv_nsec = (long)((ms % 1000u) * 1000000u);
    nanosleep(&ts, NULL);
}

struct cap_rings {
    struct vf_ring_w main_r;
    struct vf_ring_w view_r;
    struct vf_ring_w snap_r;
    struct vf_ring_desc main_desc;
    struct vf_ring_desc view_desc;
    struct vf_ring_desc snap_desc;
};

static int open_rings(struct cap_rings *cr, const struct sensor_pair *sp) {
    memset(cr, 0, sizeof *cr);
    if (vf_mkdirs(VF_SUB_RING, 0755) != 0)
        return -1;

    cr->main_desc.width = sp->main_w;
    cr->main_desc.height = sp->main_h;
    cr->main_desc.fps_num = sp->fps;
    cr->main_desc.fps_den = 1u;
    cr->main_desc.bitrate_kbps = sp->main_kbps;
    cr->main_desc.gop = sp->fps * 2u;

    cr->view_desc.width = sp->view_w;
    cr->view_desc.height = sp->view_h;
    cr->view_desc.fps_num = sp->fps;
    cr->view_desc.fps_den = 1u;
    cr->view_desc.bitrate_kbps = sp->view_kbps;
    cr->view_desc.gop = sp->fps * 2u;

    cr->snap_desc.width = sp->view_w;
    cr->snap_desc.height = sp->view_h;
    cr->snap_desc.fps_num = 1u;
    cr->snap_desc.fps_den = 1u;

    char p_main[128], p_view[128], p_snap[128];
    if (vf_ring_path(p_main, sizeof p_main, VF_RING_MAIN) != 0 ||
        vf_ring_path(p_view, sizeof p_view, VF_RING_VIEW) != 0 ||
        vf_ring_path(p_snap, sizeof p_snap, VF_RING_SNAP) != 0)
        return -1;

    struct vf_ring_cfg c_main = {
        .name = VF_RING_MAIN, .kind = VF_KIND_H264, .stream = VF_STREAM_MAIN,
        .clock_rate = VF_CLOCK_VIDEO, .nslots = T23_RING_MAIN_SLOTS,
        .data_cap = T23_RING_MAIN_CAP, .max_frame = T23_RING_MAIN_MAXF,
        .desc = &cr->main_desc,
    };
    struct vf_ring_cfg c_view = {
        .name = VF_RING_VIEW, .kind = VF_KIND_H264, .stream = VF_STREAM_VIEW,
        .clock_rate = VF_CLOCK_VIDEO, .nslots = T23_RING_VIEW_SLOTS,
        .data_cap = T23_RING_VIEW_CAP, .max_frame = T23_RING_VIEW_MAXF,
        .desc = &cr->view_desc,
    };
    struct vf_ring_cfg c_snap = {
        .name = VF_RING_SNAP, .kind = VF_KIND_JPEG, .stream = VF_STREAM_SNAP,
        .clock_rate = VF_CLOCK_VIDEO, .nslots = T23_RING_SNAP_SLOTS,
        .data_cap = T23_RING_SNAP_CAP, .max_frame = T23_RING_SNAP_MAXF,
        .desc = &cr->snap_desc,
    };

    if (vf_ring_create(&cr->main_r, p_main, &c_main) != 0)
        return -1;
    if (vf_ring_create(&cr->view_r, p_view, &c_view) != 0) {
        vf_ring_close(&cr->main_r);
        return -1;
    }
    if (vf_ring_create(&cr->snap_r, p_snap, &c_snap) != 0) {
        vf_ring_close(&cr->view_r);
        vf_ring_close(&cr->main_r);
        return -1;
    }
    return 0;
}

static void close_rings(struct cap_rings *cr) {
    vf_ring_close(&cr->snap_r);
    vf_ring_close(&cr->view_r);
    vf_ring_close(&cr->main_r);
}

static void emit_status(const char *status_out, const struct sensor_pair *sp,
                        int isp_ok, int active_lens, const char *mode,
                        const char *openimp_ver, const char *cpu_info,
                        uint32_t frames_main, uint32_t frames_snap,
                        int vfr1_ok, uint64_t last_frame_ms, int print_stdout) {
    uint64_t now_ms = vf_mono_ms();
    int64_t frame_age_ms = (last_frame_ms > 0 && now_ms >= last_frame_ms)
                           ? (int64_t)(now_ms - last_frame_ms)
                           : (frames_main > 0 ? 0 : -1);
    const char *vf_state = (!strcmp(mode, "openimp-live") || !strcmp(mode, "openimp-dual-sbs") ||
                            !strcmp(mode, "synthetic") || !strcmp(mode, "self-test"))
                           ? "running" : "starting";
    char ver_esc[128], cpu_esc[64];
    json_escape_str(openimp_ver, ver_esc, sizeof ver_esc);
    json_escape_str(cpu_info, cpu_esc, sizeof cpu_esc);
    char json[1280];
    int jn = snprintf(json, sizeof json,
             "{\"ok\":true,\"state\":\"%s\",\"mono_ms\":%llu,\"last_frame_age_ms\":%lld,"
             "\"platform\":\"open-t23-dual\",\"dual_lens\":true,"
             "\"isp_driver\":\"open-tx-isp\",\"encoder\":\"native-helix\","
             "\"openimp_linked\":%s,\"openimp_version\":\"%s\",\"cpu\":\"%s\","
             "\"mode\":\"%s\",\"sensor_pair\":\"%s\",\"mod0\":\"%s\",\"mod1\":\"%s\","
             "\"iq0\":\"%s\",\"iq1\":\"%s\",\"i2c0\":\"0x%02x\",\"i2c1\":\"0x%02x\","
             "\"mipi_switch_gpio\":%d,\"reset_gpio\":%d,\"active_lens\":%d,"
             "\"isp_present\":%s,\"vfr1_ok\":%s,\"frames_main\":%u,\"frames_snap\":%u}\n",
             vf_state, (unsigned long long)now_ms, (long long)frame_age_ms,
#ifdef T23_WITH_OPENIMP
             "true",
#else
             "false",
#endif
             ver_esc, cpu_esc, mode,
             sp->name, sp->mod0, sp->mod1, sp->iq0, sp->iq1, sp->i2c0, sp->i2c1,
             T23_GPIO_MIPI_SWITCH, T23_GPIO_SENSOR_RST, active_lens,
             isp_ok ? "true" : "false", vfr1_ok ? "true" : "false",
             frames_main, frames_snap);

    if (jn > 0 && (size_t)jn < sizeof json) {
        if (write_text_atomic(status_out, json) != 0) {
            FILE *f = fopen(status_out, "w");
            if (f) {
                fputs(json, f);
                fclose(f);
            }
        }
        if (print_stdout)
            fputs(json, stdout);
    }
}

static int run_synthetic_mode(const struct sensor_pair *sp, const char *status_out,
                              const char *openimp_ver, const char *cpu_info,
                              int isp_ok, int active_lens,
                              uint32_t count, uint32_t hold_ms, int self_test) {
    struct cap_rings cr;
    if (open_rings(&cr, sp) != 0) {
        fprintf(stderr, "t23-capture: failed to create VFR1 rings under %s\n", vf_rundir());
        return 1;
    }

    memcpy(cr.main_desc.sps, SYNTH_SPS, sizeof SYNTH_SPS);
    cr.main_desc.sps_len = (uint16_t)sizeof SYNTH_SPS;
    memcpy(cr.main_desc.pps, SYNTH_PPS, sizeof SYNTH_PPS);
    cr.main_desc.pps_len = (uint16_t)sizeof SYNTH_PPS;
    vf_ring_set_desc(&cr.main_r, &cr.main_desc);

    memcpy(cr.view_desc.sps, SYNTH_SPS, sizeof SYNTH_SPS);
    cr.view_desc.sps_len = (uint16_t)sizeof SYNTH_SPS;
    memcpy(cr.view_desc.pps, SYNTH_PPS, sizeof SYNTH_PPS);
    cr.view_desc.pps_len = (uint16_t)sizeof SYNTH_PPS;
    vf_ring_set_desc(&cr.view_r, &cr.view_desc);

    uint64_t t0 = vf_mono_us();
    uint32_t main_sent = 0, snap_sent = 0;
    for (uint32_t i = 0; i < count; i++) {
        uint64_t now_us = vf_mono_us();
        struct vf_frame fh;
        memset(&fh, 0, sizeof fh);
        fh.flags = VF_FF_KEY | VF_FF_PARAMS;
        fh.src_seq = i + 1u;
        fh.pts = us_to_pts90k(now_us - t0) + (uint64_t)i * 6000ULL;
        fh.mono_us = now_us;

        if (vf_ring_put(&cr.main_r, SYNTH_H264_AU, (uint32_t)sizeof SYNTH_H264_AU, &fh) < 0 ||
            vf_ring_put(&cr.view_r, SYNTH_H264_AU, (uint32_t)sizeof SYNTH_H264_AU, &fh) < 0) {
            close_rings(&cr);
            return 1;
        }
        main_sent++;

        struct vf_frame fj;
        memset(&fj, 0, sizeof fj);
        fj.flags = VF_FF_KEY;
        fj.src_seq = i + 1u;
        fj.pts = fh.pts;
        fj.mono_us = now_us;
        if (vf_ring_put(&cr.snap_r, SYNTH_JPEG, (uint32_t)sizeof SYNTH_JPEG, &fj) < 0) {
            close_rings(&cr);
            return 1;
        }
        snap_sent++;
    }

    int vfr1_ok = 1;
    if (self_test) {
        char p_main[128], p_snap[128];
        vf_ring_path(p_main, sizeof p_main, VF_RING_MAIN);
        vf_ring_path(p_snap, sizeof p_snap, VF_RING_SNAP);
        struct vf_ring_r rm, rs;
        struct vf_frame fm, fs;
        uint8_t buf[256];
        int n1 = -1, n2 = -1;
        if (vf_ring_open(&rm, p_main) == 0) {
            n1 = vf_ring_read(&rm, &fm, buf, sizeof buf);
            if (n1 != (int)sizeof SYNTH_H264_AU || memcmp(buf, SYNTH_H264_AU, sizeof SYNTH_H264_AU) != 0)
                vfr1_ok = 0;
            vf_ring_close_r(&rm);
        } else {
            vfr1_ok = 0;
        }
        if (vf_ring_open(&rs, p_snap) == 0) {
            n2 = vf_ring_read(&rs, &fs, buf, sizeof buf);
            if (n2 != (int)sizeof SYNTH_JPEG || memcmp(buf, SYNTH_JPEG, sizeof SYNTH_JPEG) != 0)
                vfr1_ok = 0;
            vf_ring_close_r(&rs);
        } else {
            vfr1_ok = 0;
        }
    }

    emit_status(status_out, sp, isp_ok, active_lens,
                self_test ? "self-test" : "synthetic",
                openimp_ver, cpu_info, main_sent, snap_sent, vfr1_ok, vf_mono_ms(), 1);
    fflush(stdout);

    if (hold_ms > 0) {
        uint64_t end_ms = vf_mono_ms() + hold_ms;
        while (!g_stop && vf_mono_ms() < end_ms) {
            vf_ring_heartbeat(&cr.main_r);
            vf_ring_heartbeat(&cr.view_r);
            vf_ring_heartbeat(&cr.snap_r);
            sleep_ms(50u);
        }
    }

    close_rings(&cr);
    return vfr1_ok ? 0 : 1;
}

#ifdef T23_WITH_OPENIMP
static int update_h264_sps_pps(struct vf_ring_w *rw, struct vf_ring_desc *desc,
                               const uint8_t *nal, uint32_t len, uint32_t nalu_type) {
    /* Strip 3- or 4-byte Annex-B start code before storing parameter set in VFR1 header */
    uint32_t skip = 0;
    if (len >= 4u && nal[0] == 0 && nal[1] == 0 && nal[2] == 0 && nal[3] == 1)
        skip = 4u;
    else if (len >= 3u && nal[0] == 0 && nal[1] == 0 && nal[2] == 1)
        skip = 3u;
    const uint8_t *raw = nal + skip;
    uint32_t rlen = len - skip;
    if (rlen == 0 || rlen > VF_RING_PARAM_MAX)
        return 0;

    int changed = 0;
    if (nalu_type == IMP_H264_NAL_SPS) {
        if (desc->sps_len != rlen || memcmp(desc->sps, raw, rlen) != 0) {
            memcpy(desc->sps, raw, rlen);
            desc->sps_len = (uint16_t)rlen;
            changed = 1;
        }
    } else if (nalu_type == IMP_H264_NAL_PPS) {
        if (desc->pps_len != rlen || memcmp(desc->pps, raw, rlen) != 0) {
            memcpy(desc->pps, raw, rlen);
            desc->pps_len = (uint16_t)rlen;
            changed = 1;
        }
    }
    if (changed)
        vf_ring_set_desc(rw, desc);
    return changed;
}

static int publish_imp_stream(struct vf_ring_w *rw, struct vf_ring_desc *desc,
                              const IMPEncoderStream *st, int is_jpeg, uint32_t extra_flags) {
    if (!st || !st->pack || st->packCount == 0)
        return 0;
    uint32_t total = 0;
    for (uint32_t i = 0; i < st->packCount; i++) {
        if (st->pack[i].length == 0 || st->pack[i].virAddr == 0)
            continue;
        if (total > UINT32_MAX - st->pack[i].length)
            return -1;
        total += st->pack[i].length;
    }
    if (total == 0)
        return 0;

    uint8_t *dst = (uint8_t *)vf_ring_reserve(rw, total);
    if (!dst)
        return -1;

    uint32_t off = 0;
    uint32_t flags = (is_jpeg ? VF_FF_KEY : 0u) | extra_flags;
    int64_t ts_us = st->pack[0].timestamp;

    for (uint32_t i = 0; i < st->packCount; i++) {
        uint32_t plen = st->pack[i].length;
        const uint8_t *src = (const uint8_t *)(uintptr_t)st->pack[i].virAddr;
        if (plen == 0 || !src)
            continue;
        memcpy(dst + off, src, plen);
        off += plen;
        if (!is_jpeg) {
            uint32_t nt = (uint32_t)st->pack[i].dataType.h264Type;
            if (nt == IMP_H264_NAL_SLICE_IDR)
                flags |= VF_FF_KEY;
            else if (nt == IMP_H264_NAL_SPS || nt == IMP_H264_NAL_PPS) {
                flags |= VF_FF_PARAMS;
                if (update_h264_sps_pps(rw, desc, src, plen, nt))
                    flags |= VF_FF_CONFIG;
            }
        }
    }

    uint64_t now_us = vf_mono_us();
    struct vf_frame fr;
    memset(&fr, 0, sizeof fr);
    fr.flags = flags;
    fr.src_seq = st->seq;
    fr.pts = us_to_pts90k((ts_us > 0) ? (uint64_t)ts_us : now_us);
    fr.mono_us = now_us;
    return (vf_ring_commit(rw, off, &fr) >= 0) ? 1 : -1;
}

static void init_h264_chn_attr(IMPEncoderCHNAttr *attr, uint32_t w, uint32_t h,
                               uint32_t fps, uint32_t kbps) {
    memset(attr, 0, sizeof *attr);
    attr->encAttr.enType = PT_H264;
    attr->encAttr.profile = 1u; /* Main profile */
    attr->encAttr.picWidth = w;
    attr->encAttr.picHeight = h;
    attr->encAttr.bufSize = (w * h * 3u) / 4u;
    attr->rcAttr.outFrmRate.frmRateNum = fps;
    attr->rcAttr.outFrmRate.frmRateDen = 1u;
    attr->rcAttr.maxGop = fps;
    attr->rcAttr.attrRcMode.rcMode = IMP_ENC_RC_MODE_CBR;
    attr->rcAttr.attrRcMode.attrH264Cbr.maxQp = 42u;
    attr->rcAttr.attrRcMode.attrH264Cbr.minQp = 22u;
    attr->rcAttr.attrRcMode.attrH264Cbr.outBitRate = kbps;
    attr->rcAttr.attrRcMode.attrH264Cbr.iBiasLvl = 0;
    attr->rcAttr.attrRcMode.attrH264Cbr.frmQPStep = 3u;
    attr->rcAttr.attrRcMode.attrH264Cbr.gopQPStep = 15u;
    attr->rcAttr.attrRcMode.attrH264Cbr.adaptiveMode = false;
    attr->rcAttr.attrRcMode.attrH264Cbr.gopRelation = false;
    attr->bEnableIvdc = false;
}

static void init_jpeg_chn_attr(IMPEncoderCHNAttr *attr, uint32_t w, uint32_t h) {
    memset(attr, 0, sizeof *attr);
    attr->encAttr.enType = PT_JPEG;
    attr->encAttr.picWidth = w;
    attr->encAttr.picHeight = h;
    attr->encAttr.bufSize = (w * h * 3u) / 4u;
    attr->rcAttr.outFrmRate.frmRateNum = 1u;
    attr->rcAttr.outFrmRate.frmRateDen = 1u;
    attr->rcAttr.maxGop = 1u;
    attr->rcAttr.attrRcMode.rcMode = IMP_ENC_RC_MODE_FIXQP;
    attr->rcAttr.attrRcMode.attrH264FixQp.qp = 75u;
    attr->bEnableIvdc = false;
}

struct live_counters {
    uint32_t frames_main;
    uint32_t frames_snap;
    uint32_t sbs_seq;
    uint64_t last_frame_ms;
    uint64_t last_status_ms;
};

struct snap_ctx {
    struct cap_rings *cr;
    struct live_counters *cnt;
    int running;
};

static void *snap_thread_fn(void *arg) {
    struct snap_ctx *sc = (struct snap_ctx *)arg;
    uint64_t next_ms = 0;
    while (!g_stop && __atomic_load_n(&sc->running, __ATOMIC_ACQUIRE)) {
        uint64_t now_ms = vf_mono_ms();
        if (now_ms < next_ms) {
            sleep_ms(50u);
            continue;
        }
        if (IMP_Encoder_PollingStream(2, 200u) == 0) {
            IMPEncoderStream st;
            if (IMP_Encoder_GetStream(2, &st, 0) == 0) {
                if (publish_imp_stream(&sc->cr->snap_r, &sc->cr->snap_desc, &st, 1, 0u) > 0)
                    __atomic_fetch_add(&sc->cnt->frames_snap, 1u, __ATOMIC_RELAXED);
                (void)IMP_Encoder_ReleaseStream(2, &st);
                uint64_t interval_ms = (access("/run/t23/qr_scan.req", F_OK) == 0) ? 250u : 1000u;
                next_ms = vf_mono_ms() + interval_ms;
            }
        } else {
            sleep_ms(50u);
        }
    }
    return NULL;
}

static int publish_annexb_au(struct vf_ring_w *rw, struct vf_ring_desc *desc,
                             const uint8_t *au, uint32_t len, uint32_t seq, uint32_t extra_flags) {
    if (!au || len < 5u) return 0;
    uint32_t flags = extra_flags;
    uint32_t i = 0;
    while (i + 4u <= len) {
        uint32_t sc_len = 0;
        if (au[i] == 0 && au[i + 1] == 0 && au[i + 2] == 0 && au[i + 3] == 1)
            sc_len = 4u;
        else if (au[i] == 0 && au[i + 1] == 0 && au[i + 2] == 1)
            sc_len = 3u;
        if (sc_len == 0) {
            i++;
            continue;
        }
        uint32_t nal_start = i;
        uint32_t j = i + sc_len;
        while (j + 3u <= len) {
            if (au[j] == 0 && au[j + 1] == 0 &&
                (au[j + 2] == 1 || (j + 3u < len && au[j + 2] == 0 && au[j + 3] == 1)))
                break;
            j++;
        }
        uint32_t nal_end = (j + 3u <= len) ? j : len;
        if (nal_start + sc_len < nal_end) {
            uint8_t ntype = au[nal_start + sc_len] & 0x1fu;
            if (ntype == 5u) flags |= VF_FF_KEY;
            else if (ntype == 7u) {
                flags |= VF_FF_PARAMS;
                if (update_h264_sps_pps(rw, desc, au + nal_start, nal_end - nal_start, IMP_H264_NAL_SPS))
                    flags |= VF_FF_CONFIG;
            } else if (ntype == 8u) {
                flags |= VF_FF_PARAMS;
                if (update_h264_sps_pps(rw, desc, au + nal_start, nal_end - nal_start, IMP_H264_NAL_PPS))
                    flags |= VF_FF_CONFIG;
            }
        }
        i = nal_end;
    }

    uint64_t now_us = vf_mono_us();
    int64_t imp_us = IMP_System_GetTimeStamp();
    struct vf_frame fr;
    memset(&fr, 0, sizeof fr);
    fr.flags = flags;
    fr.src_seq = seq;
    fr.pts = us_to_pts90k((imp_us > 0) ? (uint64_t)imp_us : now_us);
    fr.mono_us = now_us;
    return (vf_ring_put(rw, au, len, &fr) >= 0) ? 1 : -1;
}

static void init_yuv_h264_in(IMPEncoderYuvIn *in, uint32_t fps, uint32_t kbps) {
    memset(in, 0, sizeof *in);
    in->type = PT_H264;
    in->mode.rcMode = IMP_ENC_RC_MODE_CBR;
    in->mode.attrH264Cbr.maxQp = 42u;
    in->mode.attrH264Cbr.minQp = 22u;
    in->mode.attrH264Cbr.outBitRate = kbps;
    in->mode.attrH264Cbr.iBiasLvl = 0;
    in->mode.attrH264Cbr.frmQPStep = 3u;
    in->mode.attrH264Cbr.gopQPStep = 15u;
    in->mode.attrH264Cbr.adaptiveMode = false;
    in->mode.attrH264Cbr.gopRelation = false;
    in->outFrmRate.frmRateNum = fps;
    in->outFrmRate.frmRateDen = 1u;
    in->maxGop = fps * 2u;
}

static void nv12_clear_canvas(uint8_t *buf, uint32_t w, uint32_t h, int vertical_stack) {
    size_t y_sz = (size_t)w * h;
    memset(buf, 16, y_sz);
    memset(buf + y_sz, 128, y_sz / 2u);
    if (vertical_stack) {
        /* Subtle 2px neutral horizontal divider separating Top (Lens 0) and Bottom (Lens 1) */
        uint32_t midy = (h / 2u) & ~1u;
        if (midy >= 2u && midy + 2u <= h) {
            memset(buf + (size_t)(midy - 1u) * w, 96, w);
            memset(buf + (size_t)midy * w, 96, w);
        }
        return;
    }
    /* Subtle 2px neutral center divider separating Left (Lens 0) and Right (Lens 1) */
    uint32_t mid = (w / 2u) & ~1u;
    if (mid >= 2u && mid + 2u <= w) {
        for (uint32_t y = 0; y < h; y++) {
            buf[(size_t)y * w + mid - 1u] = 96;
            buf[(size_t)y * w + mid] = 96;
        }
    }
}

/* Fast cached-RAM blit of 640x360 FrameSource NV12 frame into Top (slot=0) or Bottom (slot=1)
 * half of stacked 640x720 VBM main canvas and 320x368 cached view canvas (100% native 16:9 aspect
 * on both lenses, zero horizontal stretching or cropping). */
static void tb_blit_half(const IMPFrameInfo *fr, int slot, uint8_t *src_cached, size_t src_cap,
                         uint8_t *main_nv12, uint32_t mw, uint32_t mh,
                         uint8_t *view_nv12, uint32_t vw, uint32_t vh) {
    if (!fr || !fr->virAddr || !main_nv12 || !view_nv12 || fr->width < 64u || fr->height < 64u) return;
    const uint32_t sw = fr->width, sh = fr->height;
    const uint32_t aligned_sh = (sh + 15u) & ~15u;
    const size_t y_bytes = (size_t)sw * sh;
    const size_t uv_bytes = y_bytes / 2u;
    const size_t aligned_uv_off = (size_t)sw * aligned_sh;
    const size_t src_uv_off = ((size_t)fr->size >= aligned_uv_off + uv_bytes) ? aligned_uv_off : y_bytes;
    if ((size_t)fr->size < src_uv_off + uv_bytes) return;
    const uint8_t *raw = (const uint8_t *)(uintptr_t)fr->virAddr;

    const uint8_t *sy = raw;
    const uint8_t *suv = raw + src_uv_off;
    if (src_cached && y_bytes + uv_bytes <= src_cap) {
        memcpy(src_cached, raw, y_bytes);
        memcpy(src_cached + y_bytes, raw + src_uv_off, uv_bytes);
        sy = src_cached;
        suv = src_cached + y_bytes;
    }

    /* Main canvas (640x720 VBM): Top = Lens 0 (y=0..359), Bottom = Lens 1 (y=360..719) */
    uint32_t half_mh = (mh / 2u) & ~1u;
    uint32_t copy_w = ((sw <= mw) ? sw : mw) & ~1u;
    uint32_t copy_h = ((sh <= half_mh) ? sh : half_mh) & ~1u;
    uint32_t mx = ((mw - copy_w) / 2u) & ~1u;
    uint32_t my_pad = ((half_mh - copy_h) / 2u) & ~1u;
    uint32_t my = (slot ? half_mh : 0u) + my_pad;
    uint8_t *my_dst = main_nv12;
    uint8_t *muv_dst = main_nv12 + (size_t)mw * mh;
    if (copy_w == mw && sw == mw && mx == 0u) {
        memcpy(my_dst + (size_t)my * mw, sy, (size_t)copy_h * mw);
        memcpy(muv_dst + (size_t)(my / 2u) * mw, suv, (size_t)(copy_h / 2u) * mw);
    } else {
        for (uint32_t y = 0; y < copy_h; y++)
            memcpy(my_dst + (size_t)(my + y) * mw + mx, sy + (size_t)y * sw, copy_w);
        for (uint32_t cy = 0; cy < copy_h / 2u; cy++)
            memcpy(muv_dst + (size_t)(my / 2u + cy) * mw + mx, suv + (size_t)cy * sw, copy_w);
    }
    if (half_mh >= 2u && half_mh + 2u <= mh) {
        memset(my_dst + (size_t)(half_mh - 1u) * mw, 96, mw);
        memset(my_dst + (size_t)half_mh * mw, 96, mw);
    }

    /* View/Snap canvas (320x368 cached RAM): Top = Lens 0 (y=2..181), Bottom = Lens 1 (y=186..365) */
    uint32_t half_vh = (vh / 2u) & ~1u;
    uint32_t dw = ((sw / 2u <= vw) ? (sw / 2u) : vw) & ~3u;
    uint32_t dh = ((sh / 2u <= half_vh) ? (sh / 2u) : half_vh) & ~1u;
    uint32_t vx = ((vw - dw) / 2u) & ~1u;
    uint32_t vy_pad = ((half_vh - dh) / 2u) & ~1u;
    uint32_t vy = (slot ? half_vh : 0u) + vy_pad;
    uint8_t *vy_dst = view_nv12;
    uint8_t *vuv_dst = view_nv12 + (size_t)vw * vh;
    for (uint32_t y = 0; y < dh; y++) {
        const uint8_t *srow = sy + (size_t)(y * 2u) * sw;
        uint8_t *drow = vy_dst + (size_t)(vy + y) * vw + vx;
        for (uint32_t x = 0; x < dw; x += 4u) {
            uint32_t w4 = (uint32_t)srow[x * 2u + 0u] |
                          ((uint32_t)srow[x * 2u + 2u] << 8) |
                          ((uint32_t)srow[x * 2u + 4u] << 16) |
                          ((uint32_t)srow[x * 2u + 6u] << 24);
            memcpy(drow + x, &w4, sizeof w4);
        }
    }
    for (uint32_t cy = 0; cy < dh / 2u; cy++) {
        const uint8_t *srow = suv + (size_t)(cy * 2u) * sw;
        uint8_t *drow = vuv_dst + (size_t)(vy / 2u + cy) * vw + vx;
        for (uint32_t cx = 0; cx < dw / 2u; cx++)
            memcpy(drow + cx * 2u, srow + cx * 4u, 2u);
    }
    if (half_vh >= 2u && half_vh + 2u <= vh) {
        memset(vy_dst + (size_t)(half_vh - 1u) * vw, 96, vw);
        memset(vy_dst + (size_t)half_vh * vw, 96, vw);
    }
}

/* Fast cached-RAM blit of 640x360 FrameSource NV12 frame into left (side=0) or right (side=1)
 * half of 1280x720 VBM main canvas and cached 640x360 view canvas (avoids slow byte-by-byte
 * uncached O_SYNC /dev/mem reads/writes on MIPS32). */
static void sbs_blit_half(const IMPFrameInfo *fr, int side, uint8_t *src_cached, size_t src_cap,
                          uint8_t *main_nv12, uint32_t mw, uint32_t mh,
                          uint8_t *view_nv12, uint32_t vw, uint32_t vh) {
    if (!fr || !fr->virAddr || !main_nv12 || !view_nv12 || fr->width < 64u || fr->height < 64u) return;
    const uint32_t sw = fr->width, sh = fr->height;
    const uint32_t aligned_sh = (sh + 15u) & ~15u;
    const size_t y_bytes = (size_t)sw * sh;
    const size_t uv_bytes = y_bytes / 2u;
    const size_t aligned_uv_off = (size_t)sw * aligned_sh;
    const size_t src_uv_off = ((size_t)fr->size >= aligned_uv_off + uv_bytes) ? aligned_uv_off : y_bytes;
    if ((size_t)fr->size < src_uv_off + uv_bytes) return;
    const uint8_t *raw = (const uint8_t *)(uintptr_t)fr->virAddr;

    const uint8_t *sy = raw;
    const uint8_t *suv = raw + src_uv_off;
    if (src_cached && y_bytes + uv_bytes <= src_cap) {
        /* Word-aligned bulk copy from uncached VBM/rmem into L1/L2 cached RAM */
        memcpy(src_cached, raw, y_bytes);
        memcpy(src_cached + y_bytes, raw + src_uv_off, uv_bytes);
        sy = src_cached;
        suv = src_cached + y_bytes;
    }

    /* Main canvas (1280x720 or 1920x1080 VBM): centered per half preserves 16:9 aspect */
    uint32_t half_mw = mw / 2u;
    uint32_t copy_w = (sw <= half_mw) ? sw : half_mw;
    uint32_t copy_h = (sh <= mh) ? sh : mh;
    copy_w &= ~1u;
    copy_h &= ~1u;
    uint32_t half_pad = ((half_mw - copy_w) / 2u) & ~1u;
    uint32_t mx = (side ? half_mw : 0u) + half_pad;
    uint32_t my = ((mh - copy_h) / 2u) & ~1u;
    uint8_t *my_dst = main_nv12;
    uint8_t *muv_dst = main_nv12 + (size_t)mw * mh;
    for (uint32_t y = 0; y < copy_h; y++)
        memcpy(my_dst + (size_t)(my + y) * mw + mx, sy + (size_t)y * sw, copy_w);
    for (uint32_t cy = 0; cy < copy_h / 2u; cy++)
        memcpy(muv_dst + (size_t)(my / 2u + cy) * mw + mx, suv + (size_t)cy * sw, copy_w);

    /* View/Snap canvas (640x368 cached RAM): alignment-safe 2x2 downsample in L1/L2 RAM */
    uint32_t half_vw = vw / 2u;
    uint32_t dw = (sw / 2u <= half_vw) ? (sw / 2u) : half_vw;
    uint32_t dh = (sh / 2u <= vh) ? (sh / 2u) : vh;
    dw &= ~3u;
    dh &= ~1u;
    uint32_t vpad = ((half_vw - dw) / 2u) & ~1u;
    uint32_t vx = (side ? half_vw : 0u) + vpad;
    uint32_t vy = ((vh - dh) / 2u) & ~1u;
    uint8_t *vy_dst = view_nv12;
    uint8_t *vuv_dst = view_nv12 + (size_t)vw * vh;
    for (uint32_t y = 0; y < dh; y++) {
        const uint8_t *srow = sy + (size_t)(y * 2u) * sw;
        uint8_t *drow = vy_dst + (size_t)(vy + y) * vw + vx;
        for (uint32_t x = 0; x < dw; x += 4u) {
            uint32_t w4 = (uint32_t)srow[x * 2u + 0u] |
                          ((uint32_t)srow[x * 2u + 2u] << 8) |
                          ((uint32_t)srow[x * 2u + 4u] << 16) |
                          ((uint32_t)srow[x * 2u + 6u] << 24);
            memcpy(drow + x, &w4, sizeof w4);
        }
    }
    for (uint32_t cy = 0; cy < dh / 2u; cy++) {
        const uint8_t *srow = suv + (size_t)(cy * 2u) * sw;
        uint8_t *drow = vuv_dst + (size_t)(vy / 2u + cy) * vw + vx;
        for (uint32_t cx = 0; cx < dw / 2u; cx++)
            memcpy(drow + cx * 2u, srow + cx * 4u, 2u);
    }
}

static int run_single_lens_pipeline(const struct sensor_pair *sp, struct cap_rings *cr,
                                    struct live_counters *cnt, const char *status_out,
                                    const char *lens_param, const char *openimp_ver,
                                    const char *cpu_info, int force_single) {
    int rc_imp = 0;
    int fs0_ok = 0, fs1_ok = 0, fs0_en = 0, fs1_en = 0;
    int osd0_ok = 0, osd1_ok = 0, osd0_st = 0, osd1_st = 0;
    T23OsdRgnHandle rgn0 = -1, rgn1 = -1;
    int rgn0_reg = 0, rgn1_reg = 0;
    uint32_t *osd_bgra0 = NULL, *osd_bgra1 = NULL;
    const uint32_t osd0_w = 768u, osd0_h = 28u;
    const uint32_t osd1_w = 416u, osd1_h = 16u;
    struct t23_osd_state osd_cfg;
    memset(&osd_cfg, 0, sizeof osd_cfg);
    int grp0_ok = 0, grp1_ok = 0;
    int enc0_cr = 0, enc0_reg = 0, enc0_recv = 0;
    int enc1_cr = 0, enc1_reg = 0, enc1_recv = 0;
    int enc2_cr = 0, enc2_reg = 0, enc2_recv = 0;
    int bind0_ok = 0, bind1_ok = 0;
    int bind_fs0_osd0 = 0, bind_osd0_enc0 = 0;
    int bind_fs1_osd1 = 0, bind_osd1_enc1 = 0;
    int ret = 0;

    int init_lens = read_lens_mode(lens_param);
    if (init_lens != 0 && init_lens != 1) init_lens = 0;
    (void)write_mipi_lens(lens_param, init_lens);

    (void)t23_osd_refresh(&osd_cfg, vf_mono_ms());

    IMPFSChnAttr fs0, fs1;
    memset(&fs0, 0, sizeof fs0);
    fs0.picWidth = (int)sp->main_w;
    fs0.picHeight = (int)sp->main_h;
    fs0.pixFmt = PIX_FMT_NV12;
    fs0.outFrmRateNum = (int)sp->fps;
    fs0.outFrmRateDen = 1;
    fs0.nrVBs = 2;
    fs0.type = FS_PHY_CHANNEL;

    memset(&fs1, 0, sizeof fs1);
    fs1.picWidth = (int)sp->view_w;
    fs1.picHeight = (int)sp->view_h;
    fs1.pixFmt = PIX_FMT_NV12;
    fs1.scaler.enable = 1;
    fs1.scaler.outwidth = (int)sp->view_w;
    fs1.scaler.outheight = (int)sp->view_h;
    fs1.outFrmRateNum = (int)sp->fps;
    fs1.outFrmRateDen = 1;
    fs1.nrVBs = 2;
    fs1.type = FS_PHY_CHANNEL;

    if ((rc_imp = IMP_FrameSource_CreateChn(0, &fs0)) != 0) {
        fprintf(stderr, "t23-capture: IMP_FrameSource_CreateChn(0) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    fs0_ok = 1;
    if ((rc_imp = IMP_FrameSource_CreateChn(1, &fs1)) != 0) {
        fprintf(stderr, "t23-capture: IMP_FrameSource_CreateChn(1) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    fs1_ok = 1;

    /* Hardware IPU OSD groups (0 = Main HD 1280x720, 1 = View SD 640x368 + JPEG Snapshot) */
    osd_bgra0 = (uint32_t *)calloc((size_t)osd0_w * osd0_h, sizeof(uint32_t));
    osd_bgra1 = (uint32_t *)calloc((size_t)osd1_w * osd1_h, sizeof(uint32_t));
    if (osd_bgra0 && IMP_OSD_CreateGroup(0) == 0) {
        osd0_ok = 1;
        t23_osd_render_bgra(osd_bgra0, osd0_w, osd0_h, osd_cfg.text, 2u);
        T23OsdRgnAttr ra;
        memset(&ra, 0, sizeof ra);
        ra.type = T23_OSD_REG_PIC;
        ra.fmt = T23_OSD_FMT_BGRA;
        ra.rect.p0.x = 16;
        ra.rect.p0.y = (sp->main_h > osd0_h + 16u) ? (int)(sp->main_h - osd0_h - 16u) : 8;
        ra.rect.p1.x = ra.rect.p0.x + (int)osd0_w - 1;
        ra.rect.p1.y = ra.rect.p0.y + (int)osd0_h - 1;
        ra.data.picData.pData = osd_bgra0;
        rgn0 = IMP_OSD_CreateRgn(&ra);
        if (rgn0 >= 0) {
            T23OsdGrpRgnAttr ga;
            memset(&ga, 0, sizeof ga);
            ga.show = osd_cfg.enabled ? 1 : 0;
            ga.scalex = 1.0f; ga.scaley = 1.0f;
            ga.gAlphaEn = 0; ga.fgAlhpa = 0xff; ga.bgAlhpa = 0x00; ga.layer = 0;
            if (IMP_OSD_RegisterRgn(rgn0, 0, &ga) == 0) {
                rgn0_reg = 1;
                if (IMP_OSD_Start(0) == 0) osd0_st = 1;
            }
        }
    }
    if (osd_bgra1 && IMP_OSD_CreateGroup(1) == 0) {
        osd1_ok = 1;
        t23_osd_render_bgra(osd_bgra1, osd1_w, osd1_h, osd_cfg.text, 1u);
        T23OsdRgnAttr ra;
        memset(&ra, 0, sizeof ra);
        ra.type = T23_OSD_REG_PIC;
        ra.fmt = T23_OSD_FMT_BGRA;
        ra.rect.p0.x = 8;
        ra.rect.p0.y = (sp->view_h > osd1_h + 8u) ? (int)(sp->view_h - osd1_h - 8u) : 4;
        ra.rect.p1.x = ra.rect.p0.x + (int)osd1_w - 1;
        ra.rect.p1.y = ra.rect.p0.y + (int)osd1_h - 1;
        ra.data.picData.pData = osd_bgra1;
        rgn1 = IMP_OSD_CreateRgn(&ra);
        if (rgn1 >= 0) {
            T23OsdGrpRgnAttr ga;
            memset(&ga, 0, sizeof ga);
            ga.show = osd_cfg.enabled ? 1 : 0;
            ga.scalex = 1.0f; ga.scaley = 1.0f;
            ga.gAlphaEn = 0; ga.fgAlhpa = 0xff; ga.bgAlhpa = 0x00; ga.layer = 0;
            if (IMP_OSD_RegisterRgn(rgn1, 1, &ga) == 0) {
                rgn1_reg = 1;
                if (IMP_OSD_Start(1) == 0) osd1_st = 1;
            }
        }
    }

    if ((rc_imp = IMP_Encoder_CreateGroup(0)) != 0) { ret = -1; goto cleanup; }
    grp0_ok = 1;
    if ((rc_imp = IMP_Encoder_CreateGroup(1)) != 0) { ret = -1; goto cleanup; }
    grp1_ok = 1;

    IMPEncoderCHNAttr enc0, enc1, enc2;
    init_h264_chn_attr(&enc0, sp->main_w, sp->main_h, sp->fps, sp->main_kbps);
    init_h264_chn_attr(&enc1, sp->view_w, sp->view_h, sp->fps, sp->view_kbps);
    init_jpeg_chn_attr(&enc2, sp->view_w, sp->view_h);

    if ((rc_imp = IMP_Encoder_CreateChn(0, &enc0)) != 0) {
        fprintf(stderr, "t23-capture: Encoder CreateChn(0) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    enc0_cr = 1;
    if ((rc_imp = IMP_Encoder_RegisterChn(0, 0)) != 0) {
        fprintf(stderr, "t23-capture: Encoder RegisterChn(0) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    enc0_reg = 1;
    if ((rc_imp = IMP_Encoder_CreateChn(1, &enc1)) != 0) {
        fprintf(stderr, "t23-capture: Encoder CreateChn(1) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    enc1_cr = 1;
    if ((rc_imp = IMP_Encoder_RegisterChn(1, 1)) != 0) {
        fprintf(stderr, "t23-capture: Encoder RegisterChn(1) failed (rc=%d)\n", rc_imp);
        ret = -1; goto cleanup;
    }
    enc1_reg = 1;
    if (IMP_Encoder_CreateChn(2, &enc2) == 0) {
        enc2_cr = 1;
        if (IMP_Encoder_RegisterChn(1, 2) == 0) {
            enc2_reg = 1;
        } else {
            (void)IMP_Encoder_DestroyChn(2);
            enc2_cr = 0;
        }
    }

    IMPCell fs0_cell = { DEV_ID_FS, 0, 0 };
    IMPCell osd0_cell = { DEV_ID_OSD, 0, 0 };
    IMPCell enc0_cell = { DEV_ID_ENC, 0, 0 };
    IMPCell fs1_cell = { DEV_ID_FS, 1, 0 };
    IMPCell osd1_cell = { DEV_ID_OSD, 1, 0 };
    IMPCell enc1_cell = { DEV_ID_ENC, 1, 0 };

    if (osd0_st && IMP_System_Bind(&fs0_cell, &osd0_cell) == 0) {
        bind_fs0_osd0 = 1;
        if (IMP_System_Bind(&osd0_cell, &enc0_cell) == 0) {
            bind_osd0_enc0 = 1;
        } else {
            (void)IMP_System_UnBind(&fs0_cell, &osd0_cell);
            bind_fs0_osd0 = 0;
        }
    }
    if (!bind_osd0_enc0) {
        if ((rc_imp = IMP_System_Bind(&fs0_cell, &enc0_cell)) != 0) { ret = -1; goto cleanup; }
        bind0_ok = 1;
    }
    if (osd1_st && IMP_System_Bind(&fs1_cell, &osd1_cell) == 0) {
        bind_fs1_osd1 = 1;
        if (IMP_System_Bind(&osd1_cell, &enc1_cell) == 0) {
            bind_osd1_enc1 = 1;
        } else {
            (void)IMP_System_UnBind(&fs1_cell, &osd1_cell);
            bind_fs1_osd1 = 0;
        }
    }
    if (!bind_osd1_enc1) {
        if ((rc_imp = IMP_System_Bind(&fs1_cell, &enc1_cell)) != 0) { ret = -1; goto cleanup; }
        bind1_ok = 1;
    }

    if ((rc_imp = IMP_FrameSource_EnableChn(0)) != 0) { ret = -1; goto cleanup; }
    fs0_en = 1;
    if ((rc_imp = IMP_FrameSource_EnableChn(1)) != 0) { ret = -1; goto cleanup; }
    fs1_en = 1;
    if ((rc_imp = IMP_Encoder_StartRecvPic(0)) != 0) { ret = -1; goto cleanup; }
    enc0_recv = 1;
    if ((rc_imp = IMP_Encoder_StartRecvPic(1)) != 0) { ret = -1; goto cleanup; }
    enc1_recv = 1;
    if (enc2_reg && IMP_Encoder_StartRecvPic(2) == 0) enc2_recv = 1;

    fprintf(stderr, "t23-capture: live OpenIMP pipeline active (lens=%d main=%ux%u view=%ux%u jpeg=%d osd=%d/%d)\n",
            init_lens, sp->main_w, sp->main_h, sp->view_w, sp->view_h, enc2_recv, bind_osd0_enc0, bind_osd1_enc1);
    fflush(stderr);

    int active_lens = init_lens;
    uint32_t main_first_flags = VF_FF_CONFIG | VF_FF_DISCONT;
    uint32_t view_first_flags = VF_FF_CONFIG | VF_FF_DISCONT;
    struct snap_ctx sctx = { .cr = cr, .cnt = cnt, .running = 1 };
    pthread_t snap_tid;
    int snap_tid_ok = 0;
    if (enc2_recv && pthread_create(&snap_tid, NULL, snap_thread_fn, &sctx) == 0)
        snap_tid_ok = 1;

    int block_sbs = force_single;
    while (!g_stop) {
        int synced = g_lens_sync;
        g_lens_sync = 0;
        int want = read_lens_mode(lens_param);
        if (want != 2 && want != 3) block_sbs = 0;
        if ((want == 2 || want == 3) && (!block_sbs || synced)) {
            fprintf(stderr, "t23-capture: switching to %s Dual-Lens mode\n",
                    want == 3 ? "Top/Bottom" : "Side-by-Side");
            fflush(stderr);
            break;
        }
        if (want == 2 || want == 3) want = active_lens;
        if (synced || want != active_lens) {
            int hw_cur = read_mipi_lens_hw(lens_param);
            if (hw_cur != want) (void)write_mipi_lens(lens_param, want);
            active_lens = want;
            (void)IMP_Encoder_RequestIDR(0);
            (void)IMP_Encoder_RequestIDR(1);
        }

        if (IMP_Encoder_PollingStream(0, 40u) == 0) {
            IMPEncoderStream st;
            if (IMP_Encoder_GetStream(0, &st, 0) == 0) {
                if (publish_imp_stream(&cr->main_r, &cr->main_desc, &st, 0, main_first_flags) > 0) {
                    main_first_flags = 0u;
                    cnt->frames_main++;
                    cnt->last_frame_ms = vf_mono_ms();
                }
                (void)IMP_Encoder_ReleaseStream(0, &st);
            }
        }
        if (IMP_Encoder_PollingStream(1, 10u) == 0) {
            IMPEncoderStream st;
            if (IMP_Encoder_GetStream(1, &st, 0) == 0) {
                if (publish_imp_stream(&cr->view_r, &cr->view_desc, &st, 0, view_first_flags) > 0)
                    view_first_flags = 0u;
                (void)IMP_Encoder_ReleaseStream(1, &st);
            }
        }

        uint64_t now_ms = vf_mono_ms();
        if (t23_osd_refresh(&osd_cfg, now_ms)) {
            if (bind_osd0_enc0 && rgn0 >= 0 && osd_bgra0) {
                if (osd_cfg.enabled) {
                    t23_osd_render_bgra(osd_bgra0, osd0_w, osd0_h, osd_cfg.text, 2u);
                    T23OsdRgnAttrData d0;
                    memset(&d0, 0, sizeof d0);
                    d0.picData.pData = osd_bgra0;
                    (void)IMP_OSD_UpdateRgnAttrData(rgn0, &d0);
                }
                (void)IMP_OSD_ShowRgn(rgn0, 0, osd_cfg.enabled ? 1 : 0);
            }
            if (bind_osd1_enc1 && rgn1 >= 0 && osd_bgra1) {
                if (osd_cfg.enabled) {
                    t23_osd_render_bgra(osd_bgra1, osd1_w, osd1_h, osd_cfg.text, 1u);
                    T23OsdRgnAttrData d1;
                    memset(&d1, 0, sizeof d1);
                    d1.picData.pData = osd_bgra1;
                    (void)IMP_OSD_UpdateRgnAttrData(rgn1, &d1);
                }
                (void)IMP_OSD_ShowRgn(rgn1, 1, osd_cfg.enabled ? 1 : 0);
            }
        }
        vf_ring_heartbeat(&cr->main_r);
        vf_ring_heartbeat(&cr->view_r);
        vf_ring_heartbeat(&cr->snap_r);

        if ((now_ms - cnt->last_status_ms) >= 2000u) {
            uint32_t snaps = __atomic_load_n(&cnt->frames_snap, __ATOMIC_RELAXED);
            emit_status(status_out, sp, 1, active_lens, "openimp-live",
                        openimp_ver, cpu_info, cnt->frames_main, snaps, 1, cnt->last_frame_ms, 0);
            cnt->last_status_ms = now_ms;
        }
    }

    if (snap_tid_ok) {
        __atomic_store_n(&sctx.running, 0, __ATOMIC_RELEASE);
        (void)pthread_join(snap_tid, NULL);
    }

cleanup:
    /* Strict reverse bring-up order: stop receivers & FrameSource BEFORE unbinding/destroying OSD/Encoder */
    if (enc2_recv) (void)IMP_Encoder_StopRecvPic(2);
    if (enc1_recv) (void)IMP_Encoder_StopRecvPic(1);
    if (enc0_recv) (void)IMP_Encoder_StopRecvPic(0);
    if (fs1_en) (void)IMP_FrameSource_DisableChn(1);
    if (fs0_en) (void)IMP_FrameSource_DisableChn(0);
    if (bind_osd1_enc1) {
        IMPCell o = { DEV_ID_OSD, 1, 0 }, b = { DEV_ID_ENC, 1, 0 };
        (void)IMP_System_UnBind(&o, &b);
    }
    if (bind_fs1_osd1) {
        IMPCell a = { DEV_ID_FS, 1, 0 }, o = { DEV_ID_OSD, 1, 0 };
        (void)IMP_System_UnBind(&a, &o);
    }
    if (bind_osd0_enc0) {
        IMPCell o = { DEV_ID_OSD, 0, 0 }, b = { DEV_ID_ENC, 0, 0 };
        (void)IMP_System_UnBind(&o, &b);
    }
    if (bind_fs0_osd0) {
        IMPCell a = { DEV_ID_FS, 0, 0 }, o = { DEV_ID_OSD, 0, 0 };
        (void)IMP_System_UnBind(&a, &o);
    }
    if (bind1_ok) {
        IMPCell a = { DEV_ID_FS, 1, 0 }, b = { DEV_ID_ENC, 1, 0 };
        (void)IMP_System_UnBind(&a, &b);
    }
    if (bind0_ok) {
        IMPCell a = { DEV_ID_FS, 0, 0 }, b = { DEV_ID_ENC, 0, 0 };
        (void)IMP_System_UnBind(&a, &b);
    }
    if (osd1_st) (void)IMP_OSD_Stop(1);
    if (rgn1_reg) (void)IMP_OSD_UnRegisterRgn(rgn1, 1);
    if (rgn1 >= 0) IMP_OSD_DestroyRgn(rgn1);
    if (osd1_ok) (void)IMP_OSD_DestroyGroup(1);
    if (osd0_st) (void)IMP_OSD_Stop(0);
    if (rgn0_reg) (void)IMP_OSD_UnRegisterRgn(rgn0, 0);
    if (rgn0 >= 0) IMP_OSD_DestroyRgn(rgn0);
    if (osd0_ok) (void)IMP_OSD_DestroyGroup(0);
    free(osd_bgra1);
    free(osd_bgra0);
    if (enc2_reg) (void)IMP_Encoder_UnRegisterChn(2);
    if (enc2_cr)  (void)IMP_Encoder_DestroyChn(2);
    if (enc1_reg) (void)IMP_Encoder_UnRegisterChn(1);
    if (enc1_cr)  (void)IMP_Encoder_DestroyChn(1);
    if (enc0_reg) (void)IMP_Encoder_UnRegisterChn(0);
    if (enc0_cr)  (void)IMP_Encoder_DestroyChn(0);
    if (grp1_ok)  (void)IMP_Encoder_DestroyGroup(1);
    if (grp0_ok)  (void)IMP_Encoder_DestroyGroup(0);
    if (fs1_ok)   (void)IMP_FrameSource_DestroyChn(1);
    if (fs0_ok)   (void)IMP_FrameSource_DestroyChn(0);
    return ret;
}

static int run_dual_sbs_pipeline(const struct sensor_pair *sp, struct cap_rings *cr,
                                 struct live_counters *cnt, const char *status_out,
                                 const char *lens_param, const char *openimp_ver,
                                 const char *cpu_info, int dual_mode) {
    int rc = 0, fs1_ok = 0, fs1_en = 0;
    const int is_tb = (dual_mode == 3);
    void *yuv_main = NULL, *yuv_view = NULL;
    uint8_t *sbs_main = NULL, *sbs_view = NULL, *src_cached = NULL;
    uint8_t *sbs_osd_main = NULL, *sbs_osd_view = NULL;
    uint8_t *au_buf = NULL, *jpg_buf = NULL;
    const uint32_t osd_mw = is_tb ? 608u : 768u, osd_mh = 28u;
    const uint32_t osd_vw = is_tb ? 304u : 416u, osd_vh = 16u;
    struct t23_osd_state sbs_osd;
    memset(&sbs_osd, 0, sizeof sbs_osd);
    const uint32_t mw = is_tb ? 640u : sp->main_w, mh = is_tb ? 720u : sp->main_h;
    const uint32_t vw = is_tb ? 320u : sp->view_w, vh = is_tb ? 368u : sp->view_h; /* MOD-16: zero SPS crop */
    const uint32_t fs_w = 640u, fs_h = 360u;         /* exact 16:9 sensor half-scale */
    const uint32_t main_sz = mw * mh * 3u / 2u;
    const uint32_t view_sz = vw * vh * 3u / 2u;
    const uint32_t src_cap = fs_w * ((fs_h + 15u) & ~15u) * 3u / 2u;

    IMPFSChnAttr fs1;
    memset(&fs1, 0, sizeof fs1);
    fs1.picWidth = (int)fs_w;
    fs1.picHeight = (int)fs_h;
    fs1.pixFmt = PIX_FMT_NV12;
    fs1.scaler.enable = 1;
    fs1.scaler.outwidth = (int)fs_w;
    fs1.scaler.outheight = (int)fs_h;
    fs1.outFrmRateNum = (int)sp->fps;
    fs1.outFrmRateDen = 1;
    fs1.nrVBs = 2;
    fs1.type = FS_PHY_CHANNEL;

    if (IMP_FrameSource_CreateChn(1, &fs1) != 0) {
        fprintf(stderr, "t23-capture: SBS CreateChn(1) failed\n");
        rc = -1; goto cleanup;
    }
    fs1_ok = 1;
    if (IMP_FrameSource_SetFrameDepth(1, 1) != 0) {
        fprintf(stderr, "t23-capture: SBS SetFrameDepth(1) failed\n");
        rc = -1; goto cleanup;
    }
    if (IMP_FrameSource_EnableChn(1) != 0) {
        fprintf(stderr, "t23-capture: SBS EnableChn(1) failed\n");
        rc = -1; goto cleanup;
    }
    fs1_en = 1;

    /* Main canvas in VBM (zero-copy 1280x720 Helix encode); View & src scratch in cached heap RAM.
     * Allocate jpg_buf to full worst-case NV12 size + 8 KiB because OpenIMP IMP_Encoder_InputJpege()
     * does not accept a destination capacity parameter. */
    size_t jpg_cap = (size_t)view_sz + 8192u;
    if (jpg_cap < T23_RING_SNAP_MAXF) jpg_cap = T23_RING_SNAP_MAXF;
    const uint32_t osd_my = (mh > osd_mh + 16u) ? (mh - osd_mh - 16u) : 0u;
    const uint32_t osd_vy = (vh > osd_vh + 8u) ? (vh - osd_vh - 8u) : 0u;
    sbs_main = (uint8_t *)IMP_Encoder_VbmAlloc(main_sz, 4096u);
    sbs_view = (uint8_t *)malloc(view_sz);
    src_cached = (uint8_t *)malloc(src_cap);
    sbs_osd_main = (uint8_t *)malloc((size_t)osd_mw * osd_mh);
    sbs_osd_view = (uint8_t *)malloc((size_t)osd_vw * osd_vh);
    au_buf = (uint8_t *)malloc(T23_RING_MAIN_MAXF);
    jpg_buf = (uint8_t *)malloc(jpg_cap);
    if (!sbs_main || !sbs_view || !src_cached || !sbs_osd_main || !sbs_osd_view || !au_buf || !jpg_buf) {
        fprintf(stderr, "t23-capture: SBS buffer allocation failed\n");
        rc = -1; goto cleanup;
    }
    nv12_clear_canvas(sbs_main, mw, mh, is_tb);
    nv12_clear_canvas(sbs_view, vw, vh, is_tb);
    if (t23_osd_refresh(&sbs_osd, vf_mono_ms())) {
        t23_osd_render_y_strip(sbs_osd_main, osd_mw, osd_mh, sbs_osd.text, 2u, sbs_osd.enabled);
        t23_osd_render_y_strip(sbs_osd_view, osd_vw, osd_vh, sbs_osd.text, 1u, sbs_osd.enabled);
        t23_osd_blit_y_strip(sbs_main, mw, mh, 16u, osd_my, sbs_osd_main, osd_mw, osd_mh);
        t23_osd_blit_y_strip(sbs_view, vw, vh, 8u, osd_vy, sbs_osd_view, osd_vw, osd_vh);
    }

    /* Pipelined ping-pong output at 25fps dual-sensor clock: maxGop=10 keeps IDR wait <= ~0.85s */
    IMPEncoderYuvIn ym_in, yv_in;
    init_yuv_h264_in(&ym_in, 12u, sp->main_kbps);
    init_yuv_h264_in(&yv_in, 12u, sp->view_kbps);
    ym_in.maxGop = 10u;
    yv_in.maxGop = 10u;
    if (IMP_Encoder_YuvInit(&yuv_main, (int)mw, (int)mh, &ym_in) != 0 ||
        IMP_Encoder_YuvInit(&yuv_view, (int)vw, (int)vh, &yv_in) != 0) {
        fprintf(stderr, "t23-capture: %s IMP_Encoder_YuvInit failed\n", is_tb ? "Top/Bottom" : "SBS");
        rc = -1; goto cleanup;
    }

    fprintf(stderr, "t23-capture: live %s pipelined ping-pong active (%ux%u + %ux%u, gop=10)\n",
            is_tb ? "Top/Bottom" : "Side-by-Side", mw, mh, vw, vh);
    fflush(stderr);

    uint64_t last_snap_ms = 0;
    uint32_t main_phys = (uint32_t)IMP_Encoder_VbmV2P((intptr_t)sbs_main);

    /* Update ring descriptors to match dual-lens resolution & cadence so MSE/RTSP players sync cleanly */
    cr->main_desc.width = mw;
    cr->main_desc.height = mh;
    cr->main_desc.fps_num = 12u;
    cr->main_desc.gop = 10u;
    vf_ring_set_desc(&cr->main_r, &cr->main_desc);
    cr->view_desc.width = vw;
    cr->view_desc.height = vh;
    cr->view_desc.fps_num = 12u;
    cr->view_desc.gop = 10u;
    vf_ring_set_desc(&cr->view_r, &cr->view_desc);
    cr->snap_desc.width = vw;
    cr->snap_desc.height = vh;
    vf_ring_set_desc(&cr->snap_r, &cr->snap_desc);

    /* Prime both halves once on entry so frame #1 already shows both lenses cleanly */
    for (int lens = 0; lens < 2 && !g_stop && read_lens_mode(lens_param) == dual_mode; lens++) {
        (void)write_mipi_lens(lens_param, lens);
        for (int f = 0; f < 2 && !g_stop; f++) {
            void *vfr = NULL;
            if (IMP_FrameSource_GetFrame(1, &vfr) != 0 || !vfr) continue;
            if (f == 1) {
                if (is_tb)
                    tb_blit_half((const IMPFrameInfo *)vfr, lens, src_cached, src_cap,
                                 sbs_main, mw, mh, sbs_view, vw, vh);
                else
                    sbs_blit_half((const IMPFrameInfo *)vfr, lens, src_cached, src_cap,
                                  sbs_main, mw, mh, sbs_view, vw, vh);
            }
            (void)IMP_FrameSource_ReleaseFrame(1, vfr);
        }
    }

    /* Always-pipelined dual-lens ping-pong: flips PA07 + CSI-2 RESETN BEFORE VPU encoding
     * so next-lens MIPI/ISP capture always overlaps with H.264/JPEG encoding on both lenses. */
    int cur_lens = 0;
    uint64_t prev_blit_ms = vf_mono_ms();
    (void)write_mipi_lens(lens_param, cur_lens);
    uint64_t flip_done_ms = vf_mono_ms();
    uint32_t prof_n = 0;
    uint32_t main_first_flags = VF_FF_CONFIG | VF_FF_DISCONT;
    uint32_t view_first_flags = VF_FF_CONFIG | VF_FF_DISCONT;

    while (!g_stop && read_lens_mode(lens_param) == dual_mode) {
        g_lens_sync = 0;
        uint64_t t0 = vf_mono_ms();

        /* Smart post-flip capture: VIC was paused + CSI-2 reset before PA07 flipped, and GC1084 active
         * 720-line readout takes ~24ms (FS->FE). Discard any pre-flip queued frame (wait_ms < 10ms or
         * since_flip < 28ms), then immediately accept the first clean post-flip frame! */
        void *got = NULL;
        int got_att = 0;
        uint64_t got_sf = 0, got_wm = 0;
        for (int attempt = 0; attempt < 3 && !g_stop; attempt++) {
            uint64_t tc = vf_mono_ms();
            void *vfr = NULL;
            if (IMP_FrameSource_GetFrame(1, &vfr) != 0 || !vfr) {
                sleep_ms(5u);
                continue;
            }
            uint64_t ta = vf_mono_ms();
            uint64_t since_flip = (ta >= flip_done_ms) ? (ta - flip_done_ms) : 0u;
            uint64_t wait_ms = (ta >= tc) ? (ta - tc) : 0u;
            if (attempt == 2 || (since_flip >= 28u && wait_ms >= 10u)) {
                got = vfr;
                got_att = attempt;
                got_sf = since_flip;
                got_wm = wait_ms;
                break;
            }
            (void)IMP_FrameSource_ReleaseFrame(1, vfr);
        }
        if (g_stop || read_lens_mode(lens_param) != dual_mode) {
            if (got) (void)IMP_FrameSource_ReleaseFrame(1, got);
            break;
        }
        uint64_t t1 = vf_mono_ms();
        uint64_t cycle_ms = (t1 >= prev_blit_ms) ? (t1 - prev_blit_ms) : got_sf;

        if (got) {
            if (is_tb)
                tb_blit_half((const IMPFrameInfo *)got, cur_lens, src_cached, src_cap,
                             sbs_main, mw, mh, sbs_view, vw, vh);
            else
                sbs_blit_half((const IMPFrameInfo *)got, cur_lens, src_cached, src_cap,
                              sbs_main, mw, mh, sbs_view, vw, vh);
            (void)IMP_FrameSource_ReleaseFrame(1, got);
        }
        uint64_t t2 = vf_mono_ms();
        prev_blit_ms = t2;

        int done_lens = cur_lens;
        cur_lens ^= 1;

        /* Pipeline mux flip ahead of encoding so MIPI/ISP captures next lens in parallel with VPU */
        uint64_t t_flip0 = vf_mono_ms();
        (void)write_mipi_lens(lens_param, cur_lens);
        uint64_t t_flip1 = vf_mono_ms();
        flip_done_ms = t_flip1;

        uint64_t t_enc0 = vf_mono_ms();
        /* Live watermark update at 1 Hz (or immediately on Settings change).
         * In Top/Bottom mode Lens 1 occupies the bottom half, so re-blit cached OSD strip when enabled. */
        int osd_dirty = t23_osd_refresh(&sbs_osd, t_enc0);
        if (osd_dirty) {
            t23_osd_render_y_strip(sbs_osd_main, osd_mw, osd_mh, sbs_osd.text, 2u, sbs_osd.enabled);
            t23_osd_render_y_strip(sbs_osd_view, osd_vw, osd_vh, sbs_osd.text, 1u, sbs_osd.enabled);
        }
        if (osd_dirty || (is_tb && sbs_osd.enabled)) {
            t23_osd_blit_y_strip(sbs_main, mw, mh, 16u, osd_my, sbs_osd_main, osd_mw, osd_mh);
            t23_osd_blit_y_strip(sbs_view, vw, vh, 8u, osd_vy, sbs_osd_view, osd_vw, osd_vh);
        }
        cnt->sbs_seq++;
        uint64_t now_us = vf_mono_us();

        IMPFrameInfo fm;
        memset(&fm, 0, sizeof fm);
        fm.width = mw;
        fm.height = mh;
        fm.size = main_sz;
        fm.phyAddr = main_phys;
        fm.virAddr = (uint32_t)(uintptr_t)sbs_main;
        fm.timeStamp = (int64_t)now_us;
        IMPEncoderYuvOut om = { .outAddr = au_buf, .outLen = T23_RING_MAIN_MAXF };
        if (IMP_Encoder_YuvEncode(yuv_main, fm, &om) == 0 && om.outLen > 0) {
            if (publish_annexb_au(&cr->main_r, &cr->main_desc, au_buf, om.outLen, cnt->sbs_seq, main_first_flags) > 0) {
                main_first_flags = 0u;
                cnt->frames_main++;
                cnt->last_frame_ms = vf_mono_ms();
            }
        }

        IMPFrameInfo fv;
        memset(&fv, 0, sizeof fv);
        fv.width = vw;
        fv.height = vh;
        fv.size = view_sz;
        fv.phyAddr = 0u;
        fv.virAddr = (uint32_t)(uintptr_t)sbs_view;
        fv.timeStamp = (int64_t)now_us;
        IMPEncoderYuvOut ov = { .outAddr = au_buf, .outLen = T23_RING_VIEW_MAXF };
        if (IMP_Encoder_YuvEncode(yuv_view, fv, &ov) == 0 && ov.outLen > 0) {
            if (publish_annexb_au(&cr->view_r, &cr->view_desc, au_buf, ov.outLen, cnt->sbs_seq, view_first_flags) > 0)
                view_first_flags = 0u;
        }

        uint64_t now_ms = vf_mono_ms();
        uint64_t sbs_snap_ms = (access("/run/t23/qr_scan.req", F_OK) == 0) ? 250u : 1500u;
        if ((now_ms - last_snap_ms) >= sbs_snap_ms) {
            int jlen = 0;
            if (IMP_Encoder_InputJpege(sbs_view, jpg_buf, (int)vw, (int)vh, 75, &jlen) == 0 &&
                jlen > 0 && (uint32_t)jlen <= T23_RING_SNAP_MAXF) {
                int64_t j_imp_us = IMP_System_GetTimeStamp();
                struct vf_frame fj;
                memset(&fj, 0, sizeof fj);
                fj.flags = VF_FF_KEY;
                fj.src_seq = cnt->sbs_seq;
                fj.pts = us_to_pts90k((j_imp_us > 0) ? (uint64_t)j_imp_us : now_us);
                fj.mono_us = now_us;
                if (vf_ring_put(&cr->snap_r, jpg_buf, (uint32_t)jlen, &fj) >= 0) {
                    __atomic_fetch_add(&cnt->frames_snap, 1u, __ATOMIC_RELAXED);
                    last_snap_ms = now_ms;
                }
            }
        }
        uint64_t t_enc1 = vf_mono_ms();

        if (prof_n < 12u) {
            prof_n++;
            fprintf(stderr, "t23-capture: SBS #%u (lens=%d cyc=%llums att=%d sf=%llums wm=%llums): get=%llums blit=%llums flip=%llums enc=%llums\n",
                    prof_n, done_lens, (unsigned long long)cycle_ms,
                    got_att, (unsigned long long)got_sf, (unsigned long long)got_wm,
                    (unsigned long long)(t1 - t0), (unsigned long long)(t2 - t1),
                    (unsigned long long)(t_flip1 - t_flip0), (unsigned long long)(t_enc1 - t_enc0));
            fflush(stderr);
        }

        vf_ring_heartbeat(&cr->main_r);
        vf_ring_heartbeat(&cr->view_r);
        vf_ring_heartbeat(&cr->snap_r);

        if ((now_ms - cnt->last_status_ms) >= 2000u) {
            uint32_t snaps = __atomic_load_n(&cnt->frames_snap, __ATOMIC_RELAXED);
            emit_status(status_out, sp, 1, dual_mode, is_tb ? "openimp-dual-top-bottom" : "openimp-dual-sbs",
                        openimp_ver, cpu_info, cnt->frames_main, snaps, 1, cnt->last_frame_ms, 0);
            cnt->last_status_ms = now_ms;
        }
    }

cleanup:
    cr->main_desc.width = sp->main_w;
    cr->main_desc.height = sp->main_h;
    cr->main_desc.fps_num = sp->fps;
    cr->main_desc.gop = sp->fps * 2u;
    vf_ring_set_desc(&cr->main_r, &cr->main_desc);
    cr->view_desc.width = sp->view_w;
    cr->view_desc.height = sp->view_h;
    cr->view_desc.fps_num = sp->fps;
    cr->view_desc.gop = sp->fps * 2u;
    vf_ring_set_desc(&cr->view_r, &cr->view_desc);
    cr->snap_desc.width = sp->view_w;
    cr->snap_desc.height = sp->view_h;
    vf_ring_set_desc(&cr->snap_r, &cr->snap_desc);
    if (yuv_view) (void)IMP_Encoder_YuvExit(yuv_view);
    if (yuv_main) (void)IMP_Encoder_YuvExit(yuv_main);
    free(sbs_osd_view);
    free(sbs_osd_main);
    free(sbs_view);
    free(src_cached);
    if (sbs_main) IMP_Encoder_VbmFree(sbs_main);
    free(jpg_buf);
    free(au_buf);
    if (fs1_en) (void)IMP_FrameSource_DisableChn(1);
    if (fs1_ok) (void)IMP_FrameSource_DestroyChn(1);
    return rc;
}

static int run_openimp_live(const struct sensor_pair *sp, const char *status_out,
                            const char *lens_param, const char *openimp_ver,
                            const char *cpu_info) {
    struct cap_rings cr;
    if (open_rings(&cr, sp) != 0) {
        fprintf(stderr, "t23-capture: open_rings failed (errno=%d)\n", errno);
        fflush(stderr);
        return 1;
    }

    int rc_imp = IMP_System_Init();
    if (rc_imp != 0) {
        fprintf(stderr, "t23-capture: IMP_System_Init failed (rc=%d)\n", rc_imp);
        fflush(stderr);
        close_rings(&cr);
        return 1;
    }
    fprintf(stderr, "t23-capture: IMP_System_Init OK (sensor=%s %ux%u@%ufps)\n",
            sp->sensor0, sp->main_w, sp->main_h, sp->fps);
    fflush(stderr);

    int isp_opened = 0, sensor_added = 0, sensor_enabled = 0, tuning_enabled = 0;

    IMPSensorInfo sinfo;
    memset(&sinfo, 0, sizeof sinfo);
    snprintf(sinfo.name, sizeof sinfo.name, "%s", sp->sensor0);
    sinfo.cbus_type = TX_SENSOR_CONTROL_INTERFACE_I2C;
    snprintf(sinfo.i2c.type, sizeof sinfo.i2c.type, "%s", sp->sensor0);
    sinfo.i2c.addr = sp->i2c0;
    sinfo.i2c_adapter = 0;
    sinfo.rst_gpio = T23_GPIO_SENSOR_RST;
    sinfo.pwdn_gpio = T23_GPIO_SENSOR_PWDN;
    sinfo.power_gpio = -1;
    sinfo.sensor_id = 0;

    if ((rc_imp = IMP_ISP_Open()) != 0) {
        fprintf(stderr, "t23-capture: IMP_ISP_Open failed (rc=%d errno=%d)\n", rc_imp, errno);
        fflush(stderr);
        goto fail;
    }
    isp_opened = 1;
    /* On T23, open-tx-isp loads /etc/sensor/<sensor>-t23.bin directly (symlinked to /system/system/sensor) */
    if ((rc_imp = IMP_ISP_AddSensor(&sinfo)) != 0) {
        fprintf(stderr, "t23-capture: IMP_ISP_AddSensor(%s @0x%02x) failed (rc=%d)\n",
                sinfo.name, sinfo.i2c.addr, rc_imp);
        fflush(stderr);
        goto fail;
    }
    sensor_added = 1;
    if ((rc_imp = IMP_ISP_EnableSensor()) != 0) {
        fprintf(stderr, "t23-capture: IMP_ISP_EnableSensor failed (rc=%d)\n", rc_imp);
        fflush(stderr);
        goto fail;
    }
    sensor_enabled = 1;
    fprintf(stderr, "t23-capture: IMP_ISP_EnableSensor OK\n");
    fflush(stderr);
    if (IMP_ISP_EnableTuning() == 0) tuning_enabled = 1;
    (void)IMP_ISP_Tuning_SetSensorFPS(sp->fps, 1u);

    struct live_counters cnt;
    memset(&cnt, 0, sizeof cnt);
    int force_single = 0;

    while (!g_stop) {
        int mode = force_single ? 0 : read_lens_mode(lens_param);
        int prc;
        if (mode == 2 || mode == 3) {
            prc = run_dual_sbs_pipeline(sp, &cr, &cnt, status_out, lens_param, openimp_ver, cpu_info, mode);
            if (prc != 0 && !g_stop) {
                fprintf(stderr, "t23-capture: %s pipeline failed, falling back to Lens 0\n",
                        mode == 3 ? "Top/Bottom" : "SBS");
                fflush(stderr);
                const char *mpath = getenv("T23_LENS_MODE_PATH");
                if (!mpath || !mpath[0]) mpath = T23_LENS_MODE_DEFAULT;
                if (write_text_atomic(mpath, "0\n") != 0)
                    force_single = 1;
                sleep_ms(200u);
            }
        } else {
            int fs = force_single;
            force_single = 0;
            prc = run_single_lens_pipeline(sp, &cr, &cnt, status_out, lens_param, openimp_ver, cpu_info, fs);
            if (prc != 0 && !g_stop)
                goto fail;
        }
    }

fail:
    if (tuning_enabled) (void)IMP_ISP_DisableTuning();
    if (sensor_enabled) (void)IMP_ISP_DisableSensor();
    if (sensor_added)   (void)IMP_ISP_DelSensor(&sinfo);
    if (isp_opened)     (void)IMP_ISP_Close();
    (void)IMP_System_Exit();
    close_rings(&cr);
    return g_stop ? 0 : 1;
}
#endif

static int parse_u32_strict(const char *s, uint32_t lo, uint32_t hi, uint32_t *out) {
    if (!s || !isdigit((unsigned char)s[0])) return -1;
    errno = 0;
    char *end = NULL;
    unsigned long v = strtoul(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0' || v < lo || v > hi) return -1;
    *out = (uint32_t)v;
    return 0;
}

int main(int argc, char **argv) {
    const char *sinfo_path = getenv("T23_SINFO_PATH");
    if (!sinfo_path || !sinfo_path[0]) sinfo_path = T23_PROC_SINFO;
    const char *status_out = getenv("T23_CAPTURE_STATUS");
    if (!status_out || !status_out[0]) status_out = "/run/vf/status/capture.json";
    const char *lens_param = getenv("T23_LENS_PARAM");
    if (!lens_param || !lens_param[0]) lens_param = T23_LENS_PARAM_DEFAULT;

    struct sigaction sa;
    memset(&sa, 0, sizeof sa);
    sigemptyset(&sa.sa_mask);
    sa.sa_flags = 0;
    sa.sa_handler = on_term;
    (void)sigaction(SIGTERM, &sa, NULL);
    (void)sigaction(SIGINT, &sa, NULL);
    sa.sa_handler = on_usr1;
    (void)sigaction(SIGUSR1, &sa, NULL);

    const struct sensor_pair *sp = detect_pair(sinfo_path);
    int isp_ok = (access(T23_DEV_TX_ISP, F_OK) == 0);
    int active_lens = read_lens_mode(lens_param);

    char openimp_ver[64] = "host-asan-vfr1";
    const char *cpu_info = "host";
#ifdef T23_WITH_OPENIMP
    IMPVersion ver;
    memset(&ver, 0, sizeof ver);
    if (IMP_System_GetVersion(&ver) == 0) {
        ver.aVersion[sizeof ver.aVersion - 1] = '\0';
        if (ver.aVersion[0]) snprintf(openimp_ver, sizeof openimp_ver, "%s", ver.aVersion);
        else snprintf(openimp_ver, sizeof openimp_ver, "openimp-t23-native");
    } else {
        snprintf(openimp_ver, sizeof openimp_ver, "openimp-t23-native");
    }
    const char *ci = IMP_System_GetCPUInfo();
    if (ci && ci[0]) cpu_info = ci;
    uint32_t p0_gen = 0, p0_roots = 0, p0_handles = 0, p0_edges = 0;
    (void)OpenIMP_P0_GetState(&p0_gen, &p0_roots, &p0_handles, &p0_edges);
#endif

    int self_test = 0;
    int once = 0;
    int synth_mode = 0;
    uint32_t synth_count = 3u;
    uint32_t hold_ms = 0u;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--self-test")) {
            self_test = 1;
        } else if (!strcmp(argv[i], "--once")) {
            once = 1;
        } else if (!strcmp(argv[i], "--synthetic")) {
            synth_mode = 1;
            if (i + 1 < argc && argv[i + 1][0] != '-') {
                if (parse_u32_strict(argv[++i], 1u, 100000u, &synth_count) != 0) {
                    fprintf(stderr, "t23-capture: invalid --synthetic count\n");
                    return 2;
                }
            }
        } else if (!strcmp(argv[i], "--hold-ms")) {
            if (i + 1 >= argc || parse_u32_strict(argv[++i], 0u, 3600000u, &hold_ms) != 0) {
                fprintf(stderr, "t23-capture: invalid --hold-ms value\n");
                return 2;
            }
        } else {
            fprintf(stderr, "t23-capture: unknown option '%s'\n", argv[i]);
            return 2;
        }
    }

    if (self_test) {
        /* Exercise thread-safe POSIX TZ evaluator + OSD font + BGRA + NV12 Y-strip under ASan/QEMU */
        struct tm t_win, t_sum, t_jst, t_syd;
        t23_localtime_posix_tz((time_t)1736942400LL, "CST6CDT,M3.2.0,M11.1.0", &t_win); /* 2025-01-15 12:00 UTC -> 06:00 CST */
        t23_localtime_posix_tz((time_t)1752580800LL, "CST6CDT,M3.2.0,M11.1.0", &t_sum); /* 2025-07-15 12:00 UTC -> 07:00 CDT */
        t23_localtime_posix_tz((time_t)1736942400LL, "JST-9", &t_jst);                  /* 2025-01-15 12:00 UTC -> 21:00 JST */
        t23_localtime_posix_tz((time_t)1736942400LL, "AEST-10AEDT,M10.1.0,M4.1.0/3", &t_syd); /* 12:00 UTC -> 23:00 AEDT */
        if (t_win.tm_hour != 6 || t_sum.tm_hour != 7 || t_jst.tm_hour != 21 || t_syd.tm_hour != 23) {
            fprintf(stderr, "t23-capture: POSIX TZ self-test failed (%d,%d,%d,%d)\n",
                    t_win.tm_hour, t_sum.tm_hour, t_jst.tm_hour, t_syd.tm_hour);
            return 1;
        }
        struct t23_osd_state tst_osd;
        memset(&tst_osd, 0, sizeof tst_osd);
        (void)t23_osd_refresh(&tst_osd, 1000u);
        uint32_t *tb = (uint32_t *)calloc(416u * 16u, sizeof(uint32_t));
        uint8_t *ty = (uint8_t *)malloc(416u * 16u);
        uint8_t *tf = (uint8_t *)calloc(640u * 368u, 1u);
        if (!tb || !ty || !tf) { free(tb); free(ty); free(tf); return 1; }
        t23_osd_render_bgra(tb, 416u, 16u, tst_osd.text, 1u);
        t23_osd_render_y_strip(ty, 416u, 16u, tst_osd.text, 1u, 1);
        t23_osd_blit_y_strip(tf, 640u, 368u, 8u, 344u, ty, 416u, 16u);
        int lit = 0;
        for (size_t i = 0; i < 416u * 16u; i++) {
            if (tb[i] == 0xFFFFFFFFu && ty[i] >= 200u) lit++;
        }
        free(tb); free(ty); free(tf);
        if (lit < 20) {
            fprintf(stderr, "t23-capture: OSD self-test failed (lit=%d)\n", lit);
            return 1;
        }
        return run_synthetic_mode(sp, status_out, openimp_ver, cpu_info,
                                  isp_ok, active_lens, 2u, hold_ms, 1);
    }
    if (synth_mode) {
        return run_synthetic_mode(sp, status_out, openimp_ver, cpu_info,
                                  isp_ok, active_lens, synth_count, hold_ms, 0);
    }
    if (once) {
        emit_status(status_out, sp, isp_ok, active_lens, "probe",
                    openimp_ver, cpu_info, 0u, 0u, 0, 0u, 1);
        return 0;
    }

    write_pidfile();
    emit_status(status_out, sp, isp_ok, active_lens,
                isp_ok ? "openimp-starting" : "standby-no-isp",
                openimp_ver, cpu_info, 0u, 0u, 0, 0u, 0);

#ifdef T23_WITH_OPENIMP
    if (isp_ok) {
        int rc = run_openimp_live(sp, status_out, lens_param, openimp_ver, cpu_info);
        (void)unlink(T23_CAPTURE_PID_PATH);
        return g_stop ? 0 : (rc ? rc : 1);
    }
#endif

    /* Standby heartbeat if /dev/tx-isp is absent (e.g. hardware-free test env) */
    while (!g_stop) {
        if (g_lens_sync) {
            g_lens_sync = 0;
            active_lens = read_lens_mode(lens_param);
        }
        emit_status(status_out, sp, access(T23_DEV_TX_ISP, F_OK) == 0,
                    read_lens_mode(lens_param), "standby",
                    openimp_ver, cpu_info, 0u, 0u, 0, 0u, 0);
        sleep_ms(2000u);
    }
    (void)unlink(T23_CAPTURE_PID_PATH);
    return 0;
}

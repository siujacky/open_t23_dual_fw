/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_hw.c - Clean-room GPL-2.0-or-later board hardware controller for Ingenic T23N
 * Dual-Lens (O-KAM QC6):
 *   - IR-Cut filter via TMI8150B (/dev/key_gpio 24-byte ioctl cmd=98 / 0x62, 100ms pulse + idle)
 *   - Dual-lens MIPI CSI switch via open-tx-isp sysfs (PA07 = GPIO 7) + SIGUSR1 IDR refresh
 *   - Shared LED PWM (/dev/pwm chn0 / PB17, 10 kHz, polarity=1) + verified O-KAM QC6
 *     channel-enable GPIOs: 850nm IR LED (PB29 = GPIO 61), White Floodlight (PB18 = GPIO 50)
 *   - Audible siren via detached fork+execv("/usr/sbin/t23-audio", "siren", "3", "--gain", "30")
 *     (zero shell, avoids GPIO 63 EBUSY, tracked via /run/t23/siren.pid)
 *   - SARADC LDR read (/dev/jz_adc_aux_0)
 * Strictly zero shell execution. Supports T23_HW_STATE mock file for ASan/QEMU tests.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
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
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#include "t23_dual_hw_map.h"

#define HW_STATE_DEFAULT   "/run/t23/hw.state"
#define HW_PERSIST_DEFAULT "/mnt/persist/cctv/hw.conf"
#define HW_SIREN_PID_PATH  "/run/t23/siren.pid"
#define HW_LOCK_PATH       "/run/t23/hw.lock"

static void hw_persist_flash_sync(void) {
    if (getenv("T23_HW_STATE") || getenv("T23_PERSIST_DISABLE")) return;
    const char *pbin = getenv("T23_PERSIST_BIN");
    if (!pbin || !pbin[0]) pbin = "/usr/sbin/t23-persist";
    if (access(pbin, X_OK) != 0) return;
    pid_t pid = fork();
    if (pid < 0) return;
    if (pid == 0) {
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > 2) close(devnull);
        }
        long maxfd = sysconf(_SC_OPEN_MAX);
        if (maxfd < 64 || maxfd > 4096) maxfd = 256;
        for (int fd = 3; fd < (int)maxfd; fd++) close(fd);
        char *argv[] = { (char *)pbin, "save", NULL };
        execv(pbin, argv);
        _exit(127);
    }
    int st = 0;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
}

static int hw_lock_acquire(void) {
    if (getenv("T23_HW_STATE")) return -1;
    int fd = open(HW_LOCK_PATH, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return -1;
    while (flock(fd, LOCK_EX) < 0) {
        if (errno != EINTR) {
            close(fd);
            return -1;
        }
    }
    return fd;
}

static int pid_matches_comm(pid_t pid, const char *want) {
    if (pid <= 1 || !want) return 0;
    char path[64], comm[64];
    snprintf(path, sizeof path, "/proc/%ld/comm", (long)pid);
    FILE *f = fopen(path, "r");
    if (!f) return 0;
    int ok = 0;
    if (fgets(comm, sizeof comm, f)) {
        size_t n = strcspn(comm, "\r\n");
        comm[n] = '\0';
        ok = (strcmp(comm, want) == 0);
    }
    fclose(f);
    return ok;
}

static int proc_read_stat(pid_t pid, char *out_state, unsigned long long *out_start) {
    if (pid <= 1) return -1;
    char path[64], buf[512];
    snprintf(path, sizeof path, "/proc/%ld/stat", (long)pid);
    FILE *f = fopen(path, "r");
    if (!f) return -1;
    size_t nr = fread(buf, 1, sizeof buf - 1, f);
    fclose(f);
    buf[nr] = '\0';
    char *rp = strrchr(buf, ')');
    if (!rp || rp[1] != ' ') return -1;
    char st = 0;
    unsigned long long starttime = 0;
    int matched = sscanf(rp + 2,
                         "%c %*d %*d %*d %*d %*d %*u %*u %*u %*u %*u %*u %*u %*d %*d %*d %*d %*d %*d %llu",
                         &st, &starttime);
    if (matched != 2) return -1;
    if (out_state) *out_state = st;
    if (out_start) *out_start = starttime;
    return 0;
}

static int pid_cmdline_arg1_is(pid_t pid, const char *want_arg1) {
    if (pid <= 1 || !want_arg1) return 0;
    char path[64], buf[256];
    snprintf(path, sizeof path, "/proc/%ld/cmdline", (long)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0) return 0;
    buf[n] = '\0';
    size_t a0 = strlen(buf);
    if (a0 + 1 >= (size_t)n) return 0;
    return strcmp(buf + a0 + 1, want_arg1) == 0;
}

static int pid_is_live_siren(pid_t pid, unsigned long long want_start) {
    char st = 0;
    unsigned long long cur_start = 0;
    if (proc_read_stat(pid, &st, &cur_start) != 0) return 0;
    if (st == 'Z' || st == 'X') return 0;
    if (want_start != 0 && cur_start != want_start) return 0;
    if (!pid_matches_comm(pid, "t23-audio")) return 0;
    if (!pid_cmdline_arg1_is(pid, "siren")) return 0;
    return kill(pid, 0) == 0;
}

static int write_text_atomic(const char *path, const char *data) {
    char tmp[256];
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
    int sync_ok = (fsync(fd) == 0);
    int close_ok = (close(fd) == 0);
    int rc = (sync_ok && close_ok && rename(tmp, path) == 0) ? 0 : -1;
    if (rc != 0) (void)unlink(tmp);
    return rc;
}

struct hw_state {
    int ircut_night; /* 0 = day (IR filter in), 1 = night (IR filter out) */
    int ir_led;      /* 0..100 percent */
    int white_led;   /* 0..100 percent */
    int spk_pa;      /* 0 or 1 (managed by audio.ko spk_gpio=63) */
    int siren;       /* 0 or 1 */
    int lens;        /* 0 = Lens 0 (primary), 1 = Lens 1 (secondary), 2 = Side-by-Side, 3 = Top/Bottom */
};

static const char *hw_state_path(void) {
    const char *p = getenv("T23_HW_STATE");
    return (p && p[0]) ? p : HW_STATE_DEFAULT;
}

static int parse_pct(const char *val) {
    if (!val || !val[0]) return -1;
    if (!strcmp(val, "on")) return 100;
    if (!strcmp(val, "off")) return 0;
    errno = 0;
    char *end = NULL;
    long v = strtol(val, &end, 10);
    if (errno != 0 || end == val || *end != '\0' || v < 0 || v > 100) return -1;
    return (int)v;
}

static int sysfs_gpio_set(int gpio, int val) {
    if (getenv("T23_HW_STATE") || gpio < 0) return 0;
    /* Safety invariant: never drive physical buttons (PB26=58, PB22=54, PB19=51) or audio.ko PA (PB31=63) */
    if (gpio == T23_GPIO_RST_BTN || gpio == T23_GPIO_SPK_PA ||
        gpio == T23_GPIO_FRONT_BTN1 || gpio == T23_GPIO_FRONT_BTN2) {
        return -1;
    }
    char path[96], buf[16];
    ssize_t wr = 0;
    snprintf(path, sizeof path, "/sys/class/gpio/gpio%d/direction", gpio);
    if (access(path, W_OK) != 0) {
        int efd = open("/sys/class/gpio/export", O_WRONLY | O_CLOEXEC);
        if (efd >= 0) {
            int n = snprintf(buf, sizeof buf, "%d", gpio);
            wr = write(efd, buf, (size_t)n);
            (void)wr;
            close(efd);
        }
    }
    /* Atomic glitch-free direction+level write ("high"/"low") */
    const char *dir_val = val ? "high" : "low";
    size_t dlen = strlen(dir_val);
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    wr = write(fd, dir_val, dlen);
    close(fd);
    if (wr == (ssize_t)dlen) return 0;
    /* Fallback if kernel sysfs refuses "high"/"low" */
    fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    wr = write(fd, "out", 3);
    close(fd);
    if (wr != 3) return -1;
    snprintf(path, sizeof path, "/sys/class/gpio/gpio%d/value", gpio);
    fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    wr = write(fd, val ? "1" : "0", 1);
    close(fd);
    return (wr == 1) ? 0 : -1;
}

static void notify_capture_lens_change(void) {
    FILE *pf = fopen("/run/t23/capture.pid", "r");
    if (pf) {
        long pid = 0;
        if (fscanf(pf, "%ld", &pid) == 1 && pid > 1 && pid_matches_comm((pid_t)pid, "t23-capture"))
            (void)kill((pid_t)pid, SIGUSR1);
        fclose(pf);
    }
}

static int open_isp_lens_set(int lens, int prev_lens) {
    if (getenv("T23_HW_STATE")) return 0;
    char mbuf[8], prev_buf[8];
    snprintf(mbuf, sizeof mbuf, "%d\n", lens);
    snprintf(prev_buf, sizeof prev_buf, "%d\n", prev_lens);
    if (lens == 2 || lens == 3) {
        if (write_text_atomic("/run/t23/lens_mode", mbuf) != 0) return -1;
        notify_capture_lens_change();
        return 0;
    }
    /* Apply hardware mux BEFORE persisting /run/t23/lens_mode so a failed switch leaves state clean */
    int hw_ok = 0;
    int fd = open("/sys/module/tx_isp_t23/parameters/mipi_active_lens", O_WRONLY | O_CLOEXEC);
    if (fd >= 0) {
        ssize_t wr = write(fd, lens ? "1\n" : "0\n", 2);
        close(fd);
        if (wr == 2) hw_ok = 1;
    }
    if (!hw_ok && sysfs_gpio_set(T23_GPIO_MIPI_SWITCH, lens ? 0 : 1) == 0) {
        hw_ok = 1;
    }
    if (!hw_ok) return -1;
    if (write_text_atomic("/run/t23/lens_mode", mbuf) != 0) {
        (void)write_text_atomic("/run/t23/lens_mode", prev_buf);
        return -1;
    }
    notify_capture_lens_change();
    return 0;
}

static int tmi_ircut_set(int night) {
    if (getenv("T23_HW_STATE")) return 0;
    int fd = open(T23_DEV_MOTOR, O_RDWR | O_CLOEXEC);
    if (fd < 0) return -1;
    /* Block termination signals across the 100ms bistable solenoid pulse so the coil
     * is ALWAYS returned to T23_IRCUT_MODE_IDLE and never left continuously energized. */
    sigset_t blk, old_sig;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    sigaddset(&blk, SIGHUP);
    int masked = (sigprocmask(SIG_BLOCK, &blk, &old_sig) == 0);

    struct t23_motor_ioctl_req req;
    memset(&req, 0, sizeof req);
    req.cmd = T23_MOTOR_CMD_IRCUT;
    req.p1 = night ? T23_IRCUT_MODE_NIGHT : T23_IRCUT_MODE_DAY;
    int rc = ioctl(fd, 0, &req);
    if (rc == 0) {
        struct timespec ts = { 0, 100000000L }, rem = { 0, 0 }; /* 100 ms */
        while (nanosleep(&ts, &rem) == -1 && errno == EINTR) ts = rem;
        memset(&req, 0, sizeof req);
        req.cmd = T23_MOTOR_CMD_IRCUT;
        req.p1 = T23_IRCUT_MODE_IDLE;
        (void)ioctl(fd, 0, &req);
    }
    close(fd);
    if (masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
    return rc;
}

static int read_siren_pidfile(pid_t *out_pid, unsigned long long *out_start) {
    FILE *pf = fopen(HW_SIREN_PID_PATH, "r");
    if (!pf) return -1;
    long pid = 0;
    unsigned long long st = 0;
    int got = fscanf(pf, "%ld %llu", &pid, &st);
    fclose(pf);
    if (got < 1 || pid <= 1) return -1;
    *out_pid = (pid_t)pid;
    *out_start = (got >= 2) ? st : 0ULL;
    return 0;
}

static int siren_is_running(void) {
    if (getenv("T23_HW_STATE")) return 0;
    pid_t pid = 0;
    unsigned long long st = 0;
    if (read_siren_pidfile(&pid, &st) != 0) return 0;
    int alive = pid_is_live_siren(pid, st);
    if (!alive) (void)unlink(HW_SIREN_PID_PATH);
    return alive;
}

static void stop_siren_audio(void) {
    if (getenv("T23_HW_STATE")) return;
    pid_t pid = 0;
    unsigned long long st = 0;
    if (read_siren_pidfile(&pid, &st) != 0) return;
    if (pid_is_live_siren(pid, st)) {
        (void)kill(pid, SIGTERM);
        for (int i = 0; i < 25; i++) {
            if (!pid_is_live_siren(pid, st)) break;
            struct timespec ts = { 0, 20000000L }; /* 20 ms (up to 500 ms) */
            nanosleep(&ts, NULL);
        }
        if (pid_is_live_siren(pid, st)) {
            (void)kill(pid, SIGKILL);
            for (int i = 0; i < 10; i++) {
                if (!pid_is_live_siren(pid, st)) break;
                struct timespec ts = { 0, 20000000L };
                nanosleep(&ts, NULL);
            }
        }
    }
    if (!pid_is_live_siren(pid, st)) {
        (void)unlink(HW_SIREN_PID_PATH);
    }
}

static int trigger_siren_audio(void) {
    if (getenv("T23_HW_STATE")) return 0;
    stop_siren_audio();
    const char *audio_bin = getenv("T23_AUDIO_BIN");
    if (!audio_bin || !audio_bin[0]) audio_bin = "/usr/sbin/t23-audio";
    if (access(audio_bin, X_OK) != 0) return -1;

    /* CLOEXEC status pipe: closes automatically on successful execv() (parent reads 0 bytes),
     * or delivers errno byte if execv() fails, closing the pre-execv comm race window completely. */
    int ep[2];
    if (pipe(ep) != 0) return -1;
    (void)fcntl(ep[0], F_SETFD, FD_CLOEXEC);
    (void)fcntl(ep[1], F_SETFD, FD_CLOEXEC);

    pid_t pid = fork();
    if (pid < 0) {
        close(ep[0]);
        close(ep[1]);
        return -1;
    }
    if (pid == 0) {
        close(ep[0]);
        (void)setsid();
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDOUT_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > 2) close(devnull);
        }
        long maxfd = sysconf(_SC_OPEN_MAX);
        if (maxfd < 64 || maxfd > 4096) maxfd = 256;
        for (int fd = 3; fd < (int)maxfd; fd++) {
            if (fd != ep[1]) close(fd);
        }
        char *argv[] = { (char *)audio_bin, "siren", "3", "--gain", "30", NULL };
        execv(audio_bin, argv);
        uint8_t err = (uint8_t)(errno ? errno : 127);
        ssize_t wn = write(ep[1], &err, 1);
        (void)wn;
        close(ep[1]);
        _exit(127);
    }
    close(ep[1]);
    uint8_t err = 0;
    ssize_t rn;
    do {
        rn = read(ep[0], &err, 1);
    } while (rn < 0 && errno == EINTR);
    close(ep[0]);
    if (rn > 0) {
        (void)waitpid(pid, NULL, 0);
        return -1;
    }
    unsigned long long st = 0;
    (void)proc_read_stat(pid, NULL, &st);
    char pbuf[64];
    snprintf(pbuf, sizeof pbuf, "%ld %llu\n", (long)pid, st);
    (void)write_text_atomic(HW_SIREN_PID_PATH, pbuf);
    return 0;
}

/*
 * Verified O-KAM QC6 LED + PWM drive architecture (from stock vp_project & sample_pwm_hal.ko):
 *   - Shared PWM chn 0 (PB17 / tcu_chn0): period = 100000 ns (10 kHz), polarity = 1 (active-high),
 *     duty = 0 or ((pct * 86) / 100 + 14) * 1000 ns (matches stock vp_pwm_su_set_duty 14%..100%).
 *   - T23_PWM_IOCTL_CONFIG (0x001) & CONFIG_DUTY (0x002) take &struct t23_pwm_ioctl_data;
 *     T23_PWM_IOCTL_ENABLE (0x010) & DISABLE (0x100) take integer (unsigned long)chn (NOT &d!).
 *   - Individual channel enables: White Floodlight = PB18 (GPIO 50), 850nm IR LED = PB29 (GPIO 61).
 */
static int apply_led_outputs(int ir_pct, int white_pct) {
    if (ir_pct < 0) ir_pct = 0;
    if (ir_pct > 100) ir_pct = 100;
    if (white_pct < 0) white_pct = 0;
    if (white_pct > 100) white_pct = 100;
    if (getenv("T23_HW_STATE")) return 0;

    int fd = open(T23_DEV_PWM, O_RDWR | O_CLOEXEC);
    if (fd < 0) return -1;

    int g_rc = 0;
    if (sysfs_gpio_set(T23_GPIO_WHITE_LED_REF, white_pct > 0 ? 1 : 0) != 0) g_rc = -1;
    if (sysfs_gpio_set(T23_GPIO_IR850_LED_REF, ir_pct > 0 ? 1 : 0) != 0) g_rc = -1;

    int pwm_pct = (ir_pct > white_pct) ? ir_pct : white_pct;
    struct t23_pwm_ioctl_data d;
    d.chn = 0;
    d.period = 100000; /* 10 kHz (stock vp_project 0x186a0 ns) */
    d.polarity = 1;    /* sample_pwm_hal inverts 1->0 (PWM_POLARITY_NORMAL active-high) */
    int p_rc = 0;
    if (pwm_pct <= 0) {
        d.duty = 0;
        if (ioctl(fd, T23_PWM_IOCTL_CONFIG, &d) != 0) p_rc = -1;
        if (ioctl(fd, T23_PWM_IOCTL_DISABLE, (unsigned long)0) != 0) p_rc = -1;
    } else {
        int scaled = (pwm_pct * 86) / 100 + 14;
        if (scaled > 100) scaled = 100;
        d.duty = scaled * 1000;
        if (ioctl(fd, T23_PWM_IOCTL_CONFIG, &d) != 0) p_rc = -1;
        if (ioctl(fd, T23_PWM_IOCTL_ENABLE, (unsigned long)0) != 0) p_rc = -1;
        if (ioctl(fd, T23_PWM_IOCTL_CONFIG_DUTY, &d) != 0) p_rc = -1;
    }
    close(fd);
    return (g_rc == 0 && p_rc == 0) ? 0 : -1;
}

static int read_ldr_adc(void) {
    if (getenv("T23_HW_STATE")) return 512;
    int fd = open(T23_DEV_ADC_LDR, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    int raw = -1;
    if (read(fd, &raw, sizeof raw) != (ssize_t)sizeof raw) raw = -1;
    close(fd);
    return raw;
}

static void state_load_from(const char *path, struct hw_state *s) {
    FILE *f = fopen(path, "r");
    if (!f) return;
    char line[64];
    while (fgets(line, sizeof line, f)) {
        int v = 0;
        if (sscanf(line, "ircut_night=%d", &v) == 1) s->ircut_night = v ? 1 : 0;
        else if (sscanf(line, "ir_led=%d", &v) == 1) s->ir_led = (v < 0 ? 0 : (v > 100 ? 100 : v));
        else if (sscanf(line, "white_led=%d", &v) == 1) s->white_led = (v < 0 ? 0 : (v > 100 ? 100 : v));
        else if (sscanf(line, "spk_pa=%d", &v) == 1) s->spk_pa = v ? 1 : 0;
        else if (sscanf(line, "siren=%d", &v) == 1) s->siren = v ? 1 : 0;
        else if (sscanf(line, "lens=%d", &v) == 1) s->lens = (v >= 0 && v <= 3) ? v : 0;
    }
    fclose(f);
}

static void state_load(struct hw_state *s) {
    memset(s, 0, sizeof *s);
    if (!getenv("T23_HW_STATE")) {
        /* Seed defaults from persisted hw.conf if live /run/t23/hw.state does not exist yet */
        state_load_from(HW_PERSIST_DEFAULT, s);
        s->siren = 0;
    }
    state_load_from(hw_state_path(), s);
}

static void state_save(const struct hw_state *s, int persist_cfg) {
    char buf[160];
    snprintf(buf, sizeof buf,
             "ircut_night=%d\nir_led=%d\nwhite_led=%d\nspk_pa=%d\nsiren=%d\nlens=%d\n",
             s->ircut_night, s->ir_led, s->white_led, s->spk_pa, s->siren, s->lens);
    if (write_text_atomic(hw_state_path(), buf) != 0) {
        FILE *f = fopen(hw_state_path(), "w");
        if (f) {
            fputs(buf, f);
            fclose(f);
        }
    }
    if (persist_cfg && !getenv("T23_HW_STATE")) {
        char pbuf[128];
        snprintf(pbuf, sizeof pbuf,
                 "ircut_night=%d\nir_led=%d\nwhite_led=%d\nlens=%d\n",
                 s->ircut_night, s->ir_led, s->white_led, s->lens);
        if (write_text_atomic(HW_PERSIST_DEFAULT, pbuf) == 0) {
            hw_persist_flash_sync();
        }
    }
}

static void print_json(const struct hw_state *s) {
    int ldr = read_ldr_adc();
    const char *lmode = (s->lens == 3) ? "top_bottom"
                      : (s->lens == 2) ? "dual"
                      : (s->lens == 1 ? "lens1" : "lens0");
    printf("{\"ok\":true,\"ircut\":\"%s\",\"ir_led\":%d,\"white_led\":%d,"
           "\"spk_pa\":%d,\"siren\":%d,\"lens\":%d,\"lens_mode\":\"%s\",\"mipi_switch_gpio\":%d,\"ldr_raw\":%d}\n",
           s->ircut_night ? "night" : "day", s->ir_led, s->white_led,
           s->spk_pa, s->siren, s->lens, lmode, T23_GPIO_MIPI_SWITCH, ldr);
}

int main(int argc, char **argv) {
    int lfd = hw_lock_acquire();
    struct hw_state s;
    state_load(&s);
    if (!getenv("T23_HW_STATE")) s.siren = siren_is_running();

    if (argc < 2 || !strcmp(argv[1], "status")) {
        print_json(&s);
        if (lfd >= 0) close(lfd);
        return 0;
    }
    const char *cmd = argv[1];
    if (!strcmp(cmd, "restore")) {
        /* Boot-time restore of persisted hw.conf (lens, ircut, IR/white LED) without triggering siren */
        s.siren = 0;
        (void)tmi_ircut_set(s.ircut_night);
        (void)apply_led_outputs(s.ir_led, s.white_led);
        (void)open_isp_lens_set(s.lens, 0);
        state_save(&s, 0);
        print_json(&s);
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (argc < 3 || !argv[2][0]) {
        fprintf(stderr, "Usage: t23-hw <status|restore|ircut day|night|ir_led 0..100|toggle|white_led 0..100|toggle|spk_pa 0|1|siren 0|1|toggle|lens 0|1|2|3>\n");
        if (lfd >= 0) close(lfd);
        return 2;
    }
    const char *val = argv[2];
    int hw_rc = 0;
    int persist_cfg = 0;

    if (!strcmp(cmd, "ircut")) {
        int next_night = 0;
        if (!strcmp(val, "night") || !strcmp(val, "1") || !strcmp(val, "on")) {
            next_night = 1;
        } else if (!strcmp(val, "day") || !strcmp(val, "0") || !strcmp(val, "off")) {
            next_night = 0;
        } else {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid ircut value (day|night)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        hw_rc = tmi_ircut_set(next_night);
        if (hw_rc != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"ircut hardware ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        s.ircut_night = next_night;
        persist_cfg = 1;
    } else if (!strcmp(cmd, "ir_led")) {
        int p = !strcmp(val, "toggle") ? (s.ir_led > 0 ? 0 : 100) : parse_pct(val);
        if (p < 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid ir_led value (0..100|on|off|toggle)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        hw_rc = apply_led_outputs(p, s.white_led);
        if (hw_rc != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"ir_led hardware write failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        s.ir_led = p;
        persist_cfg = 1;
    } else if (!strcmp(cmd, "white_led")) {
        int p = !strcmp(val, "toggle") ? (s.white_led > 0 ? 0 : 100) : parse_pct(val);
        if (p < 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid white_led value (0..100|on|off|toggle)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        hw_rc = apply_led_outputs(s.ir_led, p);
        if (hw_rc != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"white_led hardware write failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        s.white_led = p;
        persist_cfg = 1;
    } else if (!strcmp(cmd, "spk_pa")) {
        if (!strcmp(val, "on") || !strcmp(val, "1")) s.spk_pa = 1;
        else if (!strcmp(val, "off") || !strcmp(val, "0")) s.spk_pa = 0;
        else {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid spk_pa value (0|1|on|off)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
    } else if (!strcmp(cmd, "siren")) {
        int running = getenv("T23_HW_STATE") ? s.siren : siren_is_running();
        int next_siren = 0;
        if (!strcmp(val, "toggle")) next_siren = running ? 0 : 1;
        else if (!strcmp(val, "on") || !strcmp(val, "1")) next_siren = 1;
        else if (!strcmp(val, "off") || !strcmp(val, "0")) next_siren = 0;
        else {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid siren value (0|1|on|off|toggle)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        if (next_siren) {
            if (trigger_siren_audio() != 0) {
                fprintf(stderr, "{\"ok\":false,\"error\":\"failed to start siren audio\"}\n");
                if (lfd >= 0) close(lfd);
                return 1;
            }
            s.siren = 1;
        } else {
            stop_siren_audio();
            s.siren = 0;
        }
    } else if (!strcmp(cmd, "lens")) {
        int next_lens = 0;
        if (!strcmp(val, "0") || !strcmp(val, "primary")) next_lens = 0;
        else if (!strcmp(val, "1") || !strcmp(val, "secondary")) next_lens = 1;
        else if (!strcmp(val, "2") || !strcmp(val, "dual") || !strcmp(val, "sbs") || !strcmp(val, "both")) next_lens = 2;
        else if (!strcmp(val, "3") || !strcmp(val, "top_bottom") || !strcmp(val, "tb") || !strcmp(val, "stack") || !strcmp(val, "stacked") || !strcmp(val, "vertical")) next_lens = 3;
        else {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid lens value (0|1|2|3|dual|top_bottom)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        hw_rc = open_isp_lens_set(next_lens, s.lens);
        if (hw_rc != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"lens switch hardware write failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        s.lens = next_lens;
        persist_cfg = 1;
    } else {
        fprintf(stderr, "Usage: t23-hw <status|restore|ircut day|night|ir_led 0..100|toggle|white_led 0..100|toggle|spk_pa 0|1|siren 0|1|toggle|lens 0|1|2|3>\n");
        if (lfd >= 0) close(lfd);
        return 2;
    }

    state_save(&s, persist_cfg);
    print_json(&s);
    if (lfd >= 0) close(lfd);
    return 0;
}

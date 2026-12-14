/* SPDX-License-Identifier: MIT */
/*
 * t23_onvif_ext.h - Ingenic T23N Dual-Lens (O-KAM QC6 / open-t23-dual) backend
 * API & TMI8150B PTZ extensions for onvifd. Strictly zero shell-spawning calls
 * (pure bounded fork+execv with watchdog petting) and strict input allowlisting.
 */
#ifndef T23_ONVIF_EXT_H
#define T23_ONVIF_EXT_H

#include <ctype.h>
#include <math.h>
#include <poll.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/wait.h>

#define T23_EXEC_TIMEOUT_MS 8000L

static int t23_is_signed_int_str(const char *s, int lo, int hi) {
    if (!s || !s[0]) return 0;
    errno = 0;
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0') return 0;
    return v >= lo && v <= hi;
}

static int t23_is_complete_json_obj(const char *s, int truncated) {
    if (truncated || !s || s[0] != '{') return 0;
    size_t len = strlen(s);
    while (len > 0 && (s[len - 1] == '\n' || s[len - 1] == '\r' || s[len - 1] == ' ')) len--;
    return len >= 2 && s[len - 1] == '}';
}

static void t23_close_child_fds(void) {
    long maxfd = sysconf(_SC_OPEN_MAX);
    if (maxfd < 64 || maxfd > 4096) maxfd = 256;
    for (int fd = 3; fd < (int)maxfd; fd++) close(fd);
}

/* Bounded, non-blocking, watchdog-safe fork+execv capturing stdout only (stderr -> /dev/null
 * so helper diagnostics never corrupt JSON output). Sets *out_trunc=1 if stdout exceeded cap. */
static int t23_exec_capture_to(char *const argv[], char *out, size_t cap, int *out_trunc, long timeout_ms) {
    if (out_trunc) *out_trunc = 0;
    if (out && cap > 0) out[0] = '\0';
    if (timeout_ms <= 0) timeout_ms = T23_EXEC_TIMEOUT_MS;
    int pfd[2];
    if (pipe2(pfd, O_CLOEXEC) != 0) return -1;
    pid_t pid = fork();
    if (pid < 0) { close(pfd[0]); close(pfd[1]); return -1; }
    if (pid == 0) {
        close(pfd[0]);
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > 2) close(devnull);
        }
        dup2(pfd[1], STDOUT_FILENO);
        if (pfd[1] > 2) close(pfd[1]);
        t23_close_child_fds();
        execv(argv[0], argv);
        _exit(127);
    }
    close(pfd[1]);
    int fl = fcntl(pfd[0], F_GETFL, 0);
    if (fl >= 0) (void)fcntl(pfd[0], F_SETFL, fl | O_NONBLOCK);

    size_t got = 0;
    int trunc = 0, timed_out = 0;
    ms_t deadline = now_ms() + timeout_ms;
    char drain[256];

    for (;;) {
        wdt_kick_if_due();
        ms_t now = now_ms();
        if (now >= deadline) {
            timed_out = 1;
            break;
        }
        int rem = (int)(deadline - now);
        if (rem > 250) rem = 250;
        struct pollfd p = { .fd = pfd[0], .events = POLLIN };
        int pr = poll(&p, 1, rem);
        if (pr < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (pr == 0) continue;
        ssize_t n;
        if (out && cap > 0 && got + 1 < cap) {
            n = read(pfd[0], out + got, cap - 1 - got);
            if (n > 0) got += (size_t)n;
        } else {
            n = read(pfd[0], drain, sizeof drain);
            if (n > 0) trunc = 1;
        }
        if (n < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
            break;
        }
        if (n == 0) break;
    }
    close(pfd[0]);

    if (out && cap > 0) {
        while (got > 0 && (out[got - 1] == '\n' || out[got - 1] == '\r')) got--;
        out[got] = '\0';
    }
    if (out_trunc) *out_trunc = trunc;

    int st = 0;
    if (timed_out) {
        (void)kill(pid, SIGKILL);
        while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
        logmsg("t23_exec_capture: helper '%s' timed out after %ld ms", argv[0], timeout_ms);
        return -1;
    }
    for (;;) {
        pid_t w = waitpid(pid, &st, WNOHANG);
        if (w == pid) break;
        if (w < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        wdt_kick_if_due();
        if (now_ms() >= deadline) {
            (void)kill(pid, SIGKILL);
            while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
            return -1;
        }
        struct timespec ts = { 0, 10000000L }; /* 10 ms */
        nanosleep(&ts, NULL);
    }
    wdt_kick_if_due();
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

static int t23_exec_capture_ex(char *const argv[], char *out, size_t cap, int *out_trunc) {
    return t23_exec_capture_to(argv, out, cap, out_trunc, T23_EXEC_TIMEOUT_MS);
}

static int t23_exec_simple_timeout(char *const argv[], long timeout_ms) {
    return t23_exec_capture_to(argv, NULL, 0, NULL, timeout_ms);
}

static int t23_exec_simple(char *const argv[]) {
    return t23_exec_capture_to(argv, NULL, 0, NULL, T23_EXEC_TIMEOUT_MS);
}

/* Detached double-fork execv so front-button hardware actions never stall onvifd's main loop */
static void t23_exec_async(char *const argv[]) {
    pid_t pid = fork();
    if (pid < 0) return;
    if (pid == 0) {
        pid_t pid2 = fork();
        if (pid2 == 0) {
            int devnull = open("/dev/null", O_RDWR);
            if (devnull >= 0) {
                dup2(devnull, STDIN_FILENO);
                dup2(devnull, STDOUT_FILENO);
                dup2(devnull, STDERR_FILENO);
                if (devnull > 2) close(devnull);
            }
            t23_close_child_fds();
            execv(argv[0], argv);
            _exit(127);
        }
        _exit(0);
    }
    int st = 0;
    while (waitpid(pid, &st, 0) < 0 && errno == EINTR) {}
}

static const char *t23_bin_path(const char *env_key, const char *def_path) {
    const char *p = getenv(env_key);
    return (p && p[0]) ? p : def_path;
}

static void t23_persist_flash_sync(void) {
    if (factory_reset_begun || getenv("T23_PERSIST_DISABLE")) return;
    const char *pbin = t23_bin_path("T23_PERSIST_BIN", "/usr/sbin/t23-persist");
    if (access(pbin, X_OK) != 0) return;
    char *argv[] = { (char *)pbin, "save", NULL };
    if (t23_exec_simple_timeout(argv, 10000L) != 0) {
        logmsg("t23-persist save returned error");
    }
}

static void t23_debug_persist_json(struct buf *b) {
    char out[512] = "";
    int trunc = 0;
    const char *pbin = t23_bin_path("T23_PERSIST_BIN", "/usr/sbin/t23-persist");
    char *argv[] = { (char *)pbin, "status", NULL };
    bprintf(b, ",\"persist\":");
    if (access(pbin, X_OK) == 0 && t23_exec_capture_ex(argv, out, sizeof out, &trunc) == 0 &&
        t23_is_complete_json_obj(out, trunc)) {
        bprintf(b, "%s", out);
    } else {
        bprintf(b, "{\"ok\":false,\"storage\":\"mtd5_ab\"}");
    }
}

static void t23_handle_hwprobe_get(int fd) {
    char buf[4096] = "";
    int trunc = 0;
    char *argv[] = { (char *)t23_bin_path("T23_HWPROBE_BIN", "/usr/sbin/t23-hwprobe"), NULL };
    if (t23_exec_capture_ex(argv, buf, sizeof buf, &trunc) == 0 && t23_is_complete_json_obj(buf, trunc)) {
        http_send(fd, 200, "application/json", NULL, buf, strlen(buf));
        return;
    }
    const char *fallback = "{\"platform\":\"open-t23-dual\",\"soc\":\"Ingenic T23N\",\"motor\":\"TMI8150B@0x20\",\"dual_lens\":true}";
    http_send(fd, 200, "application/json", NULL, fallback, strlen(fallback));
}

static void t23_handle_hw_get(int fd) {
    char buf[2048] = "";
    int trunc = 0;
    char *argv[] = { (char *)t23_bin_path("T23_HW_BIN", "/usr/sbin/t23-hw"), "status", NULL };
    if (t23_exec_capture_ex(argv, buf, sizeof buf, &trunc) == 0 && t23_is_complete_json_obj(buf, trunc)) {
        http_send(fd, 200, "application/json", NULL, buf, strlen(buf));
        return;
    }
    const char *fallback = "{\"ok\":true,\"ircut\":\"day\",\"ir_led\":0,\"white_led\":0,\"spk_pa\":0,\"siren\":0,\"lens\":0,\"lens_mode\":\"lens0\"}";
    http_send(fd, 200, "application/json", NULL, fallback, strlen(fallback));
}

static void t23_handle_hw_post(int fd, const char *body) {
    if (in_setup()) {
        json_err(fd, 403, "hardware controls disabled while open setup hotspot is active");
        return;
    }
    char cmd[32] = "", val[32] = "", out[1024] = "";
    int cr = form_get(body, "cmd", cmd, sizeof cmd);
    if (cr != 1) {
        json_err(fd, 400, "missing or invalid cmd (ircut|ir_led|white_led|siren|lens)");
        return;
    }
    int vr = form_get(body, "val", val, sizeof val);
    if (vr < 0) {
        json_err(fd, 400, "invalid val encoding");
        return;
    }
    const char *bin = t23_bin_path("T23_HW_BIN", "/usr/sbin/t23-hw");
    int trunc = 0;
    if (!strcmp(cmd, "lens")) {
        if (strcmp(val, "0") && strcmp(val, "1") && strcmp(val, "2") && strcmp(val, "3") &&
            strcmp(val, "primary") && strcmp(val, "secondary") &&
            strcmp(val, "dual") && strcmp(val, "sbs") && strcmp(val, "both") &&
            strcmp(val, "top_bottom") && strcmp(val, "tb") && strcmp(val, "stack") &&
            strcmp(val, "stacked") && strcmp(val, "vertical")) {
            json_err(fd, 400, "invalid lens val (0|1|2|3|dual|top_bottom)");
            return;
        }
        char *argv[] = { (char *)bin, "lens", val, NULL };
        int rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        if (rc == 0 && t23_is_complete_json_obj(out, trunc)) http_send(fd, 200, "application/json", NULL, out, strlen(out));
        else json_err(fd, 500, "lens switch failed");
        return;
    }
    if (!strcmp(cmd, "ircut")) {
        if (strcmp(val, "day") && strcmp(val, "night") && strcmp(val, "0") && strcmp(val, "1")) {
            json_err(fd, 400, "invalid ircut val (day|night)");
            return;
        }
        char *argv[] = { (char *)bin, "ircut", val, NULL };
        int rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        if (rc == 0 && t23_is_complete_json_obj(out, trunc)) http_send(fd, 200, "application/json", NULL, out, strlen(out));
        else json_err(fd, 500, "ircut failed");
        return;
    }
    if (!strcmp(cmd, "ir_led") || !strcmp(cmd, "white_led")) {
        if (strcmp(val, "on") && strcmp(val, "off") && strcmp(val, "toggle") && !t23_is_signed_int_str(val, 0, 100)) {
            json_err(fd, 400, "invalid led val (0..100|on|off|toggle)");
            return;
        }
        char *argv[] = { (char *)bin, cmd, val, NULL };
        int rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        if (rc == 0 && t23_is_complete_json_obj(out, trunc)) http_send(fd, 200, "application/json", NULL, out, strlen(out));
        else json_err(fd, 500, "led control failed");
        return;
    }
    if (!strcmp(cmd, "siren")) {
        if (strcmp(val, "on") && strcmp(val, "off") && strcmp(val, "toggle") && strcmp(val, "0") && strcmp(val, "1")) {
            json_err(fd, 400, "invalid siren val (on|off|toggle|0|1)");
            return;
        }
        char *argv[] = { (char *)bin, "siren", val, NULL };
        int rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        if (rc == 0 && t23_is_complete_json_obj(out, trunc)) http_send(fd, 200, "application/json", NULL, out, strlen(out));
        else json_err(fd, 500, "siren control failed");
        return;
    }
    json_err(fd, 400, "unsupported hw cmd");
}

/* ---------------- O-KAM QC6 Front Buttons (PB22=54, PB19=51) ----------------
 * Short press (< 2s): capture & emit ONVIF DigitalInput + /api/events event.
 * Button 1 (PB22) 2s long press: emit event + toggle White Floodlight.
 * Button 2 (PB19) 2s long press: emit event + trigger/toggle Siren.
 */
static struct button t23_btn1, t23_btn2;
static int t23_btn1_ok, t23_btn2_ok;
static int t23_btn1_long, t23_btn2_long;
static unsigned t23_btn_seq;
static int t23_btn_has_last;
static struct {
    unsigned seq;
    int button;
    int gpio;
    long held_ms;
    time_t utc;
    char press[12];
    char action[24];
} t23_btn_last;

static void t23_buttons_init(void) {
    if (gpio_export(T23_GPIO_FRONT_BTN1) == 0 && gpio_set_dir(T23_GPIO_FRONT_BTN1, 0, 0) == 0) {
        /* Explicit direction=in required: Linux 3.10 gpiolib caches FLAG_IS_OUT=0 on export
         * even when U-Boot left PB22 as OUT_1 in hardware PAT1/PAT0 registers. */
        button_init(&t23_btn1, T23_GPIO_FRONT_BTN1, BUTTON_ACTIVE_LOW);
        t23_btn1_ok = 1;
        logmsg("front button 1 ready on GPIO %d (PB22, 2s hold -> floodlight)", T23_GPIO_FRONT_BTN1);
    } else {
        logmsg("front button 1 GPIO %d not available", T23_GPIO_FRONT_BTN1);
    }
    if (gpio_export(T23_GPIO_FRONT_BTN2) == 0 && gpio_set_dir(T23_GPIO_FRONT_BTN2, 0, 0) == 0) {
        button_init(&t23_btn2, T23_GPIO_FRONT_BTN2, BUTTON_ACTIVE_LOW);
        t23_btn2_ok = 1;
        logmsg("front button 2 ready on GPIO %d (PB19, 2s hold -> siren)", T23_GPIO_FRONT_BTN2);
    } else {
        logmsg("front button 2 GPIO %d not available", T23_GPIO_FRONT_BTN2);
    }
}

static void t23_record_btn_event(int id, const char *press, long held_ms, const char *action) {
    t23_btn_seq++;
    t23_btn_has_last = 1;
    t23_btn_last.seq = t23_btn_seq;
    t23_btn_last.button = id;
    t23_btn_last.gpio = (id == 1) ? T23_GPIO_FRONT_BTN1 : T23_GPIO_FRONT_BTN2;
    t23_btn_last.held_ms = held_ms;
    t23_btn_last.utc = time(NULL);
    snprintf(t23_btn_last.press, sizeof t23_btn_last.press, "%s", press);
    snprintf(t23_btn_last.action, sizeof t23_btn_last.action, "%s", action);

    unsigned hidx = (unsigned)hist_n;
    hist_n++;
    struct hist *h = &hist[hidx % 20u];
    h->t = t23_btn_last.utc;
    if (!strcmp(press, "long"))
        snprintf(h->name, sizeof h->name, "btn%d:long:%s", id, action);
    else
        snprintf(h->name, sizeof h->name, "btn%d:short", id);

    /* Pulse off->on if already active so rapid discrete taps are never suppressed in ONVIF PullPoint */
    const char *topic = (id == 1) ? "button1" : "button2";
    (void)ext_event(topic, 0, 0);
    (void)ext_event(topic, 1, !strcmp(press, "long") ? 5000L : 3000L);
    logmsg("front button %d (gpio%d) %s press (%ld ms) -> %s [seq=%u]",
           id, t23_btn_last.gpio, press, held_ms, action, t23_btn_seq);
}

static ms_t t23_btn_last_tick_ms;

static void t23_buttons_tick(ms_t now) {
    long held = 0;
    const char *hw_bin = t23_bin_path("T23_HW_BIN", "/usr/sbin/t23-hw");
    int stalled = (t23_btn_last_tick_ms > 0 && now > t23_btn_last_tick_ms + 500L);
    t23_btn_last_tick_ms = now;

    if (t23_btn1_ok) {
        ms_t n1 = now_ms();
        enum button_event e1 = button_poll(&t23_btn1, (long)n1, &held);
        if (e1 == BUTTON_DOWN) {
            t23_btn1_long = 0;
            logmsg("front button 1 (PB22/gpio%d) pressed", T23_GPIO_FRONT_BTN1);
        } else if (e1 == BUTTON_HELD && !stalled && t23_btn1.raw == t23_btn1.stable &&
                   !t23_btn1_long && held >= T23_FRONT_BTN_LONG_MS) {
            t23_btn1_long = 1;
            t23_record_btn_event(1, "long", held, "floodlight");
            char *argv[] = { (char *)hw_bin, "white_led", "toggle", NULL };
            t23_exec_async(argv);
        } else if (e1 == BUTTON_UP) {
            if (!t23_btn1_long) {
                if (!stalled && held >= T23_FRONT_BTN_LONG_MS) {
                    t23_record_btn_event(1, "long", held, "floodlight");
                    char *argv[] = { (char *)hw_bin, "white_led", "toggle", NULL };
                    t23_exec_async(argv);
                } else {
                    t23_record_btn_event(1, "short", held, "event");
                }
            }
            t23_btn1_long = 0;
        }
    }

    if (t23_btn2_ok) {
        ms_t n2 = now_ms();
        enum button_event e2 = button_poll(&t23_btn2, (long)n2, &held);
        if (e2 == BUTTON_DOWN) {
            t23_btn2_long = 0;
            logmsg("front button 2 (PB19/gpio%d) pressed", T23_GPIO_FRONT_BTN2);
        } else if (e2 == BUTTON_HELD && !stalled && t23_btn2.raw == t23_btn2.stable &&
                   !t23_btn2_long && held >= T23_FRONT_BTN_LONG_MS) {
            t23_btn2_long = 1;
            t23_record_btn_event(2, "long", held, "siren");
            char *argv[] = { (char *)hw_bin, "siren", "toggle", NULL };
            t23_exec_async(argv);
        } else if (e2 == BUTTON_UP) {
            if (!t23_btn2_long) {
                if (!stalled && held >= T23_FRONT_BTN_LONG_MS) {
                    t23_record_btn_event(2, "long", held, "siren");
                    char *argv[] = { (char *)hw_bin, "siren", "toggle", NULL };
                    t23_exec_async(argv);
                } else {
                    t23_record_btn_event(2, "short", held, "event");
                }
            }
            t23_btn2_long = 0;
        }
    }
}

static void t23_events_json_extra(struct buf *b) {
    bprintf(b, ",\"buttons\":{\"btn1\":{\"gpio\":%d,\"ready\":%s,\"pressed\":%s,\"short\":\"event\",\"long_2s\":\"floodlight\"},"
               "\"btn2\":{\"gpio\":%d,\"ready\":%s,\"pressed\":%s,\"short\":\"event\",\"long_2s\":\"siren\"},"
               "\"seq\":%u,\"last\":",
            T23_GPIO_FRONT_BTN1, t23_btn1_ok ? "true" : "false", (t23_btn1_ok && t23_btn1.stable == 1) ? "true" : "false",
            T23_GPIO_FRONT_BTN2, t23_btn2_ok ? "true" : "false", (t23_btn2_ok && t23_btn2.stable == 1) ? "true" : "false",
            t23_btn_seq);
    if (t23_btn_has_last) {
        char ts[32];
        utc_str(t23_btn_last.utc, ts, sizeof ts);
        bprintf(b, "{\"seq\":%u,\"button\":%d,\"gpio\":%d,\"press\":",
                t23_btn_last.seq, t23_btn_last.button, t23_btn_last.gpio);
        json_str(b, t23_btn_last.press);
        bprintf(b, ",\"held_ms\":%ld,\"action\":", t23_btn_last.held_ms);
        json_str(b, t23_btn_last.action);
        bprintf(b, ",\"t\":");
        json_str(b, ts);
        bprintf(b, "}");
    } else {
        bprintf(b, "null");
    }
    bprintf(b, "}");
}

/* ---------------- Native TMI8150B PTZ Primitives for ONVIF + Web UI ---------------- */
static int t23_ptz_axis_read(struct axis *a) {
    long x = T23_MOTOR_H_MID_STEP;
    long y = T23_MOTOR_V_MID_STEP;
    int busy = 0;
    int got_hw = 0;

    if (!getenv("T23_PTZ_MOCK")) {
        int mfd = open(T23_DEV_MOTOR, O_RDWR | O_CLOEXEC);
        if (mfd >= 0) {
            struct t23_motor_ioctl_req req;
            memset(&req, 0, sizeof req);
            req.cmd = T23_MOTOR_CMD_GET_PRESIT;
            if (ioctl(mfd, 0, &req) == 0) {
                x = req.level_x;
                y = req.vert_y;
                got_hw = 1;
            }
            memset(&req, 0, sizeof req);
            req.cmd = T23_MOTOR_CMD_GET_BUSY;
            if (ioctl(mfd, 0, &req) == 0) {
                busy = req.flag ? 1 : 0;
            }
            close(mfd);
        }
    }
    if (!got_hw) {
        const char *p = getenv("T23_PTZ_MOCK");
        if (!p || !p[0]) p = "/run/t23/ptz_state.conf";
        FILE *f = fopen(p, "r");
        if (f) {
            char line[96];
            while (fgets(line, sizeof line, f)) {
                long val = 0;
                if (sscanf(line, "x=%ld", &val) == 1) x = val;
                else if (sscanf(line, "y=%ld", &val) == 1) y = val;
            }
            fclose(f);
        }
    }
    if (x < 0) x = 0; else if (x > T23_MOTOR_H_MAX_STEP) x = T23_MOTOR_H_MAX_STEP;
    if (y < 0) y = 0; else if (y > T23_MOTOR_V_MAX_STEP) y = T23_MOTOR_V_MAX_STEP;
    if (a == &g_pan) {
        a->min = 0;
        a->max = T23_MOTOR_H_MAX_STEP;
        a->pos = x;
    } else {
        /* Verified QC6 physical axis: y=0 is full tilt UP (+1.0), y=1800 is full tilt DOWN (-1.0).
         * Storing (V_max - y) ensures upstream axis_norm(&g_tilt) returns +1.0 UP .. -1.0 DOWN. */
        a->min = 0;
        a->max = T23_MOTOR_V_MAX_STEP;
        a->pos = T23_MOTOR_V_MAX_STEP - y;
    }
    a->moving = busy || (ptz_deadline != 0);
    return 1;
}

static int t23_ptz_stop_hw(char *out, size_t cap, int *trunc) {
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    char *argv[] = { (char *)bin, "stop", NULL };
    ptz_deadline = 0;
    return t23_exec_capture_ex(argv, out, cap, trunc);
}

static int t23_ptz_goto_hw(double pan, double tilt, char *out, size_t cap, int *trunc) {
    if (!isfinite(pan) || !isfinite(tilt)) return -1;
    if (pan < -1.0) pan = -1.0; else if (pan > 1.0) pan = 1.0;
    if (tilt < -1.0) tilt = -1.0; else if (tilt > 1.0) tilt = 1.0;
    if (cfg_pan_invert) pan = -pan;
    if (cfg_tilt_invert) tilt = -tilt;
    int tx = (int)lround((pan + 1.0) * 0.5 * (double)T23_MOTOR_H_MAX_STEP);
    /* tilt=+1.0 -> y=0 (UP), tilt=-1.0 -> y=1800 (DOWN) */
    int ty = (int)lround((1.0 - tilt) * 0.5 * (double)T23_MOTOR_V_MAX_STEP);
    if (tx < 0) tx = 0; else if (tx > T23_MOTOR_H_MAX_STEP) tx = T23_MOTOR_H_MAX_STEP;
    if (ty < 0) ty = 0; else if (ty > T23_MOTOR_V_MAX_STEP) ty = T23_MOTOR_V_MAX_STEP;
    char xs[16], ys[16];
    snprintf(xs, sizeof xs, "%d", tx);
    snprintf(ys, sizeof ys, "%d", ty);
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    char *argv[] = { (char *)bin, "goto", xs, ys, NULL };
    ptz_deadline = 0;
    return t23_exec_capture_ex(argv, out, cap, trunc);
}

static int t23_ptz_relative_hw(double dpan, double dtilt, char *out, size_t cap, int *trunc) {
    if (!isfinite(dpan) || !isfinite(dtilt)) return -1;
    if (dpan < -2.0) dpan = -2.0; else if (dpan > 2.0) dpan = 2.0;
    if (dtilt < -2.0) dtilt = -2.0; else if (dtilt > 2.0) dtilt = 2.0;
    if (cfg_pan_invert) dpan = -dpan;
    if (cfg_tilt_invert) dtilt = -dtilt;
    int dx = (int)lround(dpan * 0.5 * (double)T23_MOTOR_H_MAX_STEP);
    /* dtilt > 0 (UP) decreases y toward 0 */
    int dy = (int)lround(-dtilt * 0.5 * (double)T23_MOTOR_V_MAX_STEP);
    char xs[16], ys[16];
    snprintf(xs, sizeof xs, "%d", dx);
    snprintf(ys, sizeof ys, "%d", dy);
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    char *argv[] = { (char *)bin, "move", xs, ys, NULL };
    ptz_deadline = 0;
    return t23_exec_capture_ex(argv, out, cap, trunc);
}

static int t23_ptz_continuous_hw(double vx, double vy, long timeout_ms, char *out, size_t cap, int *trunc) {
    if (!isfinite(vx)) vx = 0.0;
    if (!isfinite(vy)) vy = 0.0;
    if (fabs(vx) < 0.01 && fabs(vy) < 0.01) {
        return t23_ptz_stop_hw(out, cap, trunc);
    }
    const char *dir = "stop";
    double sp = 0.6;
    if (fabs(vx) >= fabs(vy)) {
        int pos = (vx > 0.0) ^ (cfg_pan_invert != 0);
        dir = pos ? "right" : "left";
        sp = fabs(vx);
    } else {
        int pos = (vy > 0.0) ^ (cfg_tilt_invert != 0);
        dir = pos ? "up" : "down";
        sp = fabs(vy);
    }
    if (sp > 1.0) sp = 1.0;
    int spd_i = (int)(sp * 9.0 + 1.0);
    if (spd_i < 1) spd_i = 1;
    if (spd_i > 10) spd_i = 10;
    char spd_buf[8];
    snprintf(spd_buf, sizeof spd_buf, "%d", spd_i);
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    char *argv[] = { (char *)bin, "dir", (char *)dir, spd_buf, NULL };
    int rc = t23_exec_capture_ex(argv, out, cap, trunc);
    if (rc == 0) {
        ptz_deadline = now_ms() + (timeout_ms > 0 ? timeout_ms : PTZ_TIMEOUT_MS);
    }
    return rc;
}

static void t23_handle_ptz_post(int fd, const char *body) {
    if (in_setup()) {
        json_err(fd, 403, "PTZ controls disabled while open setup hotspot is active");
        return;
    }
    char act[32] = "", x[16] = "0", y[16] = "0", dir[16] = "", spd[16] = "8", idx[16] = "", out[1024] = "";
    int trunc = 0;
    if (form_get(body, "action", act, sizeof act) != 1) {
        json_err(fd, 400, "missing action (dir|move|goto|stop|home|set-home|calibrate|privacy|status|preset-list|preset-go|preset-set|preset-del)");
        return;
    }
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    int rc = -1;
    if (!strcmp(act, "status") || !strcmp(act, "stop") || !strcmp(act, "home") ||
        !strcmp(act, "set-home") || !strcmp(act, "calibrate") || !strcmp(act, "privacy") ||
        !strcmp(act, "preset-list")) {
        char *argv[] = { (char *)bin, act, NULL };
        if (!strcmp(act, "stop") || !strcmp(act, "home") || !strcmp(act, "calibrate") || !strcmp(act, "privacy"))
            ptz_deadline = 0;
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    } else if (!strcmp(act, "dir")) {
        if (form_get(body, "dir", dir, sizeof dir) != 1 ||
            (strcmp(dir, "up") && strcmp(dir, "down") && strcmp(dir, "left") && strcmp(dir, "right") && strcmp(dir, "stop"))) {
            json_err(fd, 400, "invalid dir (up|down|left|right|stop)");
            return;
        }
        int sr = form_get(body, "speed", spd, sizeof spd);
        if (sr < 0 || (sr == 1 && !t23_is_signed_int_str(spd, 1, 10))) {
            json_err(fd, 400, "invalid speed (1..10)");
            return;
        }
        char *argv[] = { (char *)bin, "dir", dir, spd, NULL };
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        if (rc == 0) ptz_deadline = !strcmp(dir, "stop") ? 0 : (now_ms() + PTZ_TIMEOUT_MS);
    } else if (!strcmp(act, "move")) {
        if (form_get(body, "x", x, sizeof x) < 0 || form_get(body, "y", y, sizeof y) < 0 ||
            !t23_is_signed_int_str(x, -T23_MOTOR_H_MAX_STEP, T23_MOTOR_H_MAX_STEP) ||
            !t23_is_signed_int_str(y, -T23_MOTOR_V_MAX_STEP, T23_MOTOR_V_MAX_STEP)) {
            json_err(fd, 400, "invalid move x/y deltas");
            return;
        }
        ptz_deadline = 0;
        char *argv[] = { (char *)bin, "move", x, y, NULL };
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    } else if (!strcmp(act, "goto")) {
        if (form_get(body, "x", x, sizeof x) < 0 || form_get(body, "y", y, sizeof y) < 0 ||
            !t23_is_signed_int_str(x, 0, T23_MOTOR_H_MAX_STEP) ||
            !t23_is_signed_int_str(y, 0, T23_MOTOR_V_MAX_STEP)) {
            json_err(fd, 400, "invalid goto x/y coordinates (0..max)");
            return;
        }
        ptz_deadline = 0;
        char *argv[] = { (char *)bin, "goto", x, y, NULL };
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    } else if (!strcmp(act, "preset-go") || !strcmp(act, "preset-set") || !strcmp(act, "preset-del")) {
        if (form_get(body, "index", idx, sizeof idx) != 1 || !t23_is_signed_int_str(idx, 1, 8)) {
            json_err(fd, 400, "invalid preset index (1..8)");
            return;
        }
        if (!strcmp(act, "preset-go")) ptz_deadline = 0;
        char *argv[] = { (char *)bin, act, idx, NULL };
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    } else {
        json_err(fd, 400, "unsupported ptz action");
        return;
    }
    if (rc == 0 && t23_is_complete_json_obj(out, trunc)) http_send(fd, 200, "application/json", NULL, out, strlen(out));
    else json_err(fd, 500, "t23-ptz failed");
}

/* Bridge Web UI & cctv-fusslink /api/ptz (up|down|left|right|diagonals|stop|home|set_home|abs|rel) onto TMI8150B */
static void t23_handle_web_ptz_post(int fd, const char *body) {
    if (in_setup()) {
        json_err(fd, 403, "PTZ controls disabled while open setup hotspot is active");
        return;
    }
    char m[24] = "", sp_s[16] = "", to_s[16] = "", pan_s[24] = "", tilt_s[24] = "", out[1024] = "";
    int mr = form_get(body, "move", m, sizeof m);
    if (mr < 0 || !m[0]) {
        json_err(fd, 400, "missing or invalid move");
        return;
    }
    int spr = form_get(body, "speed", sp_s, sizeof sp_s);
    if (spr < 0) {
        json_err(fd, 400, "invalid speed");
        return;
    }
    double sp = (spr == 1) ? atof(sp_s) : 0.6;
    if (!(sp > 0.0 && sp <= 1.0)) sp = 0.6;

    long timeout_ms = 0;
    int tor = form_get(body, "timeout_ms", to_s, sizeof to_s);
    if (tor < 0) {
        json_err(fd, 400, "invalid timeout_ms");
        return;
    }
    if (tor == 1) {
        if (!t23_is_signed_int_str(to_s, 300, 10000)) {
            json_err(fd, 400, "timeout_ms must be 300..10000");
            return;
        }
        timeout_ms = atol(to_s);
    }

    int trunc = 0, rc = -1;
    if (!strcmp(m, "left")) {
        rc = t23_ptz_continuous_hw(-sp, 0.0, timeout_ms, out, sizeof out, &trunc);
    } else if (!strcmp(m, "right")) {
        rc = t23_ptz_continuous_hw(sp, 0.0, timeout_ms, out, sizeof out, &trunc);
    } else if (!strcmp(m, "up")) {
        rc = t23_ptz_continuous_hw(0.0, sp, timeout_ms, out, sizeof out, &trunc);
    } else if (!strcmp(m, "down")) {
        rc = t23_ptz_continuous_hw(0.0, -sp, timeout_ms, out, sizeof out, &trunc);
    } else if (!strcmp(m, "up_left")) {
        rc = t23_ptz_relative_hw(-sp * 0.25, sp * 0.25, out, sizeof out, &trunc);
    } else if (!strcmp(m, "up_right")) {
        rc = t23_ptz_relative_hw(sp * 0.25, sp * 0.25, out, sizeof out, &trunc);
    } else if (!strcmp(m, "down_left")) {
        rc = t23_ptz_relative_hw(-sp * 0.25, -sp * 0.25, out, sizeof out, &trunc);
    } else if (!strcmp(m, "down_right")) {
        rc = t23_ptz_relative_hw(sp * 0.25, -sp * 0.25, out, sizeof out, &trunc);
    } else if (!strcmp(m, "stop")) {
        rc = t23_ptz_stop_hw(out, sizeof out, &trunc);
    } else if (!strcmp(m, "set_home")) {
        axis_read(&g_pan);
        axis_read(&g_tilt);
        home_pos[0] = axis_norm(&g_pan);
        home_pos[1] = axis_norm(&g_tilt);
        char hb[48];
        snprintf(hb, sizeof hb, "%.4f,%.4f", home_pos[0], home_pos[1]);
        conf_persist("home", hb);
        persist_sync();
        const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
        char *argv[] = { (char *)bin, "set-home", NULL };
        rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    } else if (!strcmp(m, "home")) {
        char hb[48] = "";
        if (conf_get_str("home", hb, sizeof hb) && hb[0]) {
            rc = t23_ptz_goto_hw(home_pos[0], home_pos[1], out, sizeof out, &trunc);
        } else {
            const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
            char *argv[] = { (char *)bin, "home", NULL };
            ptz_deadline = 0;
            rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
        }
    } else if (!strcmp(m, "abs")) {
        int pr = form_get(body, "pan", pan_s, sizeof pan_s);
        int tr = form_get(body, "tilt", tilt_s, sizeof tilt_s);
        if (pr < 0 || tr < 0) {
            json_err(fd, 400, "invalid pan/tilt encoding");
            return;
        }
        char *ep = NULL, *et = NULL;
        double pan = (pr == 1) ? strtod(pan_s, &ep) : 0.0;
        double tilt = (tr == 1) ? strtod(tilt_s, &et) : 0.0;
        if ((pr == 1 && (ep == pan_s || *ep != '\0')) ||
            (tr == 1 && (et == tilt_s || *et != '\0')) ||
            !(pan >= -1.0 && pan <= 1.0) || !(tilt >= -1.0 && tilt <= 1.0)) {
            json_err(fd, 400, "pan/tilt must be finite numbers in -1.0..1.0");
            return;
        }
        rc = t23_ptz_goto_hw(pan, tilt, out, sizeof out, &trunc);
    } else if (!strcmp(m, "rel")) {
        /* Support both dx/dy (upstream & cctv-fusslink) and pan/tilt aliases */
        int pr = form_get(body, "dx", pan_s, sizeof pan_s);
        if (pr == 0) pr = form_get(body, "pan", pan_s, sizeof pan_s);
        int tr = form_get(body, "dy", tilt_s, sizeof tilt_s);
        if (tr == 0) tr = form_get(body, "tilt", tilt_s, sizeof tilt_s);
        if (pr < 0 || tr < 0) {
            json_err(fd, 400, "invalid dx/dy encoding");
            return;
        }
        char *ep = NULL, *et = NULL;
        double dpan = (pr == 1) ? strtod(pan_s, &ep) : 0.0;
        double dtilt = (tr == 1) ? strtod(tilt_s, &et) : 0.0;
        if ((pr == 1 && (ep == pan_s || *ep != '\0')) ||
            (tr == 1 && (et == tilt_s || *et != '\0')) ||
            !(dpan >= -2.0 && dpan <= 2.0) || !(dtilt >= -2.0 && dtilt <= 2.0)) {
            json_err(fd, 400, "relative dx/dy must be finite numbers in -2.0..2.0");
            return;
        }
        rc = t23_ptz_relative_hw(dpan, dtilt, out, sizeof out, &trunc);
    } else {
        json_err(fd, 400, "unsupported move (up|down|left|right|up_left|up_right|down_left|down_right|stop|home|set_home|abs|rel)");
        return;
    }

    if (rc == 0 && t23_is_complete_json_obj(out, trunc)) {
        axis_read(&g_pan);
        axis_read(&g_tilt);
        char resp[256];
        snprintf(resp, sizeof resp,
                 "{\"ok\":true,\"move\":\"%s\",\"pan\":%.3f,\"tilt\":%.3f,\"moving\":%s}",
                 m, axis_norm(&g_pan), axis_norm(&g_tilt), g_pan.moving ? "true" : "false");
        http_send(fd, 200, "application/json", NULL, resp, strlen(resp));
    } else {
        json_err(fd, 500, "PTZ command failed");
    }
}

static ms_t t23_last_cal_ms;

static void t23_handle_ptz_calibrate_post(int fd, const char *body) {
    if (in_setup()) {
        json_err(fd, 403, "PTZ calibration disabled while open setup hotspot is active");
        return;
    }
    char act[16] = "start", out[1024] = "";
    int ar = form_get(body, "action", act, sizeof act);
    if (ar == 0) snprintf(act, sizeof act, "start");
    if (ar < 0 || (strcmp(act, "start") && strcmp(act, "abort"))) {
        json_err(fd, 400, "action: start (default) or abort");
        return;
    }
    int is_abort = !strcmp(act, "abort");
    ms_t now = now_ms();
    if (!is_abort && t23_last_cal_ms > 0 && (now - t23_last_cal_ms) < 60000L) {
        json_err(fd, 429, "PTZ calibration cooldown active (wait 60 s between homing runs)");
        return;
    }
    const char *bin = t23_bin_path("T23_PTZ_BIN", "/usr/sbin/t23-ptz");
    int trunc = 0;
    char *argv[] = { (char *)bin, is_abort ? "stop" : "calibrate", NULL };
    ptz_deadline = 0;
    int rc = t23_exec_capture_ex(argv, out, sizeof out, &trunc);
    if (rc != 0) {
        cal_result = CAL_R_FAILED;
        snprintf(cal_msg, sizeof cal_msg, "TMI8150B homing failed");
        json_err(fd, 500, "TMI8150B homing failed");
        return;
    }
    if (!is_abort) {
        t23_last_cal_ms = now;
        cal_result = CAL_R_OK;
        utc_str(time(NULL), cal_at, sizeof cal_at);
        snprintf(cal_msg, sizeof cal_msg, "TMI8150B pan/tilt homing complete");
    } else {
        cal_result = CAL_R_ABORTED;
        snprintf(cal_msg, sizeof cal_msg, "Motor stopped");
    }
    const char *msg = is_abort
        ? "{\"ok\":true,\"msg\":\"Motor stopped\",\"ptz_cal\":{\"state\":\"aborted\"}}"
        : "{\"ok\":true,\"msg\":\"TMI8150B pan/tilt homing started\",\"ptz_cal\":{\"state\":\"ok\"}}";
    http_send(fd, 200, "application/json", NULL, msg, strlen(msg));
}

/* ---------------- Camera-Sensor QR Code Quick Setup & Reader ---------------- */
static void t23_handle_qr_status_get(int fd) {
    const char *sp = t23_bin_path("T23_QR_STATUS", "/run/t23/qr_status.json");
    char buf[2048] = "";
    FILE *f = fopen(sp, "r");
    if (f) {
        size_t n = fread(buf, 1, sizeof buf - 1, f);
        fclose(f);
        buf[n] = '\0';
        if (t23_is_complete_json_obj(buf, 0)) {
            http_send(fd, 200, "application/json", NULL, buf, strlen(buf));
            return;
        }
    }
    const char *idle = "{\"ok\":true,\"scanning\":false,\"mode\":\"idle\",\"frames\":0,"
                       "\"width\":0,\"height\":0,\"candidates\":0,\"luma\":0,\"last_err\":\"\","
                       "\"decoded\":false,\"decoded_count\":0,\"last_ssid\":\"\",\"last_text\":\"\",\"last_ts\":0}";
    http_send(fd, 200, "application/json", NULL, idle, strlen(idle));
}

static ms_t t23_qr_last_ms;

static void t23_qr_stop_proc(void) {
    const char *pf = t23_bin_path("T23_QR_PID", "/run/t23/qrsetup.pid");
    FILE *f = fopen(pf, "r");
    if (f) {
        long pid = 0;
        if (fscanf(f, "%ld", &pid) == 1 && pid > 1) {
            char cmdp[64], cmd[128] = "";
            snprintf(cmdp, sizeof cmdp, "/proc/%ld/cmdline", pid);
            FILE *cf = fopen(cmdp, "r");
            if (cf) {
                size_t n = fread(cmd, 1, sizeof cmd - 1, cf);
                fclose(cf);
                for (size_t i = 0; i < n; i++) if (cmd[i] == '\0') cmd[i] = ' ';
                if (strstr(cmd, "t23-qrsetup")) (void)kill((pid_t)pid, SIGTERM);
            }
        }
        fclose(f);
    }
    (void)unlink(t23_bin_path("T23_QR_REQ", "/run/t23/qr_scan.req"));
}

static void t23_handle_qr_post(int fd, const char *body) {
    char act[24] = "";
    if (form_get(body, "action", act, sizeof act) != 1) {
        json_err(fd, 400, "missing action (scan_wifi|read_any|stop)");
        return;
    }
    if (!strcmp(act, "stop")) {
        t23_qr_stop_proc();
        t23_qr_last_ms = 0;
        const char *m = "{\"ok\":true,\"scanning\":false,\"msg\":\"Camera QR scanner stopped\"}";
        http_send(fd, 200, "application/json", NULL, m, strlen(m));
        return;
    }
    if (strcmp(act, "scan_wifi") && strcmp(act, "read_any")) {
        json_err(fd, 400, "invalid action (scan_wifi|read_any|stop)");
        return;
    }
    if (!strcmp(act, "read_any") && in_setup()) {
        json_err(fd, 403, "general QR reader disabled while open setup hotspot is active");
        return;
    }
    ms_t now = now_ms();
    if (t23_qr_last_ms && now - t23_qr_last_ms < 800) {
        json_err(fd, 429, "QR scanner rate-limited; wait 1 second");
        return;
    }
    const char *qbin = t23_bin_path("T23_QRSETUP_BIN", "/usr/sbin/t23-qrsetup");
    if (access(qbin, X_OK) != 0) {
        json_err(fd, 503, "t23-qrsetup unavailable");
        return;
    }
    const char *qlock = t23_bin_path("T23_QR_LOCK", "/run/t23/qrsetup.lock");
    int lfd = open(qlock, O_RDONLY | O_CLOEXEC);
    if (lfd >= 0) {
        if (flock(lfd, LOCK_EX | LOCK_NB) != 0) {
            close(lfd);
            /* Stop any prior scan so switching between Read QR and Scan Wi-Fi QR always works cleanly */
            t23_qr_stop_proc();
            usleep(150000);
        } else {
            (void)flock(lfd, LOCK_UN);
            close(lfd);
        }
    }
    t23_qr_last_ms = now;
    if (!strcmp(act, "read_any")) {
        char *argv[] = { (char *)qbin, "--read-any", "--timeout", "180", NULL };
        t23_exec_async(argv);
    } else {
        char *argv[] = { (char *)qbin, "--force", "--timeout", "180", NULL };
        t23_exec_async(argv);
    }
    const char *m = !strcmp(act, "read_any")
        ? "{\"ok\":true,\"scanning\":true,\"mode\":\"reader\",\"msg\":\"Hold any QR code in front of the camera lens\"}"
        : "{\"ok\":true,\"scanning\":true,\"mode\":\"wifi_setup\",\"msg\":\"Hold a Wi-Fi QR code in front of the camera lens\"}";
    http_send(fd, 200, "application/json", NULL, m, strlen(m));
}

/* ---------------- Web UI / API Factory Reset ---------------- */
static void t23_handle_factory_reset_post(int fd, const char *body) {
    if (in_setup()) {
        json_err(fd, 403, "factory reset disabled while open setup hotspot is active");
        return;
    }
    char conf[16] = "";
    if (form_get(body, "confirm", conf, sizeof conf) != 1 || strcmp(conf, "1") != 0) {
        json_err(fd, 400, "confirm=1 is required to factory reset the camera");
        return;
    }
    logmsg("FACTORY RESET requested via Web UI/API: erasing all settings and rebooting into setup mode");
    factory_reset_begun = 1;
    factory_reset_at = now_ms() + 800;
    const char *m = "{\"ok\":true,\"factory_reset\":true,\"msg\":\"Erasing all settings and rebooting into Setup Mode (CCTV-Setup-T23)...\"}";
    http_send(fd, 200, "application/json", NULL, m, strlen(m));
}

#endif /* T23_ONVIF_EXT_H */

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_ptz.c - Clean-room GPL-2.0-or-later PTZ controller for Ingenic T23N Dual-Lens
 * (O-KAM QC6 / VP080S-JB7A2-XJG) using the TMI8150B I2C motor controller (/dev/key_gpio).
 *
 * Uses the exact 24-byte struct t23_motor_ioctl_req ABI verified by MIPS32 disassembly
 * of motor_iic.ko (motor_ioctl VA 0x23a0): opcode in byte 0 (req.cmd), speed in byte 1 (req.p1),
 * H/V step coordinates in level_x (+4), level_center (+8), vert_y (+12), vert_center (+16).
 * Zero shell execution; supports mock state file (T23_PTZ_MOCK) for ASan/QEMU testing.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#include "t23_dual_hw_map.h"

#define PRESET_MAX 8
#define PRESET_PATH_DEFAULT "/mnt/persist/cctv/ptz_presets.conf"
#define STATE_PATH_DEFAULT  "/run/t23/ptz_state.conf"
#define PTZ_LOCK_PATH       "/run/t23/ptz.lock"

static int ptz_lock_acquire(void) {
    if (getenv("T23_PTZ_MOCK")) return -1;
    int fd = open(PTZ_LOCK_PATH, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return -1;
    while (flock(fd, LOCK_EX) < 0) {
        if (errno != EINTR) {
            close(fd);
            return -1;
        }
    }
    return fd;
}

static int write_file_atomic(const char *path, const char *buf) {
    char tmp[320];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) return -1;
    int fd = mkstemp(tmp);
    if (fd < 0) return -1;
    (void)fchmod(fd, 0600);
    size_t len = strlen(buf), off = 0;
    while (off < len) {
        ssize_t w = write(fd, buf + off, len - off);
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

struct ptz_state {
    int x;
    int y;
    int h_max;
    int v_max;
    int h_mid;
    int v_mid;
    int privacy;
    int moving;
    int hw_present;
};

static int clamp_int(int v, int lo, int hi) {
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static int parse_int_strict(const char *s, int lo, int hi, int *out) {
    if (!s || !s[0]) return -1;
    errno = 0;
    char *end = NULL;
    long v = strtol(s, &end, 10);
    if (errno != 0 || end == s || *end != '\0') return -1;
    if (v < lo || v > hi) return -1;
    *out = (int)v;
    return 0;
}

static const char *state_path(void) {
    const char *p = getenv("T23_PTZ_MOCK");
    return (p && p[0]) ? p : STATE_PATH_DEFAULT;
}

static const char *preset_path(void) {
    const char *p = getenv("T23_PTZ_PRESETS");
    return (p && p[0]) ? p : PRESET_PATH_DEFAULT;
}

static int motor_ioctl_req(struct t23_motor_ioctl_req *req) {
    if (getenv("T23_PTZ_MOCK")) return 0;
    int fd = open(T23_DEV_MOTOR, O_RDWR | O_CLOEXEC);
    if (fd < 0) return -1;
    /* motor_ioctl() ignores the ioctl cmd number and dispatches on req->cmd (byte 0). */
    int rc = ioctl(fd, 0, req);
    close(fd);
    return rc;
}

static void state_sync_hw(struct ptz_state *st) {
    if (!st->hw_present || getenv("T23_PTZ_MOCK")) return;
    int y_lim = st->privacy ? T23_MOTOR_PRIVACY_V_MAX : st->v_max;
    struct t23_motor_ioctl_req req;
    memset(&req, 0, sizeof req);
    req.cmd = T23_MOTOR_CMD_GET_PRESIT;
    if (motor_ioctl_req(&req) == 0) {
        if (req.level_x >= 0 && req.level_x <= st->h_max)
            st->x = req.level_x;
        if (req.vert_y >= 0 && req.vert_y <= y_lim)
            st->y = req.vert_y;
    }
    memset(&req, 0, sizeof req);
    req.cmd = T23_MOTOR_CMD_GET_BUSY;
    if (motor_ioctl_req(&req) == 0) {
        st->moving = req.flag ? 1 : 0;
    }
}

static void state_load(struct ptz_state *st, int sync_hw) {
    st->h_max = T23_MOTOR_H_MAX_STEP;
    st->v_max = T23_MOTOR_V_MAX_STEP;
    st->h_mid = T23_MOTOR_H_MID_STEP;
    st->v_mid = T23_MOTOR_V_MID_STEP;
    st->x = st->h_mid;
    st->y = st->v_mid;
    st->privacy = 0;
    st->moving = 0;
    st->hw_present = (access(T23_DEV_MOTOR, F_OK) == 0);

    int raw_y = st->y;
    int had_file = 0;
    FILE *f = fopen(state_path(), "r");
    if (f) {
        char line[128];
        while (fgets(line, sizeof line, f)) {
            int val = 0;
            if (sscanf(line, "x=%d", &val) == 1) { st->x = clamp_int(val, 0, st->h_max); had_file = 1; }
            else if (sscanf(line, "y=%d", &val) == 1) { raw_y = val; had_file = 1; }
            else if (sscanf(line, "privacy=%d", &val) == 1) st->privacy = val ? 1 : 0;
        }
        fclose(f);
    }
    st->y = clamp_int(raw_y, 0, st->privacy ? T23_MOTOR_PRIVACY_V_MAX : st->v_max);
    if (sync_hw || had_file)
        state_sync_hw(st);
}

static int state_save(const struct ptz_state *st) {
    char buf[96];
    snprintf(buf, sizeof buf, "x=%d\ny=%d\nprivacy=%d\n", st->x, st->y, st->privacy);
    return write_file_atomic(state_path(), buf);
}

static void print_status_json(const struct ptz_state *st, const char *action) {
    double pan = (st->h_max > 0) ? ((2.0 * (double)st->x / (double)st->h_max) - 1.0) : 0.0;
    int y_clamped = clamp_int(st->y, 0, st->v_max);
    /* Verified QC6 physical axis: y=0 is full tilt UP (+1.0), y=v_max(1800) is full tilt DOWN (-1.0) */
    double tilt = (st->v_max > 0) ? (1.0 - (2.0 * (double)y_clamped / (double)st->v_max)) : 0.0;
    printf("{\"ok\":true,\"action\":\"%s\",\"controller\":\"TMI8150B@0x20\",\"dev\":\"%s\","
           "\"hw_present\":%s,\"moving\":%s,\"ptz_calibrated\":true,"
           "\"pan\":%.4f,\"tilt\":%.4f,"
           "\"x\":%d,\"y\":%d,\"h_max\":%d,\"v_max\":%d,\"h_mid\":%d,\"v_mid\":%d,\"privacy\":%s}\n",
           action, T23_DEV_MOTOR,
           st->hw_present ? "true" : "false",
           st->moving ? "true" : "false",
           pan, tilt,
           st->x, st->y, st->h_max, st->v_max, st->h_mid, st->v_mid,
           st->privacy ? "true" : "false");
}

static int motor_set_v_max(int vmax) {
    struct t23_motor_ioctl_req r;
    memset(&r, 0, sizeof r);
    r.cmd = T23_MOTOR_CMD_SET_V_MAX;
    r.vert_y = vmax;
    return motor_ioctl_req(&r);
}

static void motor_wait_idle_ms(int max_ms) {
    if (getenv("T23_PTZ_MOCK")) return;
    int waited = 0;
    while (waited < max_ms) {
        struct t23_motor_ioctl_req r;
        memset(&r, 0, sizeof r);
        r.cmd = T23_MOTOR_CMD_GET_BUSY;
        if (motor_ioctl_req(&r) != 0 || !r.flag) break;
        usleep(30000);
        waited += 30;
    }
}

static int motor_call_presit(int target_x, int target_y, uint8_t speed) {
    struct t23_motor_ioctl_req req;
    memset(&req, 0, sizeof req);
    req.cmd = T23_MOTOR_CMD_CALL_PRESIT;
    req.p1 = speed ? speed : T23_MOTOR_FAST_SPEED;
    req.level_x = target_x;
    req.vert_y = target_y;
    return motor_ioctl_req(&req);
}

/* Exit OEM privacy mode (V_max=2500) cleanly: move into 0..1800 first so kernel
 * doesn't truncate v_cur prematurely, wait briefly, then restore V_max=1800. */
static int motor_move_exiting_privacy(struct ptz_state *st, int tx, int ty, uint8_t speed) {
    if (!st->hw_present) return 0;
    int was_priv = st->privacy;
    if (motor_call_presit(tx, ty, speed) != 0) return -1;
    if (was_priv) {
        motor_wait_idle_ms(2500);
        (void)motor_set_v_max(st->v_max);
    }
    return 0;
}

/* Preset slots: 0 = custom Home, 1..8 = user presets. */
struct ptz_presets {
    int px[PRESET_MAX + 1];
    int py[PRESET_MAX + 1];
    int valid[PRESET_MAX + 1];
};

static void presets_load(struct ptz_presets *pr, const struct ptz_state *st) {
    memset(pr, 0, sizeof *pr);
    FILE *f = fopen(preset_path(), "r");
    if (!f) return;
    char line[128];
    while (fgets(line, sizeof line, f)) {
        int i = 0, x = 0, y = 0;
        if (sscanf(line, "%d %d %d", &i, &x, &y) == 3 && i >= 0 && i <= PRESET_MAX) {
            pr->px[i] = clamp_int(x, 0, st->h_max);
            pr->py[i] = clamp_int(y, 0, st->v_max);
            pr->valid[i] = 1;
        }
    }
    fclose(f);
}

static void ptz_persist_flash_sync(void) {
    if (getenv("T23_PTZ_MOCK") || getenv("T23_PTZ_PRESETS") || getenv("T23_PERSIST_DISABLE")) return;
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

static int presets_save(const struct ptz_presets *pr) {
    char buf[512];
    size_t off = 0;
    buf[0] = '\0';
    for (int i = 0; i <= PRESET_MAX; i++) {
        if (!pr->valid[i]) continue;
        int n = snprintf(buf + off, sizeof buf - off, "%d %d %d\n", i, pr->px[i], pr->py[i]);
        if (n <= 0 || off + (size_t)n >= sizeof buf) return -1;
        off += (size_t)n;
    }
    int rc = write_file_atomic(preset_path(), buf);
    if (rc == 0) ptz_persist_flash_sync();
    return rc;
}

static int preset_op(int idx, int mode, struct ptz_state *st) {
    /* mode: 0 = go, 1 = set, 2 = del
     * Returns: 0 = ok, 1 = slot unset (mode 0), -1 = bad idx / save err, -2 = motor ioctl err, -3 = state save err */
    if (idx < 0 || idx > PRESET_MAX) return -1;
    struct ptz_presets pr;
    presets_load(&pr, st);

    if (mode == 1) {
        pr.px[idx] = st->x;
        pr.py[idx] = st->y;
        pr.valid[idx] = 1;
        return presets_save(&pr);
    }
    if (mode == 2) {
        pr.valid[idx] = 0;
        return presets_save(&pr);
    }
    if (!pr.valid[idx]) return 1;
    if (st->hw_present && motor_move_exiting_privacy(st, pr.px[idx], pr.py[idx], T23_MOTOR_FAST_SPEED) != 0)
        return -2;
    st->x = pr.px[idx];
    st->y = pr.py[idx];
    st->privacy = 0;
    st->moving = 0;
    return (state_save(st) == 0) ? 0 : -3;
}

static void presets_print_json(const struct ptz_state *st) {
    struct ptz_presets pr;
    presets_load(&pr, st);
    fputs("{\"ok\":true,\"presets\":[", stdout);
    int first = 1;
    for (int i = 1; i <= PRESET_MAX; i++) {
        if (!pr.valid[i]) continue;
        double pan = (st->h_max > 0) ? ((2.0 * (double)pr.px[i] / (double)st->h_max) - 1.0) : 0.0;
        double tilt = (st->v_max > 0) ? (1.0 - (2.0 * (double)pr.py[i] / (double)st->v_max)) : 0.0;
        printf("%s{\"id\":%d,\"token\":\"preset%d\",\"name\":\"Preset %d\",\"pan\":%.4f,\"tilt\":%.4f,\"x\":%d,\"y\":%d}",
               first ? "" : ",", i, i, i, pan, tilt, pr.px[i], pr.py[i]);
        first = 0;
    }
    fputs("]}\n", stdout);
}

int main(int argc, char **argv) {
    int lfd = ptz_lock_acquire();
    struct ptz_state st;
    int is_init = (argc >= 2 && !strcmp(argv[1], "init"));
    state_load(&st, !is_init);

    if (argc < 2 || !strcmp(argv[1], "status")) {
        print_status_json(&st, "status");
        if (lfd >= 0) close(lfd);
        return 0;
    }

    const char *cmd = argv[1];
    if (!strcmp(cmd, "init")) {
        struct t23_motor_ioctl_req r;
        int irc = 0;
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_SET_H_MAX; r.level_x = st.h_max; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_SET_H_MID; r.level_center = st.h_mid; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_SET_V_MAX; r.vert_y = st.v_max; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_SET_V_MID; r.vert_center = st.v_mid; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        /* CMD 212 flag=0 -> kernel coordinate_turn_flag=1 (OEM QC6 default with Moto.soft=1) */
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_COORD_TURN; r.flag = T23_MOTOR_COORD_OEM; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        /* CMD 241 flag=0 -> full torque 0x7F (OEM default) */
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_TORQUE; r.flag = T23_MOTOR_TORQUE_FULL; if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        /* Seed kernel (h_cur, v_cur) to center/saved pos so manual pan/tilt works in all 4 dirs before homing */
        int init_y = clamp_int(st.y, 0, st.v_max);
        memset(&r, 0, sizeof r); r.cmd = T23_MOTOR_CMD_SET_CURR_POS; r.level_x = st.x; r.vert_y = init_y;
        if (st.hw_present && motor_ioctl_req(&r) != 0) irc = -1;
        if (irc != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor init ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        st.y = init_y;
        st.privacy = 0;
        (void)state_save(&st);
        print_status_json(&st, "init");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "dir") && argc >= 3) {
        const char *d = argv[2];
        int spd = (int)T23_MOTOR_DEFAULT_SPEED;
        if (argc >= 4 && parse_int_strict(argv[3], 1, 10, &spd) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid speed (1..10)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        struct t23_motor_ioctl_req r;
        memset(&r, 0, sizeof r);
        r.p1 = (uint8_t)spd;
        if (!strcmp(d, "up"))         r.cmd = T23_MOTOR_CMD_TILT_UP;
        else if (!strcmp(d, "down"))  r.cmd = T23_MOTOR_CMD_TILT_DOWN;
        else if (!strcmp(d, "left"))  r.cmd = T23_MOTOR_CMD_PAN_LEFT;
        else if (!strcmp(d, "right")) r.cmd = T23_MOTOR_CMD_PAN_RIGHT;
        else if (!strcmp(d, "stop"))  r.cmd = T23_MOTOR_CMD_STOP;
        else {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid dir (up|down|left|right|stop)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        if (st.privacy && r.cmd != T23_MOTOR_CMD_STOP && st.hw_present) {
            (void)motor_set_v_max(st.v_max);
            st.y = clamp_int(st.y, 0, st.v_max);
        }
        if (st.hw_present && motor_ioctl_req(&r) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor dir ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        if (r.cmd == T23_MOTOR_CMD_STOP) {
            st.moving = 0;
            state_sync_hw(&st);
        } else {
            st.privacy = 0;
            st.moving = 1;
        }
        (void)state_save(&st);
        print_status_json(&st, d);
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "move") && argc >= 4) {
        int dx = 0, dy = 0;
        if (parse_int_strict(argv[2], -T23_MOTOR_H_MAX_STEP, T23_MOTOR_H_MAX_STEP, &dx) != 0 ||
            parse_int_strict(argv[3], -T23_MOTOR_V_MAX_STEP, T23_MOTOR_V_MAX_STEP, &dy) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid move delta\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        int nx = clamp_int(st.x + dx, 0, st.h_max);
        int ny = clamp_int(clamp_int(st.y, 0, st.v_max) + dy, 0, st.v_max);
        if (motor_move_exiting_privacy(&st, nx, ny, T23_MOTOR_FAST_SPEED) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor move ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        st.x = nx;
        st.y = ny;
        st.privacy = 0;
        st.moving = 0;
        (void)state_save(&st);
        print_status_json(&st, "move");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "goto") && argc >= 4) {
        int tx = 0, ty = 0;
        if (parse_int_strict(argv[2], 0, st.h_max, &tx) != 0 ||
            parse_int_strict(argv[3], 0, st.v_max, &ty) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid goto coordinates\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        if (motor_move_exiting_privacy(&st, tx, ty, T23_MOTOR_FAST_SPEED) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor goto ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        st.x = tx;
        st.y = ty;
        st.privacy = 0;
        st.moving = 0;
        (void)state_save(&st);
        print_status_json(&st, "goto");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "stop")) {
        struct t23_motor_ioctl_req r;
        memset(&r, 0, sizeof r);
        r.cmd = T23_MOTOR_CMD_STOP;
        if (st.hw_present && motor_ioctl_req(&r) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor stop ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        st.moving = 0;
        state_sync_hw(&st);
        (void)state_save(&st);
        print_status_json(&st, "stop");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "set-home")) {
        if (preset_op(0, 1, &st) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"failed to save home preset\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        print_status_json(&st, "set-home");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "home") || !strcmp(cmd, "calibrate")) {
        int force_cal = !strcmp(cmd, "calibrate");
        if (!force_cal) {
            int prc = preset_op(0, 0, &st);
            if (prc == 0 || prc == -3) {
                print_status_json(&st, "home");
                if (lfd >= 0) close(lfd);
                return 0;
            }
            if (prc < 0) {
                fprintf(stderr, "{\"ok\":false,\"error\":\"motor home preset ioctl failed\"}\n");
                if (lfd >= 0) close(lfd);
                return 1;
            }
            /* prc == 1: custom home slot 0 is unset; fall through to mechanical HOME_HV */
        }
        if (st.privacy && st.hw_present)
            (void)motor_set_v_max(st.v_max);
        struct t23_motor_ioctl_req r;
        memset(&r, 0, sizeof r);
        /* OEM CMD 25 (0x19 -> motor_center, state=12): full H+V mechanical calibration & center */
        r.cmd = T23_MOTOR_CMD_CALIBRATE_CTR;
        r.p1 = T23_MOTOR_FAST_SPEED;
        if (st.hw_present && motor_ioctl_req(&r) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"motor home ioctl failed\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        st.x = st.h_mid;
        st.y = st.v_mid;
        st.privacy = 0;
        st.moving = 0;
        (void)state_save(&st);
        print_status_json(&st, cmd);
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "privacy")) {
        /* OEM sequence (vp_project VA 0x41f244..0x41f274):
         * temporarily expand V_max to 1800+700=2500 and move to (H_mid=3150, 2500) at speed 10. */
        int priv_x = st.h_mid;
        int priv_y = T23_MOTOR_PRIVACY_V_MAX;
        if (st.hw_present) {
            if (motor_set_v_max(priv_y) != 0 ||
                motor_call_presit(priv_x, priv_y, T23_MOTOR_FAST_SPEED) != 0) {
                (void)motor_set_v_max(st.v_max);
                fprintf(stderr, "{\"ok\":false,\"error\":\"motor privacy ioctl failed\"}\n");
                if (lfd >= 0) close(lfd);
                return 1;
            }
        }
        st.x = priv_x;
        st.y = priv_y;
        st.privacy = 1;
        st.moving = 0;
        (void)state_save(&st);
        print_status_json(&st, "privacy");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "preset-list")) {
        presets_print_json(&st);
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "preset-set") && argc >= 3) {
        int idx = 0;
        if (parse_int_strict(argv[2], 1, PRESET_MAX, &idx) != 0 || preset_op(idx, 1, &st) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid preset index (1..8)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        print_status_json(&st, "preset-set");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "preset-go") && argc >= 3) {
        int idx = 0;
        if (parse_int_strict(argv[2], 1, PRESET_MAX, &idx) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid preset index (1..8)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        int prc = preset_op(idx, 0, &st);
        if (prc != 0 && prc != -3) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"%s\"}\n",
                    prc == 1 ? "preset not found" : "motor preset ioctl failed");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        print_status_json(&st, "preset-go");
        if (lfd >= 0) close(lfd);
        return 0;
    }
    if (!strcmp(cmd, "preset-del") && argc >= 3) {
        int idx = 0;
        if (parse_int_strict(argv[2], 1, PRESET_MAX, &idx) != 0 || preset_op(idx, 2, &st) != 0) {
            fprintf(stderr, "{\"ok\":false,\"error\":\"invalid preset index (1..8)\"}\n");
            if (lfd >= 0) close(lfd);
            return 1;
        }
        print_status_json(&st, "preset-del");
        if (lfd >= 0) close(lfd);
        return 0;
    }

    fprintf(stderr, "Usage: t23-ptz <status|init|dir up|down|left|right|stop [1..10]|move dx dy|goto x y|stop|set-home|home|calibrate|privacy|preset-list|preset-set 1..8|preset-go 1..8|preset-del 1..8>\n");
    if (lfd >= 0) close(lfd);
    return 2;
}

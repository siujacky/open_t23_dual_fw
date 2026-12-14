/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_wifi.c - Clean-room GPL-2.0-or-later Wi-Fi controller for AIC8800DC / AIC8800D80
 * on Ingenic T23N Dual-Lens (O-KAM QC6). Uses pure fork+execv (zero shell execution)
 * with wpa_supplicant/wpa_cli v2.12 (nl80211 STA + CCTV-Setup-XXXX open Setup AP).
 * Strictly disables AIC8800 BLE GATT provisioning (no lbh_server).
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

#define WPA_CONF_DEFAULT "/tmp/wpa_supplicant.conf"

static int valid_printable_field(const char *s, size_t min_len, size_t max_len) {
    if (!s) return 0;
    size_t n = strlen(s);
    if (n < min_len || n > max_len) return 0;
    for (size_t i = 0; i < n; i++) {
        unsigned char c = (unsigned char)s[i];
        if (c < 0x20 || c > 0x7E || c == '"' || c == '\\' || c == '\n' || c == '\r')
            return 0;
    }
    return 1;
}

static void json_print_escaped(const char *s) {
    putchar('"');
    if (s) {
        for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
            unsigned char c = *p;
            if (c == '"' || c == '\\') { putchar('\\'); putchar((int)c); }
            else if (c < 0x20u || c >= 0x7fu) printf("\\u%04x", (unsigned)c);
            else putchar((int)c);
        }
    }
    putchar('"');
}

static int write_conf_atomic(const char *path, const char *content) {
    char tmp[320];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) return -1;
    int fd = mkstemp(tmp);
    if (fd < 0) return -1;
    (void)fchmod(fd, 0600);
    FILE *f = fdopen(fd, "w");
    if (!f) { close(fd); (void)unlink(tmp); return -1; }
    int ok = (fputs(content, f) != EOF && fflush(f) == 0 && !ferror(f) && fsync(fileno(f)) == 0);
    if (fclose(f) != 0) ok = 0;
    if (!ok || rename(tmp, path) != 0) {
        (void)unlink(tmp);
        return -1;
    }
    return 0;
}

static int write_sta_conf(const char *path, const char *ssid, const char *psk) {
    if (!valid_printable_field(ssid, 1, 32)) {
        fprintf(stderr, "ERROR: invalid SSID (1..32 safe ASCII chars, no quotes/newlines)\n");
        return -1;
    }
    if (psk && psk[0] && !valid_printable_field(psk, 8, 63)) {
        fprintf(stderr, "ERROR: invalid WPA2 PSK (must be empty for open or 8..63 safe ASCII chars)\n");
        return -1;
    }
    char buf[512];
    int n;
    if (psk && psk[0]) {
        n = snprintf(buf, sizeof buf,
                     "ctrl_interface=/run/wpa_supplicant\nupdate_config=0\nap_scan=1\n\nnetwork={\n"
                     "    ssid=\"%s\"\n    psk=\"%s\"\n    key_mgmt=WPA-PSK\n}\n",
                     ssid, psk);
    } else {
        n = snprintf(buf, sizeof buf,
                     "ctrl_interface=/run/wpa_supplicant\nupdate_config=0\nap_scan=1\n\nnetwork={\n"
                     "    ssid=\"%s\"\n    key_mgmt=NONE\n}\n",
                     ssid);
    }
    if (n <= 0 || (size_t)n >= sizeof buf) return -1;
    return write_conf_atomic(path, buf);
}

static int write_ap_conf(const char *path, const char *ssid) {
    if (!valid_printable_field(ssid, 1, 32)) return -1;
    char buf[512];
    int n = snprintf(buf, sizeof buf,
                     "ctrl_interface=/run/wpa_supplicant\nap_scan=2\n\nnetwork={\n"
                     "    ssid=\"%s\"\n    mode=2\n    frequency=2437\n    key_mgmt=NONE\n}\n",
                     ssid);
    if (n <= 0 || (size_t)n >= sizeof buf) return -1;
    return write_conf_atomic(path, buf);
}

static int exec_no_shell(char *const argv[]) {
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        long maxfd = sysconf(_SC_OPEN_MAX);
        if (maxfd < 64 || maxfd > 4096) maxfd = 256;
        for (int fd = 3; fd < (int)maxfd; fd++) close(fd);
        execv(argv[0], argv);
        _exit(127);
    }
    int st = 0;
    pid_t w;
    do {
        w = waitpid(pid, &st, 0);
    } while (w < 0 && errno == EINTR);
    if (w < 0) return -1;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

static int exec_capture_stdout(char *const argv[], char *buf, size_t cap) {
    if (buf && cap > 0) buf[0] = '\0';
    int pfd[2];
    if (pipe(pfd) != 0) return -1;
    pid_t pid = fork();
    if (pid < 0) {
        close(pfd[0]);
        close(pfd[1]);
        return -1;
    }
    if (pid == 0) {
        close(pfd[0]);
        dup2(pfd[1], STDOUT_FILENO);
        close(pfd[1]);
        long maxfd = sysconf(_SC_OPEN_MAX);
        if (maxfd < 64 || maxfd > 4096) maxfd = 256;
        for (int fd = 3; fd < (int)maxfd; fd++) close(fd);
        execv(argv[0], argv);
        _exit(127);
    }
    close(pfd[1]);
    size_t got = 0;
    char tmp[128];
    for (;;) {
        ssize_t n = read(pfd[0], tmp, sizeof tmp);
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (n == 0) break;
        if (buf && cap > 1 && got < cap - 1) {
            size_t take = (size_t)n;
            if (take > (cap - 1) - got) take = (cap - 1) - got;
            memcpy(buf + got, tmp, take);
            got += take;
            buf[got] = '\0';
        }
    }
    close(pfd[0]);
    int st = 0;
    pid_t w;
    do {
        w = waitpid(pid, &st, 0);
    } while (w < 0 && errno == EINTR);
    if (w < 0) return -1;
    return WIFEXITED(st) ? WEXITSTATUS(st) : -1;
}

int main(int argc, char **argv) {
    if (argc < 2 || !strcmp(argv[1], "status")) {
        int up = (access("/sys/class/net/wlan0", F_OK) == 0);
        printf("{\"ok\":true,\"driver\":\"aic8800_fdrv\",\"iface\":\"wlan0\",\"present\":%s,\"ble_disabled\":true}\n",
               up ? "true" : "false");
        return 0;
    }
    if (!strcmp(argv[1], "write-sta") && argc >= 4) {
        const char *conf = (argc >= 5) ? argv[4] : WPA_CONF_DEFAULT;
        if (write_sta_conf(conf, argv[2], argv[3]) != 0) return 1;
        fputs("{\"ok\":true,\"mode\":\"sta\",\"conf\":", stdout);
        json_print_escaped(conf);
        fputs("}\n", stdout);
        return 0;
    }
    if (!strcmp(argv[1], "write-ap") && argc >= 3) {
        const char *conf = (argc >= 4) ? argv[3] : WPA_CONF_DEFAULT;
        if (write_ap_conf(conf, argv[2]) != 0) return 1;
        fputs("{\"ok\":true,\"mode\":\"ap\",\"ssid\":", stdout);
        json_print_escaped(argv[2]);
        fputs(",\"conf\":", stdout);
        json_print_escaped(conf);
        fputs("}\n", stdout);
        return 0;
    }
    if (!strcmp(argv[1], "scan")) {
        char *a1[] = { "/usr/sbin/wpa_cli", "-p", "/run/wpa_supplicant", "-i", "wlan0", "scan", NULL };
        char *a2[] = { "/usr/sbin/wpa_cli", "-p", "/run/wpa_supplicant", "-i", "wlan0", "scan_results", NULL };
        char scan_out[64] = "";
        if (exec_capture_stdout(a1, scan_out, sizeof scan_out) != 0) return 1;
        if (strncmp(scan_out, "OK", 2) != 0 && strncmp(scan_out, "FAIL-BUSY", 9) != 0) return 1;
        sleep(1);
        return exec_no_shell(a2) == 0 ? 0 : 1;
    }
    fprintf(stderr, "Usage: t23-wifi <status|write-sta <ssid> <psk> [conf]|write-ap <ssid> [conf]|scan>\n");
    return 2;
}

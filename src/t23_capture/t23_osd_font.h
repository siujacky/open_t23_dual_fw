/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_osd_font.h - Clean-room 8x8 ASCII bitmap font, dynamic camera.conf
 * watermark/TZ loader, BGRA8888 renderer (for T23 hardware IPU IMP_OSD), and
 * cached NV12 Y-plane strip renderer (for Side-by-Side dual-lens video).
 *
 * Strictly zero shell calls, zero heap allocations per frame, ASan/UBSan clean.
 */
#ifndef T23_OSD_FONT_H
#define T23_OSD_FONT_H

#include <ctype.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <time.h>

#define T23_CAMERA_CONF_DEFAULT "/mnt/persist/cctv/camera.conf"

/*
 * Clean-room 8x8 monochrome bitmap font for ASCII 0x20..0x7E (MSB = leftmost pixel).
 * Each glyph is 8 rows of 8 bits, designed for crisp legibility at 1x (640x368)
 * and 2x (1280x720) with a 1px dark outline.
 */
static const uint8_t T23_FONT_8X8[95][8] = {
    {0x00,0x00,0x00,0x00,0x00,0x00,0x00,0x00}, /* 0x20 ' ' */
    {0x18,0x3C,0x3C,0x18,0x18,0x00,0x18,0x00}, /* 0x21 '!' */
    {0x36,0x36,0x12,0x00,0x00,0x00,0x00,0x00}, /* 0x22 '"' */
    {0x36,0x36,0x7F,0x36,0x7F,0x36,0x36,0x00}, /* 0x23 '#' */
    {0x0C,0x3E,0x03,0x1E,0x30,0x1F,0x0C,0x00}, /* 0x24 '$' */
    {0x63,0x66,0x0C,0x18,0x30,0x66,0x46,0x00}, /* 0x25 '%' */
    {0x1C,0x36,0x1C,0x6E,0x3B,0x33,0x6E,0x00}, /* 0x26 '&' */
    {0x18,0x18,0x0C,0x00,0x00,0x00,0x00,0x00}, /* 0x27 ''' */
    {0x0C,0x18,0x30,0x30,0x30,0x18,0x0C,0x00}, /* 0x28 '(' */
    {0x30,0x18,0x0C,0x0C,0x0C,0x18,0x30,0x00}, /* 0x29 ')' */
    {0x00,0x66,0x3C,0xFF,0x3C,0x66,0x00,0x00}, /* 0x2A '*' */
    {0x00,0x18,0x18,0x7E,0x18,0x18,0x00,0x00}, /* 0x2B '+' */
    {0x00,0x00,0x00,0x00,0x00,0x18,0x18,0x0C}, /* 0x2C ',' */
    {0x00,0x00,0x00,0x7E,0x00,0x00,0x00,0x00}, /* 0x2D '-' */
    {0x00,0x00,0x00,0x00,0x00,0x18,0x18,0x00}, /* 0x2E '.' */
    {0x06,0x0C,0x18,0x30,0x60,0x40,0x00,0x00}, /* 0x2F '/' */
    {0x3C,0x66,0x6E,0x76,0x66,0x66,0x3C,0x00}, /* 0x30 '0' */
    {0x18,0x38,0x18,0x18,0x18,0x18,0x7E,0x00}, /* 0x31 '1' */
    {0x3C,0x66,0x06,0x1C,0x30,0x60,0x7E,0x00}, /* 0x32 '2' */
    {0x3C,0x66,0x06,0x1C,0x06,0x66,0x3C,0x00}, /* 0x33 '3' */
    {0x0C,0x1C,0x3C,0x6C,0x7E,0x0C,0x0C,0x00}, /* 0x34 '4' */
    {0x7E,0x60,0x7C,0x06,0x06,0x66,0x3C,0x00}, /* 0x35 '5' */
    {0x3C,0x60,0x7C,0x66,0x66,0x66,0x3C,0x00}, /* 0x36 '6' */
    {0x7E,0x06,0x0C,0x18,0x30,0x30,0x30,0x00}, /* 0x37 '7' */
    {0x3C,0x66,0x66,0x3C,0x66,0x66,0x3C,0x00}, /* 0x38 '8' */
    {0x3C,0x66,0x66,0x3E,0x06,0x0C,0x38,0x00}, /* 0x39 '9' */
    {0x00,0x18,0x18,0x00,0x18,0x18,0x00,0x00}, /* 0x3A ':' */
    {0x00,0x18,0x18,0x00,0x18,0x18,0x0C,0x00}, /* 0x3B ';' */
    {0x0C,0x18,0x30,0x60,0x30,0x18,0x0C,0x00}, /* 0x3C '<' */
    {0x00,0x00,0x7E,0x00,0x7E,0x00,0x00,0x00}, /* 0x3D '=' */
    {0x30,0x18,0x0C,0x06,0x0C,0x18,0x30,0x00}, /* 0x3E '>' */
    {0x3C,0x66,0x06,0x1C,0x18,0x00,0x18,0x00}, /* 0x3F '?' */
    {0x3C,0x66,0x6E,0x6A,0x6E,0x60,0x3C,0x00}, /* 0x40 '@' */
    {0x18,0x3C,0x66,0x66,0x7E,0x66,0x66,0x00}, /* 0x41 'A' */
    {0x7C,0x66,0x66,0x7C,0x66,0x66,0x7C,0x00}, /* 0x42 'B' */
    {0x3C,0x66,0x60,0x60,0x60,0x66,0x3C,0x00}, /* 0x43 'C' */
    {0x78,0x6C,0x66,0x66,0x66,0x6C,0x78,0x00}, /* 0x44 'D' */
    {0x7E,0x60,0x60,0x7C,0x60,0x60,0x7E,0x00}, /* 0x45 'E' */
    {0x7E,0x60,0x60,0x7C,0x60,0x60,0x60,0x00}, /* 0x46 'F' */
    {0x3C,0x66,0x60,0x6E,0x66,0x66,0x3E,0x00}, /* 0x47 'G' */
    {0x66,0x66,0x66,0x7E,0x66,0x66,0x66,0x00}, /* 0x48 'H' */
    {0x3C,0x18,0x18,0x18,0x18,0x18,0x3C,0x00}, /* 0x49 'I' */
    {0x1E,0x0C,0x0C,0x0C,0x6C,0x6C,0x38,0x00}, /* 0x4A 'J' */
    {0x66,0x6C,0x78,0x70,0x78,0x6C,0x66,0x00}, /* 0x4B 'K' */
    {0x60,0x60,0x60,0x60,0x60,0x60,0x7E,0x00}, /* 0x4C 'L' */
    {0x63,0x77,0x7F,0x6B,0x63,0x63,0x63,0x00}, /* 0x4D 'M' */
    {0x66,0x76,0x7E,0x7E,0x6E,0x66,0x66,0x00}, /* 0x4E 'N' */
    {0x3C,0x66,0x66,0x66,0x66,0x66,0x3C,0x00}, /* 0x4F 'O' */
    {0x7C,0x66,0x66,0x7C,0x60,0x60,0x60,0x00}, /* 0x50 'P' */
    {0x3C,0x66,0x66,0x66,0x6A,0x6C,0x36,0x00}, /* 0x51 'Q' */
    {0x7C,0x66,0x66,0x7C,0x6C,0x66,0x66,0x00}, /* 0x52 'R' */
    {0x3C,0x66,0x60,0x3C,0x06,0x66,0x3C,0x00}, /* 0x53 'S' */
    {0x7E,0x18,0x18,0x18,0x18,0x18,0x18,0x00}, /* 0x54 'T' */
    {0x66,0x66,0x66,0x66,0x66,0x66,0x3C,0x00}, /* 0x55 'U' */
    {0x66,0x66,0x66,0x66,0x66,0x3C,0x18,0x00}, /* 0x56 'V' */
    {0x63,0x63,0x63,0x6B,0x7F,0x77,0x63,0x00}, /* 0x57 'W' */
    {0x66,0x66,0x3C,0x18,0x3C,0x66,0x66,0x00}, /* 0x58 'X' */
    {0x66,0x66,0x66,0x3C,0x18,0x18,0x18,0x00}, /* 0x59 'Y' */
    {0x7E,0x06,0x0C,0x18,0x30,0x60,0x7E,0x00}, /* 0x5A 'Z' */
    {0x3C,0x30,0x30,0x30,0x30,0x30,0x3C,0x00}, /* 0x5B '[' */
    {0x60,0x30,0x18,0x0C,0x06,0x02,0x00,0x00}, /* 0x5C '\' */
    {0x3C,0x0C,0x0C,0x0C,0x0C,0x0C,0x3C,0x00}, /* 0x5D ']' */
    {0x18,0x3C,0x66,0x00,0x00,0x00,0x00,0x00}, /* 0x5E '^' */
    {0x00,0x00,0x00,0x00,0x00,0x00,0x7E,0x00}, /* 0x5F '_' */
    {0x30,0x18,0x0C,0x00,0x00,0x00,0x00,0x00}, /* 0x60 '`' */
    {0x00,0x00,0x3C,0x06,0x3E,0x66,0x3E,0x00}, /* 0x61 'a' */
    {0x60,0x60,0x7C,0x66,0x66,0x66,0x7C,0x00}, /* 0x62 'b' */
    {0x00,0x00,0x3C,0x60,0x60,0x60,0x3C,0x00}, /* 0x63 'c' */
    {0x06,0x06,0x3E,0x66,0x66,0x66,0x3E,0x00}, /* 0x64 'd' */
    {0x00,0x00,0x3C,0x66,0x7E,0x60,0x3C,0x00}, /* 0x65 'e' */
    {0x1C,0x30,0x7C,0x30,0x30,0x30,0x30,0x00}, /* 0x66 'f' */
    {0x00,0x00,0x3E,0x66,0x66,0x3E,0x06,0x3C}, /* 0x67 'g' */
    {0x60,0x60,0x7C,0x66,0x66,0x66,0x66,0x00}, /* 0x68 'h' */
    {0x18,0x00,0x38,0x18,0x18,0x18,0x3C,0x00}, /* 0x69 'i' */
    {0x0C,0x00,0x1C,0x0C,0x0C,0x6C,0x38,0x00}, /* 0x6A 'j' */
    {0x60,0x60,0x66,0x6C,0x78,0x6C,0x66,0x00}, /* 0x6B 'k' */
    {0x38,0x18,0x18,0x18,0x18,0x18,0x3C,0x00}, /* 0x6C 'l' */
    {0x00,0x00,0x66,0x7F,0x6B,0x63,0x63,0x00}, /* 0x6D 'm' */
    {0x00,0x00,0x7C,0x66,0x66,0x66,0x66,0x00}, /* 0x6E 'n' */
    {0x00,0x00,0x3C,0x66,0x66,0x66,0x3C,0x00}, /* 0x6F 'o' */
    {0x00,0x00,0x7C,0x66,0x66,0x7C,0x60,0x60}, /* 0x70 'p' */
    {0x00,0x00,0x3E,0x66,0x66,0x3E,0x06,0x06}, /* 0x71 'q' */
    {0x00,0x00,0x6E,0x70,0x60,0x60,0x60,0x00}, /* 0x72 'r' */
    {0x00,0x00,0x3E,0x60,0x3C,0x06,0x7C,0x00}, /* 0x73 's' */
    {0x30,0x30,0x7C,0x30,0x30,0x36,0x1C,0x00}, /* 0x74 't' */
    {0x00,0x00,0x66,0x66,0x66,0x66,0x3E,0x00}, /* 0x75 'u' */
    {0x00,0x00,0x66,0x66,0x66,0x3C,0x18,0x00}, /* 0x76 'v' */
    {0x00,0x00,0x63,0x63,0x6B,0x7F,0x36,0x00}, /* 0x77 'w' */
    {0x00,0x00,0x66,0x3C,0x18,0x3C,0x66,0x00}, /* 0x78 'x' */
    {0x00,0x00,0x66,0x66,0x66,0x3E,0x06,0x3C}, /* 0x79 'y' */
    {0x00,0x00,0x7E,0x0C,0x18,0x30,0x7E,0x00}, /* 0x7A 'z' */
    {0x0E,0x18,0x18,0x70,0x18,0x18,0x0E,0x00}, /* 0x7B '{' */
    {0x18,0x18,0x18,0x18,0x18,0x18,0x18,0x00}, /* 0x7C '|' */
    {0x70,0x18,0x18,0x0E,0x18,0x18,0x70,0x00}, /* 0x7D '}' */
    {0x32,0x4C,0x00,0x00,0x00,0x00,0x00,0x00}, /* 0x7E '~' */
};

/* ---------------- Thread-safe POSIX TZ evaluator (zero setenv/environ mutation) ---------------- */
static int t23_is_leap_year(int y) {
    return (y % 4 == 0 && y % 100 != 0) || (y % 400 == 0);
}

static int t23_days_in_month(int y, int m) {
    static const int dm[12] = {31,28,31,30,31,30,31,31,30,31,30,31};
    if (m < 1 || m > 12) return 30;
    return (m == 2 && t23_is_leap_year(y)) ? 29 : dm[m - 1];
}

static int64_t t23_days_from_civil(int y, int m, int d) {
    y -= (m <= 2);
    int era = (y >= 0 ? y : y - 399) / 400;
    unsigned yoe = (unsigned)(y - era * 400);
    unsigned doy = (153u * (unsigned)(m + (m > 2 ? -3 : 9)) + 2u) / 5u + (unsigned)d - 1u;
    unsigned doe = yoe * 365u + yoe / 4u - yoe / 100u + doy;
    return (int64_t)era * 146097 + (int64_t)doe - 719468;
}

static int t23_tz_skip_name(const char **pp) {
    const char *p = *pp;
    if (*p == '<') {
        p++;
        while (*p && *p != '>') p++;
        if (*p != '>') return 0;
        p++;
        *pp = p;
        return 1;
    }
    const char *start = p;
    while (isalpha((unsigned char)*p)) p++;
    if (p - start < 3) return 0;
    *pp = p;
    return 1;
}

static int t23_tz_parse_uint_bounded(const char **pp, int max_val, int *out) {
    const char *p = *pp;
    if (!isdigit((unsigned char)*p)) return 0;
    int v = 0;
    while (isdigit((unsigned char)*p)) {
        int d = *p++ - '0';
        if (v > (max_val - d) / 10) return 0;
        v = v * 10 + d;
    }
    *out = v;
    *pp = p;
    return 1;
}

static int t23_tz_parse_hms(const char **pp, int32_t *out_sec, int allow_sign, int max_h) {
    const char *p = *pp;
    int sign = 1;
    if (allow_sign && (*p == '+' || *p == '-')) {
        if (*p == '-') sign = -1;
        p++;
    }
    int h = 0, m = 0, s = 0;
    if (!t23_tz_parse_uint_bounded(&p, max_h, &h)) return 0;
    if (*p == ':') {
        p++;
        if (!t23_tz_parse_uint_bounded(&p, 59, &m)) return 0;
        if (*p == ':') {
            p++;
            if (!t23_tz_parse_uint_bounded(&p, 59, &s)) return 0;
        }
    }
    *out_sec = sign * (h * 3600 + m * 60 + s);
    *pp = p;
    return 1;
}

static int t23_tz_parse_rule(const char **pp, int year, int64_t *out_local_sec) {
    const char *p = *pp;
    int64_t day_epoch = 0;
    if (*p == 'M') {
        p++;
        int mon = 0, week = 0, dow = 0;
        if (!t23_tz_parse_uint_bounded(&p, 12, &mon) || mon < 1) return 0;
        if (*p++ != '.' || !t23_tz_parse_uint_bounded(&p, 5, &week) || week < 1) return 0;
        if (*p++ != '.' || !t23_tz_parse_uint_bounded(&p, 6, &dow)) return 0;
        int64_t first_d = t23_days_from_civil(year, mon, 1);
        int first_dow = (int)(((first_d + 4) % 7 + 7) % 7); /* 1970-01-01 was Thu (4) */
        int day = 1 + ((dow - first_dow + 7) % 7) + (week - 1) * 7;
        int dim = t23_days_in_month(year, mon);
        if (day > dim) day -= 7;
        day_epoch = t23_days_from_civil(year, mon, day) * 86400LL;
    } else if (*p == 'J' || isdigit((unsigned char)*p)) {
        int jmode = (*p == 'J');
        if (jmode) p++;
        int n = 0;
        if (!t23_tz_parse_uint_bounded(&p, 365, &n)) return 0;
        if (jmode && n < 1) return 0;
        int doy = jmode ? (n - 1 + (t23_is_leap_year(year) && n > 59 ? 1 : 0)) : n;
        int max_doy = t23_is_leap_year(year) ? 365 : 364;
        if (doy < 0 || doy > max_doy) return 0;
        day_epoch = (t23_days_from_civil(year, 1, 1) + doy) * 86400LL;
    } else {
        return 0;
    }
    int32_t tod = 7200; /* default 02:00:00 */
    if (*p == '/') {
        p++;
        if (!t23_tz_parse_hms(&p, &tod, 1, 167)) return 0;
    }
    *out_local_sec = day_epoch + (int64_t)tod;
    *pp = p;
    return 1;
}

static void t23_localtime_posix_tz(time_t utc, const char *tz, struct tm *out) {
    memset(out, 0, sizeof *out);
    if (utc == (time_t)-1) utc = 0;
    int32_t off_sec = 0; /* POSIX offset: seconds WEST of UTC (local = utc - off_sec) */
    if (tz && tz[0]) {
        const char *p = tz;
        int32_t std_off = 0;
        if (t23_tz_skip_name(&p) && t23_tz_parse_hms(&p, &std_off, 1, 24)) {
            off_sec = std_off;
            if (*p && *p != ',' && t23_tz_skip_name(&p)) {
                int32_t dst_off = std_off - 3600;
                if (*p == '+' || *p == '-' || isdigit((unsigned char)*p)) {
                    (void)t23_tz_parse_hms(&p, &dst_off, 1, 24);
                }
                if (*p == ',') {
                    p++;
                    time_t std_local = (time_t)((int64_t)utc - (int64_t)std_off);
                    struct tm utm;
                    memset(&utm, 0, sizeof utm);
                    if (gmtime_r(&std_local, &utm) != NULL) {
                        int year = utm.tm_year + 1900;
                        int64_t start_loc = 0, end_loc = 0;
                        if (t23_tz_parse_rule(&p, year, &start_loc) && *p == ',') {
                            p++;
                            if (t23_tz_parse_rule(&p, year, &end_loc)) {
                                int64_t start_utc = start_loc + (int64_t)std_off;
                                int64_t end_utc = end_loc + (int64_t)dst_off;
                                int is_dst = (start_utc < end_utc)
                                    ? ((int64_t)utc >= start_utc && (int64_t)utc < end_utc)
                                    : ((int64_t)utc >= start_utc || (int64_t)utc < end_utc);
                                if (is_dst) off_sec = dst_off;
                            }
                        }
                    }
                }
            }
        }
    }
    time_t local_t = (time_t)((int64_t)utc - (int64_t)off_sec);
    if (gmtime_r(&local_t, out) == NULL) {
        time_t epoch = 0;
        (void)gmtime_r(&epoch, out);
    }
}

/* ---------------- Dynamic camera.conf watermark + timezone state ---------------- */
struct t23_osd_state {
    int enabled;            /* 1 = show watermark (default), 0 = hidden */
    int initialized;
    time_t conf_mtime_sec;
    long conf_mtime_nsec;
    ino_t conf_ino;
    off_t conf_size;
    int conf_present;
    time_t last_sec;
    uint64_t last_stat_ms;
    char name[36];
    char label[32];
    char tz[64];
    char text[96];
    int last_enabled;
    char last_text[96];
};

static const char *t23_osd_conf_path(void) {
    const char *cpath = getenv("T23_CAMERA_CONF_PATH");
    if (!cpath || !cpath[0]) cpath = getenv("T23_CAMERA_CONF");
    if (!cpath || !cpath[0]) cpath = T23_CAMERA_CONF_DEFAULT;
    return cpath;
}

static int t23_osd_load_conf(struct t23_osd_state *st, int expect_present) {
    const char *cpath = t23_osd_conf_path();

    FILE *f = fopen(cpath, "r");
    if (!f) {
        if (expect_present) return -1; /* Transient open error: preserve current config & retry next tick */
        st->enabled = 1;
        st->name[0] = '\0';
        st->label[0] = '\0';
        st->tz[0] = '\0';
        st->conf_present = 0;
        st->conf_mtime_sec = 0;
        st->conf_mtime_nsec = 0;
        st->conf_ino = 0;
        st->conf_size = 0;
        return 0;
    }

    struct stat fsb;
    if (fstat(fileno(f), &fsb) == 0) {
        st->conf_present = 1;
        st->conf_mtime_sec = fsb.st_mtim.tv_sec;
        st->conf_mtime_nsec = fsb.st_mtim.tv_nsec;
        st->conf_ino = fsb.st_ino;
        st->conf_size = fsb.st_size;
    } else {
        st->conf_present = -1;
    }

    st->enabled = 1;
    st->name[0] = '\0';
    st->label[0] = '\0';
    char new_tz[64] = "";

    char line[256];
    while (fgets(line, sizeof line, f)) {
        size_t raw_len = strlen(line);
        if (raw_len > 0 && line[raw_len - 1] != '\n') {
            int ch;
            while ((ch = fgetc(f)) != EOF && ch != '\n') {}
        }
        line[strcspn(line, "\r\n")] = '\0';
        char *p = line;
        while (*p == ' ' || *p == '\t') p++;
        if (*p == '\0' || *p == '#') continue;
        char *eq = strchr(p, '=');
        if (!eq) continue;
        *eq = '\0';
        char *k = p;
        char *v = eq + 1;
        /* trim trailing spaces on key and value */
        size_t kl = strlen(k);
        while (kl > 0 && (k[kl - 1] == ' ' || k[kl - 1] == '\t')) k[--kl] = '\0';
        while (*v == ' ' || *v == '\t') v++;
        size_t vl = strlen(v);
        while (vl > 0 && (v[vl - 1] == ' ' || v[vl - 1] == '\t')) v[--vl] = '\0';
        if (!strcmp(k, "watermark")) {
            st->enabled = (!strcasecmp(v, "1") || !strcasecmp(v, "true") || !strcasecmp(v, "on")) ? 1 : 0;
        } else if (!strcmp(k, "label")) {
            snprintf(st->label, sizeof st->label, "%.24s", v);
        } else if (!strcmp(k, "name")) {
            snprintf(st->name, sizeof st->name, "%.32s", v);
        } else if (!strcmp(k, "tz")) {
            snprintf(new_tz, sizeof new_tz, "%.63s", v);
        }
    }
    fclose(f);
    snprintf(st->tz, sizeof st->tz, "%s", new_tz);
    return 0;
}

/* Refresh watermark config & clock; returns 1 if rendered text or enabled flag changed. */
static int t23_osd_refresh(struct t23_osd_state *st, uint64_t now_ms) {
    int conf_reloaded = 0;
    if (!st->initialized) {
        memset(st, 0, sizeof *st);
        st->enabled = 1;
        st->last_enabled = -1;
        st->initialized = 1;
        st->conf_present = -1;
    }

    if ((now_ms - st->last_stat_ms) >= 1000u || st->last_stat_ms == 0u) {
        st->last_stat_ms = now_ms;
        const char *cpath = t23_osd_conf_path();
        struct stat sb;
        int present = (stat(cpath, &sb) == 0);
        if (present != st->conf_present ||
            (present && (sb.st_mtim.tv_sec != st->conf_mtime_sec ||
                         sb.st_mtim.tv_nsec != st->conf_mtime_nsec ||
                         sb.st_ino != st->conf_ino ||
                         sb.st_size != st->conf_size))) {
            if (t23_osd_load_conf(st, present) == 0) {
                conf_reloaded = 1;
            }
        }
    }

    time_t now_s = time(NULL);
    if (conf_reloaded || now_s != st->last_sec || st->text[0] == '\0') {
        st->last_sec = now_s;
        struct tm tm_buf;
        memset(&tm_buf, 0, sizeof tm_buf);
        t23_localtime_posix_tz(now_s, st->tz, &tm_buf);
        int yr = tm_buf.tm_year + 1900;
        if (yr < 1970) yr = 1970;
        if (yr > 9999) yr = 9999;
        const char *tag = st->label[0] ? st->label : (st->name[0] ? st->name : "open-t23-dual");
        snprintf(st->text, sizeof st->text, "%04d-%02d-%02d %02d:%02d:%02d  %.24s",
                 yr, tm_buf.tm_mon + 1, tm_buf.tm_mday,
                 tm_buf.tm_hour, tm_buf.tm_min, tm_buf.tm_sec, tag);
    }

    if (st->enabled != st->last_enabled || strcmp(st->text, st->last_text) != 0) {
        st->last_enabled = st->enabled;
        snprintf(st->last_text, sizeof st->last_text, "%s", st->text);
        return 1;
    }
    return 0;
}

/* Collapse UTF-8 non-ASCII sequences into a single '?' glyph so pill width stays compact. */
static size_t t23_osd_ascii_sanitize(const char *src, char *dst, size_t cap) {
    size_t o = 0;
    if (!src || !dst || cap == 0) return 0;
    for (const unsigned char *p = (const unsigned char *)src; *p && o + 1 < cap; p++) {
        unsigned char c = *p;
        if (c >= 0x20u && c <= 0x7Eu) {
            dst[o++] = (char)c;
        } else if ((c & 0xC0u) == 0x80u) {
            continue; /* UTF-8 continuation byte */
        } else {
            dst[o++] = '?';
        }
    }
    dst[o] = '\0';
    return o;
}

/* ---------------- BGRA8888 renderer (for T23 hardware IPU IMP_OSD) ---------------- */
static void t23_osd_render_bgra(uint32_t *buf, uint32_t w, uint32_t h,
                                const char *text, uint32_t scale) {
    if (!buf || w == 0u || h == 0u) return;
    memset(buf, 0, (size_t)w * h * sizeof(uint32_t));
    if (!text || !text[0]) return;
    if (scale < 1u) scale = 1u;

    char clean[96];
    size_t len = t23_osd_ascii_sanitize(text, clean, sizeof clean);
    uint32_t pad_x = 4u * scale;
    uint32_t pad_y = 2u * scale;
    uint32_t char_w = 8u * scale;
    uint32_t char_h = 8u * scale;
    uint32_t max_chars = (w > 2u * pad_x) ? ((w - 2u * pad_x) / char_w) : 0u;
    if (len > max_chars) len = max_chars;
    if (len == 0u) return;

    uint32_t box_w = (uint32_t)len * char_w + 2u * pad_x;
    uint32_t box_h = char_h + 2u * pad_y;
    if (box_w > w) box_w = w;
    if (box_h > h) box_h = h;
    uint32_t y_off = (h > box_h) ? ((h - box_h) / 2u) : 0u;

    /* Translucent dark backdrop pill (BGRA little-endian word = 0xAARRGGBB -> 0x90000000) */
    for (uint32_t y = y_off; y < y_off + box_h; y++) {
        uint32_t *row = buf + (size_t)y * w;
        for (uint32_t x = 0; x < box_w; x++)
            row[x] = 0x90000000u;
    }

    /* 1px opaque black shadow + crisp opaque white glyphs */
    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)clean[i];
        const uint8_t *g = (c >= 0x20u && c <= 0x7Eu) ? T23_FONT_8X8[c - 0x20u] : T23_FONT_8X8[0];
        uint32_t gx = pad_x + (uint32_t)i * char_w;
        uint32_t gy = y_off + pad_y;
        for (uint32_t row = 0; row < 8u; row++) {
            uint8_t bits = g[row];
            if (!bits) continue;
            for (uint32_t col = 0; col < 8u; col++) {
                if (!(bits & (0x80u >> col))) continue;
                /* drop shadow (+1,+1 scaled) */
                for (uint32_t sy = 0; sy < scale; sy++) {
                    uint32_t py = gy + row * scale + sy + 1u;
                    if (py >= h) continue;
                    for (uint32_t sx = 0; sx < scale; sx++) {
                        uint32_t px = gx + col * scale + sx + 1u;
                        if (px < w) buf[(size_t)py * w + px] = 0xFF000000u;
                    }
                }
            }
        }
        for (uint32_t row = 0; row < 8u; row++) {
            uint8_t bits = g[row];
            if (!bits) continue;
            for (uint32_t col = 0; col < 8u; col++) {
                if (!(bits & (0x80u >> col))) continue;
                for (uint32_t sy = 0; sy < scale; sy++) {
                    uint32_t py = gy + row * scale + sy;
                    if (py >= h) continue;
                    for (uint32_t sx = 0; sx < scale; sx++) {
                        uint32_t px = gx + col * scale + sx;
                        if (px < w) buf[(size_t)py * w + px] = 0xFFFFFFFFu;
                    }
                }
            }
        }
    }
}

/* ---------------- Cached NV12 Y-plane strip renderer (for Side-by-Side) ---------------- */
static void t23_osd_render_y_strip(uint8_t *strip, uint32_t w, uint32_t h,
                                   const char *text, uint32_t scale, int enabled) {
    if (!strip || w == 0u || h == 0u) return;
    /* Clear strip to TV-range black (Y=16) matching nv12_clear_canvas() */
    memset(strip, 16, (size_t)w * h);
    if (!enabled || !text || !text[0]) return;
    if (scale < 1u) scale = 1u;

    char clean[96];
    size_t len = t23_osd_ascii_sanitize(text, clean, sizeof clean);
    uint32_t pad_x = 4u * scale;
    uint32_t pad_y = 2u * scale;
    uint32_t char_w = 8u * scale;
    uint32_t char_h = 8u * scale;
    uint32_t max_chars = (w > 2u * pad_x) ? ((w - 2u * pad_x) / char_w) : 0u;
    if (len > max_chars) len = max_chars;
    if (len == 0u) return;

    uint32_t box_w = (uint32_t)len * char_w + 2u * pad_x;
    uint32_t box_h = char_h + 2u * pad_y;
    if (box_w > w) box_w = w;
    if (box_h > h) box_h = h;
    uint32_t y_off = (h > box_h) ? ((h - box_h) / 2u) : 0u;

    /* Subtle charcoal pill (Y=28) so watermark boundary is crisp even in dark letterbox */
    for (uint32_t y = y_off; y < y_off + box_h; y++)
        memset(strip + (size_t)y * w, 28, box_w);

    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)clean[i];
        const uint8_t *g = (c >= 0x20u && c <= 0x7Eu) ? T23_FONT_8X8[c - 0x20u] : T23_FONT_8X8[0];
        uint32_t gx = pad_x + (uint32_t)i * char_w;
        uint32_t gy = y_off + pad_y;
        for (uint32_t row = 0; row < 8u; row++) {
            uint8_t bits = g[row];
            if (!bits) continue;
            for (uint32_t col = 0; col < 8u; col++) {
                if (!(bits & (0x80u >> col))) continue;
                for (uint32_t sy = 0; sy < scale; sy++) {
                    uint32_t py = gy + row * scale + sy;
                    if (py >= h) continue;
                    for (uint32_t sx = 0; sx < scale; sx++) {
                        uint32_t px = gx + col * scale + sx;
                        if (px < w) strip[(size_t)py * w + px] = 240u;
                    }
                }
            }
        }
    }
}

static void t23_osd_blit_y_strip(uint8_t *nv12_y, uint32_t fw, uint32_t fh,
                                 uint32_t dst_x, uint32_t dst_y,
                                 const uint8_t *strip, uint32_t sw, uint32_t sh) {
    if (!nv12_y || !strip || dst_x >= fw || dst_y >= fh) return;
    uint32_t cw = (dst_x + sw <= fw) ? sw : (fw - dst_x);
    uint32_t ch = (dst_y + sh <= fh) ? sh : (fh - dst_y);
    for (uint32_t y = 0; y < ch; y++)
        memcpy(nv12_y + (size_t)(dst_y + y) * fw + dst_x, strip + (size_t)y * sw, cw);
}

/* ---------------- Exact Ingenic T23 SDK 1.3.0 / OpenIMP OSD ABI ---------------- */
#ifdef T23_WITH_OPENIMP
typedef int T23OsdRgnHandle;

#define T23_OSD_REG_PIC         7
#define T23_OSD_FMT_BGRA        17

typedef struct { int x; int y; } T23OsdPt;
typedef struct { T23OsdPt p0; T23OsdPt p1; } T23OsdRect;
typedef struct { T23OsdPt p0; } T23OsdLine;

typedef union {
    void *bitmapData;
    struct { uint32_t color, linewidth, linelength, rectlinelength; } lineRectData;
    struct { uint32_t color; } coverData;
    struct { void *pData; } picData;
} T23OsdRgnAttrData;

typedef struct {
    int type;
    T23OsdRect rect;
    T23OsdLine line;
    int fmt;
    T23OsdRgnAttrData data;
    uint8_t osdispdraw[72];
    uint8_t fontData[280];
    uint8_t mosaicAttr[28];
} T23OsdRgnAttr;

typedef struct {
    int show;
    T23OsdPt offPos;
    float scalex;
    float scaley;
    int gAlphaEn;
    int fgAlhpa;
    int bgAlhpa;
    int layer;
} T23OsdGrpRgnAttr;

typedef char t23_osd_rgn_size_chk[(sizeof(T23OsdRgnAttr) == 428) ? 1 : -1];
typedef char t23_osd_grp_size_chk[(sizeof(T23OsdGrpRgnAttr) == 36) ? 1 : -1];

extern int IMP_OSD_CreateGroup(int grpNum);
extern int IMP_OSD_DestroyGroup(int grpNum);
extern T23OsdRgnHandle IMP_OSD_CreateRgn(T23OsdRgnAttr *prAttr);
extern void IMP_OSD_DestroyRgn(T23OsdRgnHandle handle);
extern int IMP_OSD_RegisterRgn(T23OsdRgnHandle handle, int grpNum, T23OsdGrpRgnAttr *pgrAttr);
extern int IMP_OSD_UnRegisterRgn(T23OsdRgnHandle handle, int grpNum);
extern int IMP_OSD_UpdateRgnAttrData(T23OsdRgnHandle handle, T23OsdRgnAttrData *prAttrData);
extern int IMP_OSD_ShowRgn(T23OsdRgnHandle handle, int grpNum, int showFlag);
extern int IMP_OSD_Start(int grpNum);
extern int IMP_OSD_Stop(int grpNum);
#endif /* T23_WITH_OPENIMP */

#endif /* T23_OSD_FONT_H */

/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_persist.c - Clean-room GPL-2.0-or-later atomic A/B ping-pong SPI NOR
 * settings persistence engine for Ingenic T23N Dual-Lens (O-KAM QC6 / open-t23-dual).
 *
 * SAFETY & RELIABILITY INVARIANTS:
 *   - Uses ONLY the two verified 100%-erased 64 KiB tail regions inside /dev/mtd5:
 *       Slot A: mtd5 + 0x10000..0x1FFFF (abs 0x7D0000..0x7DFFFF, 2 x 32 KiB erase blocks)
 *       Slot B: mtd5 + 0x30000..0x3FFFF (abs 0x7F0000..0x7FFFFF, 2 x 32 KiB erase blocks)
 *   - NEVER reads-for-write, erases, or writes factory PCAM Copy A (0x00000..0x0FFFF) or
 *     factory PCAM Copy B (0x20000..0x2FFFF).
 *   - Power-fail-safe A/B ping-pong: always erases and writes the INACTIVE slot with
 *     seq = active_seq + 1, verifies full byte-for-byte read-back + IEEE CRC-32 before
 *     returning. Power cut at any point leaves the previous valid slot 100% intact.
 *   - Zero-wear skip-if-unchanged: deterministic lexicographical TLV serialization
 *     compares payload bytes against the active slot; identical saves perform 0 erases/writes.
 *   - Strictly zero shell execution (pure POSIX + Linux MTD ioctls).
 *   - Supports T23_PERSIST_DEV, T23_PERSIST_DIR, T23_PERSIST_LOCK for ASan/UBSan + QEMU tests.
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <mtd/mtd-user.h>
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

#define PERSIST_DEV_DEFAULT   "/dev/mtd5"
#define PERSIST_DIR_DEFAULT   "/mnt/persist/cctv"
#define PERSIST_LOCK_DEFAULT  "/run/t23/persist_flash.lock"
#define PERSIST_FR_FLAG       "/run/t23/factory_reset_in_progress"
#define MAX_FILES             64u
#define MAX_REL_PATH          63u

/* ---------------- Standard IEEE 802.3 CRC-32 (zlib compatible) ---------------- */
static uint32_t g_crc_tab[256];
static int g_crc_ready = 0;

static void crc32_init(void) {
    if (g_crc_ready) return;
    for (uint32_t i = 0; i < 256u; i++) {
        uint32_t v = i;
        for (int b = 0; b < 8; b++) {
            v = (v & 1u) ? ((v >> 1) ^ 0xEDB88320u) : (v >> 1);
        }
        g_crc_tab[i] = v;
    }
    g_crc_ready = 1;
}

static uint32_t crc32_calc(const uint8_t *buf, size_t len) {
    crc32_init();
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < len; i++) {
        c = g_crc_tab[(c ^ buf[i]) & 0xFFu] ^ (c >> 8);
    }
    return ~c;
}

static inline uint16_t rd_le16(const uint8_t *p) {
    return (uint16_t)((uint16_t)p[0] | ((uint16_t)p[1] << 8));
}

static inline uint32_t rd_le32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline void wr_le16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
}

static inline void wr_le32(uint8_t *p, uint32_t v) {
    p[0] = (uint8_t)(v & 0xFFu);
    p[1] = (uint8_t)((v >> 8) & 0xFFu);
    p[2] = (uint8_t)((v >> 16) & 0xFFu);
    p[3] = (uint8_t)((v >> 24) & 0xFFu);
}

static const char *cfg_dev_path(void) {
    const char *p = getenv("T23_PERSIST_DEV");
    return (p && p[0]) ? p : PERSIST_DEV_DEFAULT;
}

static const char *cfg_dir_path(void) {
    const char *p = getenv("T23_PERSIST_DIR");
    return (p && p[0]) ? p : PERSIST_DIR_DEFAULT;
}

static const char *cfg_lock_path(void) {
    const char *p = getenv("T23_PERSIST_LOCK");
    return (p && p[0]) ? p : PERSIST_LOCK_DEFAULT;
}

static int is_mock_env(void) {
    const char *p = getenv("T23_PERSIST_DEV");
    return (p && p[0]) ? 1 : 0;
}

/* ---------------- Strict Allowlist & File Permission Policy ---------------- */
static int safe_basename(const char *name) {
    if (!name || !name[0] || name[0] == '.') return 0;
    size_t len = strlen(name);
    if (len > 48u) return 0;
    for (size_t i = 0; i < len; i++) {
        unsigned char c = (unsigned char)name[i];
        if (!(isalnum(c) || c == '_' || c == '-' || c == '.')) return 0;
    }
    if (strstr(name, "..") != NULL) return 0;
    if (len >= 4u && (!strcmp(name + len - 4u, ".tmp") || !strcmp(name + len - 4u, ".new") || !strcmp(name + len - 4u, ".bad")))
        return 0;
    return 1;
}

static int allowed_rel_path(const char *rel, mode_t *out_mode) {
    if (!rel || !rel[0] || strlen(rel) > MAX_REL_PATH || rel[0] == '/' || strstr(rel, ".."))
        return 0;
    if (!strcmp(rel, "wpa.conf") || !strcmp(rel, "camera.conf") || !strcmp(rel, "fusslink.conf")) {
        if (out_mode) *out_mode = 0600;
        return 1;
    }
    if (!strcmp(rel, "ptz_presets.conf") || !strcmp(rel, "vf.conf") ||
        !strcmp(rel, "hw.conf") || !strcmp(rel, "wdt_resets")) {
        if (out_mode) *out_mode = 0644;
        return 1;
    }
    if (!strncmp(rel, "ssh/", 4u)) {
        const char *bn = rel + 4u;
        if (!strcmp(bn, "authorized_keys") || !strcmp(bn, "hostkey_ed25519")) {
            if (out_mode) *out_mode = 0600;
            return 1;
        }
        if (!strcmp(bn, "hostkey_ed25519.pub")) {
            if (out_mode) *out_mode = 0644;
            return 1;
        }
        return 0;
    }
    if (!strncmp(rel, "tls/", 4u)) {
        const char *bn = rel + 4u;
        if (strchr(bn, '/') || !safe_basename(bn)) return 0;
        size_t bl = strlen(bn);
        if (bl > 4u && !strcmp(bn + bl - 4u, ".key")) {
            if (out_mode) *out_mode = 0600;
            return 1;
        }
        if (bl > 4u && (!strcmp(bn + bl - 4u, ".crt") || !strcmp(bn + bl - 4u, ".pem"))) {
            if (out_mode) *out_mode = 0644;
            return 1;
        }
        return 0;
    }
    return 0;
}

/* ---------------- Safe Low-Level I/O & Locking ---------------- */
static int ioctl_retry(int fd, unsigned long req, void *arg) {
    int rc;
    do {
        rc = ioctl(fd, req, arg);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

static int pread_exact(int fd, uint8_t *buf, size_t len, off_t off) {
    size_t got = 0;
    while (got < len) {
        ssize_t n = pread(fd, buf + got, len - got, off + (off_t)got);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        got += (size_t)n;
    }
    return 0;
}

static int pwrite_exact(int fd, const uint8_t *buf, size_t len, off_t off) {
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = pwrite(fd, buf + sent, len - sent, off + (off_t)sent);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

static int persist_lock_acquire(void) {
    const char *lp = cfg_lock_path();
    int fd = open(lp, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0 && errno == ENOENT && !getenv("T23_PERSIST_LOCK")) {
        (void)mkdir("/run/t23", 0755);
        fd = open(lp, O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
    }
    if (fd < 0) return -1;
    while (flock(fd, LOCK_EX) < 0) {
        if (errno != EINTR) {
            close(fd);
            return -1;
        }
    }
    return fd;
}

static void persist_lock_release(int fd) {
    if (fd >= 0) {
        (void)flock(fd, LOCK_UN);
        close(fd);
    }
}

/* ---------------- Slot Parser & MTD Geometry Validation ---------------- */
struct slot_info {
    int valid;
    int blank;
    uint32_t seq;
    uint32_t payload_len;
    uint32_t payload_crc;
    uint8_t *raw; /* T23_PERSIST_SLOT_SIZE bytes */
};

static void slot_free(struct slot_info *si) {
    free(si->raw);
    memset(si, 0, sizeof *si);
}

static int slot_read(int fd, uint32_t slot_off, struct slot_info *out) {
    memset(out, 0, sizeof *out);
    if (slot_off != T23_PERSIST_SLOT_A_OFF && slot_off != T23_PERSIST_SLOT_B_OFF) return -1;
    out->raw = malloc(T23_PERSIST_SLOT_SIZE);
    if (!out->raw) return -1;
    if (pread_exact(fd, out->raw, T23_PERSIST_SLOT_SIZE, (off_t)slot_off) != 0) {
        slot_free(out);
        return -1;
    }
    int all_ff = 1;
    for (size_t i = 0; i < T23_PERSIST_SLOT_SIZE; i++) {
        if (out->raw[i] != 0xFFu) { all_ff = 0; break; }
    }
    out->blank = all_ff;
    if (all_ff) return 0;

    if (rd_le32(out->raw + 0) != T23_PERSIST_MAGIC) return 0;
    uint16_t ver = rd_le16(out->raw + 4);
    uint32_t seq = rd_le32(out->raw + 8);
    uint32_t plen = rd_le32(out->raw + 12);
    uint32_t pcrc = rd_le32(out->raw + 16);
    uint32_t hcrc = rd_le32(out->raw + 20);
    if (ver != T23_PERSIST_VERSION || seq == 0u || plen > T23_PERSIST_MAX_PAYLOAD) return 0;
    if (crc32_calc(out->raw, 20u) != hcrc) return 0;
    if (crc32_calc(out->raw + T23_PERSIST_HDR_SIZE, plen) != pcrc) return 0;

    out->valid = 1;
    out->seq = seq;
    out->payload_len = plen;
    out->payload_crc = pcrc;
    return 0;
}

static int pick_active_slot(const struct slot_info *a, const struct slot_info *b) {
    if (a->valid && !b->valid) return 0;
    if (!a->valid && b->valid) return 1;
    if (!a->valid && !b->valid) return -1;
    /* Wrap-safe monotonic comparison */
    return ((int32_t)(a->seq - b->seq) >= 0) ? 0 : 1;
}

static int check_mtd_geometry(int fd, int *out_is_mtd, uint32_t *out_erasesize) {
    struct mtd_info_user mi;
    memset(&mi, 0, sizeof mi);
    if (ioctl_retry(fd, MEMGETINFO, &mi) == 0 && mi.size > 0 && mi.erasesize > 0) {
        if (mi.size != T23_MTD5_PARAM_SIZE) {
            fprintf(stderr, "ERROR: mtd5 size 0x%x != expected 0x%x\n", mi.size, T23_MTD5_PARAM_SIZE);
            return -1;
        }
        if (mi.erasesize > T23_PERSIST_SLOT_SIZE ||
            (T23_PERSIST_SLOT_SIZE % mi.erasesize) != 0u ||
            (T23_PERSIST_SLOT_A_OFF % mi.erasesize) != 0u ||
            (T23_PERSIST_SLOT_B_OFF % mi.erasesize) != 0u) {
            fprintf(stderr, "ERROR: incompatible mtd5 erasesize 0x%x for 64 KiB A/B slots\n", mi.erasesize);
            return -1;
        }
        *out_is_mtd = 1;
        *out_erasesize = mi.erasesize;
        return 0;
    }
    if (!is_mock_env()) {
        fprintf(stderr, "ERROR: %s is not an MTD device (MEMGETINFO failed)\n", cfg_dev_path());
        return -1;
    }
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || (uint64_t)st.st_size != T23_MTD5_PARAM_SIZE) {
        fprintf(stderr, "ERROR: mock persist file must be regular file of %u bytes\n", T23_MTD5_PARAM_SIZE);
        return -1;
    }
    *out_is_mtd = 0;
    *out_erasesize = 32768u;
    return 0;
}

static int erase_slot_only(int fd, int is_mtd, uint32_t erasesize, uint32_t slot_off) {
    /* Hard safety guard: NEVER erase anything outside Slot A (0x10000) or Slot B (0x30000) */
    if (slot_off != T23_PERSIST_SLOT_A_OFF && slot_off != T23_PERSIST_SLOT_B_OFF) return -1;
    if (is_mtd) {
        for (uint32_t off = 0; off < T23_PERSIST_SLOT_SIZE; off += erasesize) {
            struct erase_info_user ei;
            ei.start = slot_off + off;
            ei.length = erasesize;
            if (ioctl_retry(fd, MEMERASE, &ei) != 0) {
                fprintf(stderr, "ERROR: MEMERASE failed @ 0x%x: %s\n", ei.start, strerror(errno));
                return -1;
            }
        }
        return 0;
    }
    uint8_t *ff = malloc(T23_PERSIST_SLOT_SIZE);
    if (!ff) return -1;
    memset(ff, 0xFF, T23_PERSIST_SLOT_SIZE);
    int rc = pwrite_exact(fd, ff, T23_PERSIST_SLOT_SIZE, (off_t)slot_off);
    free(ff);
    return rc;
}

static int write_slot_verified(int fd, int is_mtd, uint32_t erasesize, uint32_t slot_off,
                               uint32_t seq, const uint8_t *payload, uint32_t plen) {
    if (slot_off != T23_PERSIST_SLOT_A_OFF && slot_off != T23_PERSIST_SLOT_B_OFF) return -1;
    if (plen > T23_PERSIST_MAX_PAYLOAD || seq == 0u) return -1;

    uint32_t img_len = T23_PERSIST_HDR_SIZE + plen;
    uint8_t *img = malloc(img_len);
    uint8_t *rb = malloc(img_len);
    if (!img || !rb) {
        free(img);
        free(rb);
        return -1;
    }
    memset(img, 0, T23_PERSIST_HDR_SIZE);
    wr_le32(img + 0, T23_PERSIST_MAGIC);
    wr_le16(img + 4, (uint16_t)T23_PERSIST_VERSION);
    wr_le16(img + 6, 0u);
    wr_le32(img + 8, seq);
    wr_le32(img + 12, plen);
    wr_le32(img + 16, crc32_calc(payload, plen));
    wr_le32(img + 20, crc32_calc(img, 20u));
    if (plen > 0u) memcpy(img + T23_PERSIST_HDR_SIZE, payload, plen);

    sigset_t blk, old_sig;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    sigaddset(&blk, SIGHUP);
    sigaddset(&blk, SIGPIPE);
    int masked = (sigprocmask(SIG_BLOCK, &blk, &old_sig) == 0);

    int rc = -1;
    if (erase_slot_only(fd, is_mtd, erasesize, slot_off) != 0) goto out;
    if (pwrite_exact(fd, img, img_len, (off_t)slot_off) != 0) {
        fprintf(stderr, "ERROR: write failed @ 0x%x: %s\n", slot_off, strerror(errno));
        goto out;
    }
    (void)fsync(fd);
    if (pread_exact(fd, rb, img_len, (off_t)slot_off) != 0 || memcmp(img, rb, img_len) != 0) {
        fprintf(stderr, "ERROR: read-back verification failed @ 0x%x\n", slot_off);
        goto out;
    }
    rc = 0;

out:
    if (masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
    free(img);
    free(rb);
    return rc;
}

/* ---------------- Deterministic Directory Serializer (TLV) ---------------- */
struct file_ent {
    char rel[MAX_REL_PATH + 1];
    mode_t mode;
    uint8_t *data;
    uint32_t len;
};

static int cmp_file_ent(const void *a, const void *b) {
    const struct file_ent *ea = (const struct file_ent *)a;
    const struct file_ent *eb = (const struct file_ent *)b;
    return strcmp(ea->rel, eb->rel);
}

static void free_entries(struct file_ent *ents, size_t n) {
    for (size_t i = 0; i < n; i++) free(ents[i].data);
}

static int add_file_entry(const char *base_dir, const char *rel, struct file_ent *ents, size_t *n_ents) {
    if (*n_ents >= MAX_FILES) return 0;
    mode_t want_mode = 0644;
    if (!allowed_rel_path(rel, &want_mode)) return 0;

    char full[384];
    int n = snprintf(full, sizeof full, "%s/%s", base_dir, rel);
    if (n <= 0 || (size_t)n >= sizeof full) return 0;

    struct stat st;
    if (lstat(full, &st) != 0 || !S_ISREG(st.st_mode)) return 0;
    if (st.st_size <= 0 || (uint64_t)st.st_size > T23_PERSIST_MAX_PAYLOAD) return 0;

    int fd = open(full, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return 0;
    struct stat fst;
    if (fstat(fd, &fst) != 0 || !S_ISREG(fst.st_mode) || fst.st_size <= 0 ||
        (uint64_t)fst.st_size > T23_PERSIST_MAX_PAYLOAD) {
        close(fd);
        return 0;
    }
    uint32_t sz = (uint32_t)fst.st_size;
    uint8_t *buf = malloc(sz);
    if (!buf) {
        close(fd);
        return -1;
    }
    size_t got = 0;
    while (got < sz) {
        ssize_t r = read(fd, buf + got, sz - got);
        if (r < 0) {
            if (errno == EINTR) continue;
            free(buf);
            close(fd);
            return -1;
        }
        if (r == 0) break;
        got += (size_t)r;
    }
    close(fd);
    if (got != sz) {
        free(buf);
        return 0;
    }

    struct file_ent *e = &ents[*n_ents];
    snprintf(e->rel, sizeof e->rel, "%s", rel);
    e->mode = want_mode;
    e->data = buf;
    e->len = sz;
    (*n_ents)++;
    return 0;
}

static int collect_persist_dir(const char *base_dir, uint8_t **out_buf, uint32_t *out_len, size_t *out_files) {
    *out_buf = NULL;
    *out_len = 0;
    *out_files = 0;

    struct file_ent ents[MAX_FILES];
    memset(ents, 0, sizeof ents);
    size_t n = 0;

    static const char *TOP[] = {
        "camera.conf", "fusslink.conf", "hw.conf", "ptz_presets.conf",
        "vf.conf", "wdt_resets", "wpa.conf"
    };
    for (size_t i = 0; i < sizeof(TOP) / sizeof(TOP[0]); i++) {
        if (add_file_entry(base_dir, TOP[i], ents, &n) != 0) {
            free_entries(ents, n);
            return -1;
        }
    }

    static const char *SUBS[] = { "ssh", "tls" };
    for (size_t i = 0; i < sizeof(SUBS) / sizeof(SUBS[0]); i++) {
        char dpath[320];
        snprintf(dpath, sizeof dpath, "%s/%s", base_dir, SUBS[i]);
        DIR *dp = opendir(dpath);
        if (!dp) continue;
        struct dirent *de;
        while ((de = readdir(dp)) != NULL) {
            if (de->d_name[0] == '.') continue;
            char rel[MAX_REL_PATH + 1];
            int rn = snprintf(rel, sizeof rel, "%s/%s", SUBS[i], de->d_name);
            if (rn <= 0 || (size_t)rn >= sizeof rel) continue;
            if (add_file_entry(base_dir, rel, ents, &n) != 0) {
                closedir(dp);
                free_entries(ents, n);
                return -1;
            }
        }
        closedir(dp);
    }

    if (n == 0u) return 0;
    qsort(ents, n, sizeof ents[0], cmp_file_ent);

    size_t total = 0;
    for (size_t i = 0; i < n; i++) {
        size_t plen = strlen(ents[i].rel);
        size_t rec = 8u + plen + ents[i].len;
        if (total + rec > T23_PERSIST_MAX_PAYLOAD) {
            fprintf(stderr, "ERROR: persist payload exceeds 64 KiB slot budget (%zu > %u B)\n",
                    total + rec, T23_PERSIST_MAX_PAYLOAD);
            free_entries(ents, n);
            return -1;
        }
        total += rec;
    }

    uint8_t *buf = malloc(total);
    if (!buf) {
        free_entries(ents, n);
        return -1;
    }
    size_t off = 0;
    for (size_t i = 0; i < n; i++) {
        uint16_t plen = (uint16_t)strlen(ents[i].rel);
        wr_le16(buf + off + 0, plen);
        wr_le16(buf + off + 2, (uint16_t)ents[i].mode);
        wr_le32(buf + off + 4, ents[i].len);
        memcpy(buf + off + 8, ents[i].rel, plen);
        memcpy(buf + off + 8 + plen, ents[i].data, ents[i].len);
        off += 8u + plen + ents[i].len;
    }
    free_entries(ents, n);
    *out_buf = buf;
    *out_len = (uint32_t)total;
    *out_files = n;
    return 0;
}

static int write_file_atomic(const char *path, const uint8_t *data, size_t len, mode_t mode) {
    char tmp[420];
    int n = snprintf(tmp, sizeof tmp, "%s.tmp.XXXXXX", path);
    if (n <= 0 || (size_t)n >= sizeof tmp) return -1;
    int fd = mkstemp(tmp);
    if (fd < 0) return -1;
    (void)fchmod(fd, mode);
    size_t off = 0;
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
    int ok = (fsync(fd) == 0);
    if (close(fd) != 0) ok = 0;
    if (!ok || rename(tmp, path) != 0) {
        (void)unlink(tmp);
        return -1;
    }
    return 0;
}

static int extract_payload_to_dir(const char *base_dir, const uint8_t *payload, uint32_t plen, size_t *out_count) {
    *out_count = 0;
    (void)mkdir(base_dir, 0700);
    (void)chmod(base_dir, 0700);

    size_t off = 0;
    size_t count = 0;
    while (off < plen) {
        if (off + 8u > plen) return -1;
        uint16_t path_len = rd_le16(payload + off + 0);
        uint32_t data_len = rd_le32(payload + off + 4);
        off += 8u;
        if (path_len == 0u || path_len > MAX_REL_PATH || off + path_len > plen) return -1;
        char rel[MAX_REL_PATH + 1];
        memcpy(rel, payload + off, path_len);
        rel[path_len] = '\0';
        off += path_len;
        if (data_len > plen - off) return -1;
        const uint8_t *data = payload + off;
        off += data_len;

        mode_t want_mode = 0644;
        if (!allowed_rel_path(rel, &want_mode)) continue;

        const char *slash = strchr(rel, '/');
        if (slash) {
            char subdir[360];
            size_t dlen = (size_t)(slash - rel);
            int dn = snprintf(subdir, sizeof subdir, "%s/%.*s", base_dir, (int)dlen, rel);
            if (dn <= 0 || (size_t)dn >= sizeof subdir) continue;
            (void)mkdir(subdir, 0700);
            (void)chmod(subdir, 0700);
        }
        char dst[400];
        int fn = snprintf(dst, sizeof dst, "%s/%s", base_dir, rel);
        if (fn <= 0 || (size_t)fn >= sizeof dst) continue;
        if (write_file_atomic(dst, data, data_len, want_mode) != 0) return -1;
        count++;
    }
    *out_count = count;
    return 0;
}

/* ---------------- Commands ---------------- */
static int cmd_status(void) {
    int fd = open(cfg_dev_path(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        printf("{\"ok\":false,\"storage\":\"mtd5_ab\",\"error\":\"device unavailable\"}\n");
        return 1;
    }
    struct slot_info sa, sb;
    int ra = slot_read(fd, T23_PERSIST_SLOT_A_OFF, &sa);
    int rb = slot_read(fd, T23_PERSIST_SLOT_B_OFF, &sb);
    close(fd);
    if (ra != 0 || rb != 0) {
        slot_free(&sa);
        slot_free(&sb);
        printf("{\"ok\":false,\"storage\":\"mtd5_ab\",\"error\":\"read failed\"}\n");
        return 1;
    }
    int active = pick_active_slot(&sa, &sb);
    const char *act_str = (active == 0) ? "A" : (active == 1 ? "B" : "none");
    uint32_t act_seq = (active == 0) ? sa.seq : (active == 1 ? sb.seq : 0u);
    uint32_t act_bytes = (active == 0) ? sa.payload_len : (active == 1 ? sb.payload_len : 0u);

    printf("{\"ok\":true,\"storage\":\"mtd5_ab\",\"active_slot\":\"%s\",\"seq\":%u,"
           "\"payload_bytes\":%u,\"capacity_bytes\":%u,"
           "\"slot_a\":{\"valid\":%s,\"blank\":%s,\"seq\":%u,\"bytes\":%u},"
           "\"slot_b\":{\"valid\":%s,\"blank\":%s,\"seq\":%u,\"bytes\":%u}}\n",
           act_str, act_seq, act_bytes, T23_PERSIST_MAX_PAYLOAD,
           sa.valid ? "true" : "false", sa.blank ? "true" : "false", sa.seq, sa.payload_len,
           sb.valid ? "true" : "false", sb.blank ? "true" : "false", sb.seq, sb.payload_len);
    slot_free(&sa);
    slot_free(&sb);
    return 0;
}

static int cmd_load(void) {
    int lfd = persist_lock_acquire();
    int fd = open(cfg_dev_path(), O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        persist_lock_release(lfd);
        fprintf(stderr, "ERROR: cannot open %s: %s\n", cfg_dev_path(), strerror(errno));
        return 1;
    }
    struct slot_info sa, sb;
    int ra = slot_read(fd, T23_PERSIST_SLOT_A_OFF, &sa);
    int rb = slot_read(fd, T23_PERSIST_SLOT_B_OFF, &sb);
    close(fd);
    if (ra != 0 || rb != 0) {
        slot_free(&sa);
        slot_free(&sb);
        persist_lock_release(lfd);
        return 1;
    }
    int active = pick_active_slot(&sa, &sb);
    if (active < 0) {
        slot_free(&sa);
        slot_free(&sb);
        persist_lock_release(lfd);
        printf("{\"ok\":true,\"action\":\"load\",\"empty\":true,\"files\":0}\n");
        return 0;
    }
    const struct slot_info *win = (active == 0) ? &sa : &sb;
    size_t files = 0;
    int rc = extract_payload_to_dir(cfg_dir_path(), win->raw + T23_PERSIST_HDR_SIZE, win->payload_len, &files);
    if (rc == 0) {
        printf("{\"ok\":true,\"action\":\"load\",\"empty\":false,\"slot\":\"%s\",\"seq\":%u,\"files\":%zu,\"bytes\":%u}\n",
               active == 0 ? "A" : "B", win->seq, files, win->payload_len);
    }
    slot_free(&sa);
    slot_free(&sb);
    persist_lock_release(lfd);
    return (rc == 0) ? 0 : 1;
}

static int cmd_save(void) {
    if (!is_mock_env() && access(PERSIST_FR_FLAG, F_OK) == 0) {
        printf("{\"ok\":true,\"action\":\"save\",\"changed\":false,\"skipped\":\"factory_reset\"}\n");
        return 0;
    }
    int lfd = persist_lock_acquire();
    uint8_t *payload = NULL;
    uint32_t plen = 0;
    size_t files = 0;
    if (collect_persist_dir(cfg_dir_path(), &payload, &plen, &files) != 0) {
        persist_lock_release(lfd);
        return 1;
    }
    if (files == 0u || plen == 0u) {
        free(payload);
        persist_lock_release(lfd);
        printf("{\"ok\":true,\"action\":\"save\",\"changed\":false,\"empty\":true,\"files\":0}\n");
        return 0;
    }

    int fd = open(cfg_dev_path(), O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "ERROR: cannot open %s R/W: %s\n", cfg_dev_path(), strerror(errno));
        free(payload);
        persist_lock_release(lfd);
        return 1;
    }
    int is_mtd = 0;
    uint32_t erasesize = 0;
    if (check_mtd_geometry(fd, &is_mtd, &erasesize) != 0) {
        close(fd);
        free(payload);
        persist_lock_release(lfd);
        return 1;
    }

    struct slot_info sa, sb;
    if (slot_read(fd, T23_PERSIST_SLOT_A_OFF, &sa) != 0 ||
        slot_read(fd, T23_PERSIST_SLOT_B_OFF, &sb) != 0) {
        slot_free(&sa);
        slot_free(&sb);
        close(fd);
        free(payload);
        persist_lock_release(lfd);
        return 1;
    }

    int active = pick_active_slot(&sa, &sb);
    if (active >= 0) {
        const struct slot_info *cur = (active == 0) ? &sa : &sb;
        if (cur->payload_len == plen &&
            memcmp(cur->raw + T23_PERSIST_HDR_SIZE, payload, plen) == 0) {
            printf("{\"ok\":true,\"action\":\"save\",\"changed\":false,\"slot\":\"%s\",\"seq\":%u,\"files\":%zu,\"bytes\":%u}\n",
                   active == 0 ? "A" : "B", cur->seq, files, plen);
            slot_free(&sa);
            slot_free(&sb);
            close(fd);
            free(payload);
            persist_lock_release(lfd);
            return 0;
        }
    }

    int target = (active == 0) ? 1 : 0;
    uint32_t target_off = (target == 0) ? T23_PERSIST_SLOT_A_OFF : T23_PERSIST_SLOT_B_OFF;
    uint32_t new_seq = (active < 0) ? 1u : (((active == 0) ? sa.seq : sb.seq) + 1u);
    if (new_seq == 0u) new_seq = 1u;

    int rc = write_slot_verified(fd, is_mtd, erasesize, target_off, new_seq, payload, plen);
    if (rc == 0) {
        printf("{\"ok\":true,\"action\":\"save\",\"changed\":true,\"slot\":\"%s\",\"seq\":%u,\"files\":%zu,\"bytes\":%u}\n",
               target == 0 ? "A" : "B", new_seq, files, plen);
    }
    slot_free(&sa);
    slot_free(&sb);
    close(fd);
    free(payload);
    persist_lock_release(lfd);
    return (rc == 0) ? 0 : 1;
}

static int cmd_erase(void) {
    int lfd = persist_lock_acquire();
    int fd = open(cfg_dev_path(), O_RDWR | O_CLOEXEC);
    if (fd < 0) {
        fprintf(stderr, "ERROR: cannot open %s R/W for erase: %s\n", cfg_dev_path(), strerror(errno));
        persist_lock_release(lfd);
        return 1;
    }
    int is_mtd = 0;
    uint32_t erasesize = 0;
    if (check_mtd_geometry(fd, &is_mtd, &erasesize) != 0) {
        close(fd);
        persist_lock_release(lfd);
        return 1;
    }

    sigset_t blk, old_sig;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    sigaddset(&blk, SIGHUP);
    int masked = (sigprocmask(SIG_BLOCK, &blk, &old_sig) == 0);

    int rc = erase_slot_only(fd, is_mtd, erasesize, T23_PERSIST_SLOT_A_OFF);
    if (rc == 0) rc = erase_slot_only(fd, is_mtd, erasesize, T23_PERSIST_SLOT_B_OFF);
    (void)fsync(fd);

    if (masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
    close(fd);
    persist_lock_release(lfd);
    if (rc == 0) {
        printf("{\"ok\":true,\"action\":\"erase\",\"storage\":\"mtd5_ab\",\"pcam_untouched\":true}\n");
        return 0;
    }
    return 1;
}

int main(int argc, char **argv) {
    if (argc < 2 || !strcmp(argv[1], "status")) return cmd_status();
    if (!strcmp(argv[1], "load")) return cmd_load();
    if (!strcmp(argv[1], "save")) return cmd_save();
    if (!strcmp(argv[1], "erase")) return cmd_erase();
    fprintf(stderr, "Usage: t23-persist <load|save|erase|status>\n");
    return 2;
}

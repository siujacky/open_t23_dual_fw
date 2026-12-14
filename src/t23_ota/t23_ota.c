/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_ota.c - Clean-room GPL-2.0-or-later SHA-256 + CRC-32 + SquashFS verified
 * MTD & boot-time MicroSD (VP_OTA_*.bin) recovery/upgrade flasher for open-t23-dual.
 *
 * SAFETY INVARIANTS:
 *   - Strictly refuses mtd0 (boot), mtd1 (kernel), and mtd5 (param PCAM calibration).
 *   - Only allows mtd2 (root <= 3136 KiB), mtd3 (system <= 2976 KiB), mtd4 (www <= 192 KiB).
 *   - Boot-time MicroSD mode (--sd-boot) ONLY activates when the physical Reset button
 *     (PB26 = GPIO 58, active-low) is held at power-on; normal boots never mount SD.
 *   - Pre-validates ALL partitions (budgets, IEEE CRC-32, SquashFS v4.0 LE magic 'hsqs',
 *     and optional companion .sha256 sidecar) BEFORE erasing a single byte of SPI NOR.
 *   - Flashes VP_OTA archives in fail-safe order (mtd4 -> mtd3 -> mtd2 LAST) so mtd2
 *     (which hosts /usr/sbin/t23-ota) survives power loss during mtd4/mtd3 writes.
 *   - Performs real Linux MEMGETINFO + MEMERASE erase-block writes on /dev/mtdN with
 *     /dev/watchdog keepalive, /dev/jz_sfc unlock/re-lock, and mandatory read-back SHA-256.
 *   - Zero shell execution (pure POSIX/Linux syscalls only).
 */
#define _POSIX_C_SOURCE 200809L
#define _DEFAULT_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/watchdog.h>
#include <mtd/mtd-user.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

#include "t23_audio_ao.h"
#include "t23_dual_hw_map.h"

/* ---------------- Self-contained FIPS 180-4 SHA-256 ---------------- */
struct sha256_ctx {
    uint32_t s[8];
    uint64_t bitlen;
    uint8_t buf[64];
    size_t idx;
};

static const uint32_t K256[64] = {
    0x428a2f98u,0x71374491u,0xb5c0fbcfu,0xe9b5dba5u,0x3956c25bu,0x59f111f1u,0x923f82a4u,0xab1c5ed5u,
    0xd807aa98u,0x12835b01u,0x243185beu,0x550c7dc3u,0x72be5d74u,0x80deb1feu,0x9bdc06a7u,0xc19bf174u,
    0xe49b69c1u,0xefbe4786u,0x0fc19dc6u,0x240ca1ccu,0x2de92c6fu,0x4a7484aau,0x5cb0a9dcu,0x76f988dau,
    0x983e5152u,0xa831c66du,0xb00327c8u,0xbf597fc7u,0xc6e00bf3u,0xd5a79147u,0x06ca6351u,0x14292967u,
    0x27b70a85u,0x2e1b2138u,0x4d2c6dfcu,0x53380d13u,0x650a7354u,0x766a0abbu,0x81c2c92eu,0x92722c85u,
    0xa2bfe8a1u,0xa81a664bu,0xc24b8b70u,0xc76c51a3u,0xd192e819u,0xd6990624u,0xf40e3585u,0x106aa070u,
    0x19a4c116u,0x1e376c08u,0x2748774cu,0x34b0bcb5u,0x391c0cb3u,0x4ed8aa4au,0x5b9cca4fu,0x682e6ff3u,
    0x748f82eeu,0x78a5636fu,0x84c87814u,0x8cc70208u,0x90befffau,0xa4506cebu,0xbef9a3f7u,0xc67178f2u
};

static inline uint32_t ror32(uint32_t x, unsigned n) { return (x >> n) | (x << (32u - n)); }

static void sha256_block(struct sha256_ctx *c, const uint8_t b[64]) {
    uint32_t w[64];
    for (int i = 0; i < 16; i++) {
        w[i] = ((uint32_t)b[i * 4] << 24) | ((uint32_t)b[i * 4 + 1] << 16) |
               ((uint32_t)b[i * 4 + 2] << 8) | (uint32_t)b[i * 4 + 3];
    }
    for (int i = 16; i < 64; i++) {
        uint32_t s0 = ror32(w[i - 15], 7) ^ ror32(w[i - 15], 18) ^ (w[i - 15] >> 3);
        uint32_t s1 = ror32(w[i - 2], 17) ^ ror32(w[i - 2], 19) ^ (w[i - 2] >> 10);
        w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = c->s[0], b0 = c->s[1], c0 = c->s[2], d = c->s[3];
    uint32_t e = c->s[4], f = c->s[5], g = c->s[6], h = c->s[7];
    for (int i = 0; i < 64; i++) {
        uint32_t S1 = ror32(e, 6) ^ ror32(e, 11) ^ ror32(e, 25);
        uint32_t ch = (e & f) ^ ((~e) & g);
        uint32_t t1 = h + S1 + ch + K256[i] + w[i];
        uint32_t S0 = ror32(a, 2) ^ ror32(a, 13) ^ ror32(a, 22);
        uint32_t maj = (a & b0) ^ (a & c0) ^ (b0 & c0);
        uint32_t t2 = S0 + maj;
        h = g; g = f; f = e; e = d + t1;
        d = c0; c0 = b0; b0 = a; a = t1 + t2;
    }
    c->s[0] += a; c->s[1] += b0; c->s[2] += c0; c->s[3] += d;
    c->s[4] += e; c->s[5] += f;  c->s[6] += g;  c->s[7] += h;
}

static void sha256_init(struct sha256_ctx *c) {
    c->s[0] = 0x6a09e667u; c->s[1] = 0xbb67ae85u; c->s[2] = 0x3c6ef372u; c->s[3] = 0xa54ff53au;
    c->s[4] = 0x510e527fu; c->s[5] = 0x9b05688cu; c->s[6] = 0x1f83d9abu; c->s[7] = 0x5be0cd19u;
    c->bitlen = 0;
    c->idx = 0;
}

static void sha256_update(struct sha256_ctx *c, const uint8_t *d, size_t n) {
    for (size_t i = 0; i < n; i++) {
        c->buf[c->idx++] = d[i];
        if (c->idx == 64) {
            sha256_block(c, c->buf);
            c->bitlen += 512;
            c->idx = 0;
        }
    }
}

static void sha256_final_hex(struct sha256_ctx *c, char out[65]) {
    uint64_t total = c->bitlen + (uint64_t)c->idx * 8u;
    c->buf[c->idx++] = 0x80;
    if (c->idx > 56) {
        while (c->idx < 64) c->buf[c->idx++] = 0;
        sha256_block(c, c->buf);
        c->idx = 0;
    }
    while (c->idx < 56) c->buf[c->idx++] = 0;
    for (int i = 7; i >= 0; i--) {
        c->buf[56 + (7 - i)] = (uint8_t)((total >> (i * 8)) & 0xFFu);
    }
    sha256_block(c, c->buf);
    for (int i = 0; i < 8; i++) {
        snprintf(out + i * 8, 9, "%08x", c->s[i]);
    }
    out[64] = '\0';
}

/* ---------------- Standard IEEE 802.3 CRC-32 (zlib compatible) ---------------- */
static uint32_t g_crc32_tab[256];
static int g_crc32_ready = 0;

static void crc32_init_table(void) {
    if (g_crc32_ready) return;
    for (uint32_t i = 0; i < 256; i++) {
        uint32_t v = i;
        for (int b = 0; b < 8; b++) {
            v = (v & 1u) ? ((v >> 1) ^ 0xEDB88320u) : (v >> 1);
        }
        g_crc32_tab[i] = v;
    }
    g_crc32_ready = 1;
}

static uint32_t crc32_update(uint32_t crc, const uint8_t *buf, size_t len) {
    crc32_init_table();
    uint32_t c = ~crc;
    for (size_t i = 0; i < len; i++) {
        c = g_crc32_tab[(c ^ buf[i]) & 0xFFu] ^ (c >> 8);
    }
    return ~c;
}

static inline uint32_t read_le32(const uint8_t p[4]) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

/* ---------------- Allowed Partition Table & Env Overrides ---------------- */
struct allowed_part {
    const char *name;
    const char *default_dev;
    const char *env_dev;
    uint32_t vp_type;
    uint32_t flash_off;
    uint32_t max_bytes;
    int needs_sfc_unlock;
    int flash_order; /* Lower flashes first: mtd4(0) -> mtd3(1) -> mtd2(2, LAST!) */
};

static const struct allowed_part ALLOWED[] = {
    { "mtd2", "/dev/mtd2", "T23_MTD2_DEV", 3u, T23_MTD2_ROOT_OFF,   T23_MTD2_ROOT_SIZE,   1, 2 },
    { "mtd3", "/dev/mtd3", "T23_MTD3_DEV", 5u, T23_MTD3_SYSTEM_OFF, T23_MTD3_SYSTEM_SIZE, 0, 1 },
    { "mtd4", "/dev/mtd4", "T23_MTD4_DEV", 9u, T23_MTD4_WWW_OFF,    T23_MTD4_WWW_SIZE,    0, 0 },
};

static const struct allowed_part *lookup_part_by_name(const char *name) {
    for (size_t i = 0; i < sizeof(ALLOWED) / sizeof(ALLOWED[0]); i++) {
        if (!strcmp(ALLOWED[i].name, name)) return &ALLOWED[i];
    }
    return NULL;
}

static const struct allowed_part *lookup_part_by_vptype(uint32_t vp_type) {
    for (size_t i = 0; i < sizeof(ALLOWED) / sizeof(ALLOWED[0]); i++) {
        if (ALLOWED[i].vp_type == vp_type) return &ALLOWED[i];
    }
    return NULL;
}

static const char *part_dev_path(const struct allowed_part *ap) {
    const char *ov = getenv(ap->env_dev);
    return (ov && ov[0]) ? ov : ap->default_dev;
}

static void json_print_escaped(const char *s) {
    putchar('"');
    if (s) {
        for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
            unsigned char c = *p;
            if (c == '"' || c == '\\') {
                putchar('\\');
                putchar((int)c);
            } else if (c == '\n') {
                fputs("\\n", stdout);
            } else if (c == '\r') {
                fputs("\\r", stdout);
            } else if (c == '\t') {
                fputs("\\t", stdout);
            } else if (c < 0x20u || c >= 0x7fu) {
                printf("\\u%04x", (unsigned)c);
            } else {
                putchar((int)c);
            }
        }
    }
    putchar('"');
}

/* ---------------- Watchdog & SPI NOR Lock Helpers ---------------- */
static int wdt_open_and_arm(void) {
    int fd = open(T23_DEV_WATCHDOG, O_WRONLY | O_CLOEXEC);
    if (fd >= 0) {
        int timeout = 90;
        (void)ioctl(fd, WDIOC_SETTIMEOUT, &timeout);
        (void)ioctl(fd, WDIOC_KEEPALIVE, 0);
    }
    return fd;
}

static void wdt_pet(int wdt_fd) {
    if (wdt_fd >= 0) {
        (void)ioctl(wdt_fd, WDIOC_KEEPALIVE, 0);
    }
}

static void wdt_close_graceful(int wdt_fd) {
    if (wdt_fd >= 0) {
        ssize_t n = write(wdt_fd, "V", 1);
        (void)n;
        close(wdt_fd);
    }
}

static int ota_lock_acquire(void) {
    const char *lp = getenv("T23_OTA_LOCK");
    int fd = -1;
    if (lp && lp[0]) {
        fd = open(lp, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    } else {
        fd = open("/run/t23/ota.lock", O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd < 0 && errno == ENOENT) {
            fd = open("/tmp/t23_ota.lock", O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
        }
    }
    if (fd < 0) {
        fprintf(stderr, "ERROR: cannot open OTA lock file: %s\n", strerror(errno));
        return -1;
    }
    int rc;
    do {
        rc = flock(fd, LOCK_EX | LOCK_NB);
    } while (rc < 0 && errno == EINTR);
    if (rc < 0) {
        fprintf(stderr, "ERROR: another OTA flash or SPI NOR lock operation is already active\n");
        close(fd);
        return -1;
    }
    return fd;
}

static void ota_lock_release(int lfd) {
    if (lfd >= 0) {
        (void)flock(lfd, LOCK_UN);
        close(lfd);
    }
}

static int valid_sha256_hex(const char *s, char out_lower[65]) {
    if (!s || strlen(s) != 64) return 0;
    for (int i = 0; i < 64; i++) {
        if (!isxdigit((unsigned char)s[i])) return 0;
        if (out_lower) out_lower[i] = (char)tolower((unsigned char)s[i]);
    }
    if (out_lower) out_lower[64] = '\0';
    return 1;
}

static int ioctl_retry(int fd, unsigned long req, void *arg) {
    int rc;
    do {
        rc = ioctl(fd, req, arg);
    } while (rc < 0 && errno == EINTR);
    return rc;
}

/* Returns 0 on verified lock/unlock (or when /dev/jz_sfc is absent in mock/QEMU), -1 on hardware failure. */
static int sfc_set_lock(int lock_flag) {
    int fd = open(T23_DEV_JZ_SFC, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT || errno == ENXIO || errno == ENODEV) return 0;
        fprintf(stderr, "ERROR: open(%s) failed: %s\n", T23_DEV_JZ_SFC, strerror(errno));
        return -1;
    }
    /* Kernel sfc_ioctl copies 3 bytes for READ_MFG/READ_SR and lw's 4-byte aligned uint32_t for WRITE_SR. */
    uint8_t id[4] = {0, 0, 0, 0};
    if (ioctl_retry(fd, T23_SFC_IOCTL_READ_MFG, id) != 0) {
        fprintf(stderr, "ERROR: READ_MFG on %s failed: %s\n", T23_DEV_JZ_SFC, strerror(errno));
        close(fd);
        return -1;
    }
    if (id[0] != T23_SFC_XMC_MFG_ID) {
        close(fd);
        return 0;
    }
    uint8_t sr[4] = {0, 0, 0, 0};
    if (ioctl_retry(fd, T23_SFC_IOCTL_READ_SR, sr) != 0) {
        fprintf(stderr, "ERROR: READ_SR on %s failed: %s\n", T23_DEV_JZ_SFC, strerror(errno));
        close(fd);
        return -1;
    }
    uint8_t want = lock_flag ? (uint8_t)T23_SFC_SR_LOCK_LOWER_HALF : (uint8_t)T23_SFC_SR_UNLOCK;
    if ((sr[0] & T23_SFC_SR_BP_MASK) != (want & T23_SFC_SR_BP_MASK)) {
        uint32_t wval = (uint32_t)want;
        if (ioctl_retry(fd, T23_SFC_IOCTL_WRITE_SR, &wval) != 0) {
            fprintf(stderr, "ERROR: WRITE_SR(0x%02x) on %s failed: %s\n", want, T23_DEV_JZ_SFC, strerror(errno));
            close(fd);
            return -1;
        }
        /* Kernel WRITE_SR returns immediately after issuing WRSR1; poll WIP (bit 0) up to 250 ms. */
        uint8_t rb[4] = {0xffu, 0, 0, 0};
        int ready = 0;
        for (int tries = 0; tries < 50; tries++) {
            usleep(5000);
            memset(rb, 0, sizeof(rb));
            if (ioctl_retry(fd, T23_SFC_IOCTL_READ_SR, rb) != 0) {
                fprintf(stderr, "ERROR: READ_SR verify on %s failed: %s\n", T23_DEV_JZ_SFC, strerror(errno));
                close(fd);
                return -1;
            }
            if ((rb[0] & T23_SFC_SR_WIP_MASK) == 0u) {
                ready = 1;
                break;
            }
        }
        if (!ready || (rb[0] & T23_SFC_SR_BP_MASK) != (want & T23_SFC_SR_BP_MASK)) {
            fprintf(stderr, "ERROR: SPI NOR SR1 verify failed (want 0x%02x, got 0x%02x sr2=0x%02x sr3=0x%02x)\n",
                    want, rb[0], rb[1], rb[2]);
            close(fd);
            return -1;
        }
    }
    close(fd);
    return 0;
}

/* ---------------- Safe Full-Read / Full-Write Helpers ---------------- */
static int read_exact(int fd, uint8_t *buf, size_t len) {
    size_t got = 0;
    while (got < len) {
        ssize_t n = read(fd, buf + got, len - got);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        got += (size_t)n;
    }
    return 0;
}

static int write_exact(int fd, const uint8_t *buf, size_t len) {
    size_t sent = 0;
    while (sent < len) {
        ssize_t n = write(fd, buf + sent, len - sent);
        if (n < 0) {
            if (errno == EINTR) continue;
            return -1;
        }
        if (n == 0) return -1;
        sent += (size_t)n;
    }
    return 0;
}

/* ---------------- Low-Level Verified Flash Writer (MEMERASE + Read-Back SHA-256) ---------------- */
static int flash_fd_slice(
    const struct allowed_part *ap,
    int src_fd,
    off_t src_off,
    uint32_t img_sz,
    const char want_sha[65],
    int wdt_fd,
    char out_rb_sha[65]
) {
    const char *dev = part_dev_path(ap);
    uint8_t *io_buf = malloc(65536u);
    if (!io_buf) {
        fprintf(stderr, "ERROR: out of memory allocating 64 KiB flash buffer\n");
        return -1;
    }

    sigset_t blk, old_sig;
    sigemptyset(&blk);
    sigaddset(&blk, SIGINT);
    sigaddset(&blk, SIGTERM);
    sigaddset(&blk, SIGHUP);
    sigaddset(&blk, SIGPIPE);
    int sig_masked = (sigprocmask(SIG_BLOCK, &blk, &old_sig) == 0);

    if (ap->needs_sfc_unlock && sfc_set_lock(0) != 0) {
        fprintf(stderr, "ERROR: refusing to erase %s because SPI NOR unlock failed\n", dev);
        if (sig_masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
        free(io_buf);
        return -1;
    }

    int dst = open(dev, O_RDWR | O_CLOEXEC);
    if (dst < 0) {
        fprintf(stderr, "ERROR: cannot open %s: %s\n", dev, strerror(errno));
        if (ap->needs_sfc_unlock) (void)sfc_set_lock(1);
        if (sig_masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
        free(io_buf);
        return -1;
    }

    int ret = -1;
    struct mtd_info_user mi;
    memset(&mi, 0, sizeof mi);
    int is_real_mtd = (ioctl_retry(dst, MEMGETINFO, &mi) == 0 && mi.erasesize > 0 && mi.size > 0);
    if (is_real_mtd) {
        if (img_sz > mi.size) {
            fprintf(stderr, "ERROR: %s payload (%u B) exceeds MTD size (%u B)\n", dev, img_sz, mi.size);
            goto out;
        }
    } else {
        /* Regular mock file in QEMU/ASan test environment (only allowed when env override is set) */
        struct stat dst_st;
        const char *env_ov = getenv(ap->env_dev);
        if (!env_ov || !env_ov[0] || fstat(dst, &dst_st) != 0 || !S_ISREG(dst_st.st_mode)) {
            fprintf(stderr, "ERROR: %s is not a valid MTD device (MEMGETINFO failed)\n", dev);
            goto out;
        }
        if (ftruncate(dst, 0) != 0) {
            fprintf(stderr, "ERROR: ftruncate(%s) failed: %s\n", dev, strerror(errno));
            goto out;
        }
    }

    if (lseek(src_fd, src_off, SEEK_SET) != src_off || lseek(dst, 0, SEEK_SET) != 0) {
        fprintf(stderr, "ERROR: seek failed while preparing %s\n", dev);
        goto out;
    }

    uint32_t erase_step = is_real_mtd ? mi.erasesize : 65536u;
    if (erase_step > 65536u) erase_step = 65536u;
    uint32_t written = 0;

    while (written < img_sz) {
        wdt_pet(wdt_fd);
        if (is_real_mtd && (written % mi.erasesize) == 0) {
            struct erase_info_user ei;
            ei.start = written;
            ei.length = mi.erasesize;
            if (ioctl_retry(dst, MEMERASE, &ei) != 0) {
                fprintf(stderr, "ERROR: MEMERASE failed on %s @ 0x%x: %s\n", dev, written, strerror(errno));
                goto out;
            }
        }
        uint32_t chunk = img_sz - written;
        if (chunk > erase_step) chunk = erase_step;
        if (read_exact(src_fd, io_buf, chunk) != 0) {
            fprintf(stderr, "ERROR: read failed from source image @ +%u\n", written);
            goto out;
        }
        if (write_exact(dst, io_buf, chunk) != 0) {
            fprintf(stderr, "ERROR: write failed on %s @ 0x%x: %s\n", dev, written, strerror(errno));
            goto out;
        }
        written += chunk;
    }

    (void)fsync(dst);

    /* Mandatory read-back SHA-256 verification */
    if (lseek(dst, 0, SEEK_SET) != 0) {
        fprintf(stderr, "ERROR: lseek(0) failed on %s for read-back verify\n", dev);
        goto out;
    }

    struct sha256_ctx vctx;
    sha256_init(&vctx);
    uint32_t rem = img_sz;
    while (rem > 0) {
        wdt_pet(wdt_fd);
        size_t chunk = rem < 65536u ? rem : 65536u;
        if (read_exact(dst, io_buf, chunk) != 0) {
            fprintf(stderr, "ERROR: read-back failed on %s\n", dev);
            goto out;
        }
        sha256_update(&vctx, io_buf, chunk);
        rem -= (uint32_t)chunk;
    }
    sha256_final_hex(&vctx, out_rb_sha);

    if (strcasecmp(out_rb_sha, want_sha) != 0) {
        fprintf(stderr, "ERROR: read-back SHA-256 mismatch on %s (got %s, want %s)\n",
                dev, out_rb_sha, want_sha);
        goto out;
    }
    ret = 0;

out:
    close(dst);
    if (ap->needs_sfc_unlock) {
        if (sfc_set_lock(1) != 0) {
            fprintf(stderr, "WARNING: SPI NOR post-flash re-lock failed on %s\n", dev);
        }
    }
    if (sig_masked) (void)sigprocmask(SIG_SETMASK, &old_sig, NULL);
    free(io_buf);
    return ret;
}

/* ---------------- Single-Partition SquashFS Verifier (Single-FD, Zero TOCTOU) ---------------- */
static int verify_sqsh_fd(int fd, uint32_t max_bytes, const char *want_sha,
                          char got_sha[65], uint32_t *out_sz) {
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 96 || (uint64_t)st.st_size > max_bytes) {
        fprintf(stderr, "ERROR: image must be a regular file of 96..%u bytes\n", max_bytes);
        return -1;
    }
    if (lseek(fd, 0, SEEK_SET) != 0) return -1;
    uint8_t hdr[96];
    if (read_exact(fd, hdr, sizeof hdr) != 0 || memcmp(hdr, "hsqs", 4) != 0) {
        fprintf(stderr, "ERROR: image does not start with SquashFS v4.0 LE magic 'hsqs'\n");
        return -1;
    }
    struct sha256_ctx ctx;
    sha256_init(&ctx);
    sha256_update(&ctx, hdr, sizeof hdr);
    uint64_t total = sizeof hdr;
    uint8_t buf[4096];
    for (;;) {
        ssize_t n = read(fd, buf, sizeof buf);
        if (n < 0) {
            if (errno == EINTR) continue;
            fprintf(stderr, "ERROR: read failed while hashing image: %s\n", strerror(errno));
            return -1;
        }
        if (n == 0) break;
        sha256_update(&ctx, buf, (size_t)n);
        total += (uint64_t)n;
    }
    if (total != (uint64_t)st.st_size) {
        fprintf(stderr, "ERROR: truncated image read (%llu != %lld)\n",
                (unsigned long long)total, (long long)st.st_size);
        return -1;
    }
    sha256_final_hex(&ctx, got_sha);
    *out_sz = (uint32_t)st.st_size;
    if (want_sha) {
        char norm_sha[65];
        if (!valid_sha256_hex(want_sha, norm_sha)) {
            fprintf(stderr, "ERROR: --sha256 must be 64 hex chars\n");
            return -1;
        }
        if (strcasecmp(norm_sha, got_sha) != 0) {
            fprintf(stderr, "ERROR: SHA-256 mismatch (expected %s, got %s)\n", norm_sha, got_sha);
            return -1;
        }
    }
    return 0;
}

/* ---------------- VP_OTA_*.bin Archive Parser, Verifier & Fail-Safe Flasher ---------------- */
struct vp_part_rec {
    const struct allowed_part *ap;
    off_t payload_off;
    uint32_t payload_size;
    uint32_t hdr_crc;
    char sha256[65];
};

static int load_sidecar_sha256(const char *ota_path, char out_hex[65]) {
    char sha_path[528];
    int n = snprintf(sha_path, sizeof sha_path, "%s.sha256", ota_path);
    if (n <= 0 || (size_t)n >= sizeof sha_path) return -1;
    int fd = open(sha_path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT) return 0; /* Optional sidecar absent */
        return -1;
    }
    char buf[160];
    size_t got = 0;
    while (got < sizeof buf - 1) {
        ssize_t r = read(fd, buf + got, (sizeof buf - 1) - got);
        if (r < 0) {
            if (errno == EINTR) continue;
            close(fd);
            return -1;
        }
        if (r == 0) break;
        got += (size_t)r;
    }
    close(fd);
    if (got < 64) return -1;
    buf[got] = '\0';
    for (int i = 0; i < 64; i++) {
        if (!isxdigit((unsigned char)buf[i])) return -1;
        out_hex[i] = (char)tolower((unsigned char)buf[i]);
    }
    if (got > 64 && !isspace((unsigned char)buf[64])) return -1;
    out_hex[64] = '\0';
    return 1;
}

static int verify_fd_sha256(int fd, uint64_t expected_sz, const char want_hex[65], int wdt_fd, char got_hex[65]) {
    if (lseek(fd, 0, SEEK_SET) != 0) return -1;
    uint8_t *buf = malloc(65536u);
    if (!buf) return -1;
    struct sha256_ctx ctx;
    sha256_init(&ctx);
    uint64_t total = 0;
    for (;;) {
        ssize_t n = read(fd, buf, 65536u);
        if (n < 0) {
            if (errno == EINTR) continue;
            free(buf);
            return -1;
        }
        if (n == 0) break;
        wdt_pet(wdt_fd);
        sha256_update(&ctx, buf, (size_t)n);
        total += (uint64_t)n;
    }
    free(buf);
    if (total != expected_sz) {
        fprintf(stderr, "ERROR: VP_OTA size changed during hash (%llu != %llu)\n",
                (unsigned long long)total, (unsigned long long)expected_sz);
        return -1;
    }
    sha256_final_hex(&ctx, got_hex);
    if (want_hex && want_hex[0] && strcasecmp(want_hex, got_hex) != 0) {
        fprintf(stderr, "ERROR: VP_OTA SHA-256 mismatch (expected %s, got %s)\n", want_hex, got_hex);
        return -1;
    }
    return 0;
}

static int handle_vp_ota(const char *ota_path, const char *cli_sha256, int execute, int wdt_fd) {
    int fd = open(ota_path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) {
        perror("open");
        return 4;
    }
    struct stat st;
    if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_size < 56 || st.st_size > 16 * 1024 * 1024) {
        fprintf(stderr, "ERROR: invalid VP_OTA file %s\n", ota_path);
        close(fd);
        return 4;
    }

    /* Check explicit --sha256 or companion <file>.sha256 sidecar BEFORE touching flash */
    char want_file_sha[65] = {0};
    int have_file_sha = 0;
    if (cli_sha256) {
        if (!valid_sha256_hex(cli_sha256, want_file_sha)) {
            fprintf(stderr, "ERROR: --sha256 must be 64 hex chars\n");
            close(fd);
            return 4;
        }
        have_file_sha = 1;
    } else {
        int sc = load_sidecar_sha256(ota_path, want_file_sha);
        if (sc < 0) {
            fprintf(stderr, "ERROR: malformed companion %s.sha256\n", ota_path);
            close(fd);
            return 4;
        }
        have_file_sha = sc;
    }

    char file_sha[65] = {0};
    if (verify_fd_sha256(fd, (uint64_t)st.st_size, have_file_sha ? want_file_sha : NULL, wdt_fd, file_sha) != 0) {
        close(fd);
        return 4;
    }
    if (lseek(fd, 0, SEEK_SET) != 0) {
        close(fd);
        return 4;
    }

    uint8_t file_hdr[40];
    if (read_exact(fd, file_hdr, sizeof file_hdr) != 0) {
        fprintf(stderr, "ERROR: failed reading 40-byte VP_OTA header\n");
        close(fd);
        return 4;
    }
    char ver_str[33];
    memcpy(ver_str, file_hdr + 8, 32);
    ver_str[32] = '\0';

    uint8_t *buf = malloc(65536u);
    if (!buf) {
        close(fd);
        return 4;
    }

    struct vp_part_rec recs[3];
    size_t rec_count = 0;
    int seen_mask = 0;
    off_t off = 40;

    while (off < st.st_size) {
        if (off + 16 > st.st_size || rec_count >= 3) {
            fprintf(stderr, "ERROR: truncated or excessive partition records at offset %lld\n", (long long)off);
            free(buf); close(fd); return 4;
        }
        uint8_t phdr[16];
        if (read_exact(fd, phdr, sizeof phdr) != 0) {
            fprintf(stderr, "ERROR: failed reading partition header at %lld\n", (long long)off);
            free(buf); close(fd); return 4;
        }
        uint32_t ptype = read_le32(phdr + 0);
        uint32_t mtd_off = read_le32(phdr + 4);
        uint32_t psize = read_le32(phdr + 8);
        uint32_t hcrc = read_le32(phdr + 12);
        off += 16;

        const struct allowed_part *ap = lookup_part_by_vptype(ptype);
        if (!ap) {
            fprintf(stderr, "REFUSED: VP_OTA contains disallowed/protected partition type=%u (only mtd2/mtd3/mtd4 permitted)\n", ptype);
            free(buf); close(fd); return 3;
        }
        if (seen_mask & (1 << ap->flash_order)) {
            fprintf(stderr, "ERROR: duplicate partition %s in VP_OTA\n", ap->name);
            free(buf); close(fd); return 4;
        }
        if (mtd_off != ap->flash_off) {
            fprintf(stderr, "ERROR: %s flash offset mismatch (hdr 0x%x != expected 0x%x)\n",
                    ap->name, mtd_off, ap->flash_off);
            free(buf); close(fd); return 4;
        }
        if (psize < 96 || psize > ap->max_bytes || off + (off_t)psize > st.st_size) {
            fprintf(stderr, "ERROR: %s invalid payload size %u (budget %u)\n", ap->name, psize, ap->max_bytes);
            free(buf); close(fd); return 4;
        }

        /* Stream entire partition payload to verify 'hsqs' magic, IEEE CRC-32, and SHA-256 */
        struct sha256_ctx psha;
        sha256_init(&psha);
        uint32_t crc = 0;
        uint32_t rem = psize;
        int first_chunk = 1;
        off_t payload_start = off;
        while (rem > 0) {
            wdt_pet(wdt_fd);
            size_t chunk = rem < 65536u ? rem : 65536u;
            if (read_exact(fd, buf, chunk) != 0) {
                fprintf(stderr, "ERROR: unexpected EOF reading %s payload\n", ap->name);
                free(buf); close(fd); return 4;
            }
            if (first_chunk) {
                if (chunk < 4 || memcmp(buf, "hsqs", 4) != 0) {
                    fprintf(stderr, "ERROR: %s payload missing SquashFS v4.0 LE magic 'hsqs'\n", ap->name);
                    free(buf); close(fd); return 4;
                }
                first_chunk = 0;
            }
            crc = crc32_update(crc, buf, chunk);
            sha256_update(&psha, buf, chunk);
            rem -= (uint32_t)chunk;
        }
        if (crc != hcrc) {
            fprintf(stderr, "ERROR: %s CRC-32 mismatch (calc 0x%08x != hdr 0x%08x)\n", ap->name, crc, hcrc);
            free(buf); close(fd); return 4;
        }
        recs[rec_count].ap = ap;
        recs[rec_count].payload_off = payload_start;
        recs[rec_count].payload_size = psize;
        recs[rec_count].hdr_crc = hcrc;
        sha256_final_hex(&psha, recs[rec_count].sha256);
        seen_mask |= (1 << ap->flash_order);
        rec_count++;
        off += (off_t)psize;
    }

    free(buf);

    if (rec_count == 0) {
        fprintf(stderr, "ERROR: VP_OTA contains zero valid partitions\n");
        close(fd);
        return 4;
    }

    /* Sort into fail-safe flash order: mtd4 (order 0) -> mtd3 (order 1) -> mtd2 (order 2, LAST!) */
    for (size_t i = 0; i < rec_count; i++) {
        for (size_t j = i + 1; j < rec_count; j++) {
            if (recs[j].ap->flash_order < recs[i].ap->flash_order) {
                struct vp_part_rec tmp = recs[i];
                recs[i] = recs[j];
                recs[j] = tmp;
            }
        }
    }

    if (!execute) {
        fputs("{\"ok\":true,\"mode\":\"vp-ota-dry-run\",\"version\":", stdout);
        json_print_escaped(ver_str);
        printf(",\"file_sha256\":\"%s\",\"sidecar_verified\":%s,\"parts\":[",
               file_sha, have_file_sha ? "true" : "false");
        for (size_t i = 0; i < rec_count; i++) {
            printf("%s{\"part\":\"%s\",\"size\":%u,\"crc32\":\"0x%08x\",\"sha256\":\"%s\"}",
                   i ? "," : "", recs[i].ap->name, recs[i].payload_size,
                   recs[i].hdr_crc, recs[i].sha256);
        }
        printf("]}\n");
        close(fd);
        return 0;
    }

    /* Execute verified flash in fail-safe order (mtd4 -> mtd3 -> mtd2).
     * Pin all current & future pages in RAM so overwriting live mtd2 SquashFS cannot SIGBUS. */
    (void)mlockall(MCL_CURRENT | MCL_FUTURE);
    fprintf(stderr, "[t23-ota] Pre-flight verified %zu partition(s) (version=%s, sidecar_sha256=%s); flashing...\n",
            rec_count, ver_str, have_file_sha ? "yes" : "no");
    (void)t23_play_voice_prompt("sd_updating", T23_AO_DEFAULT_GAIN, 90, 1, NULL);
    for (size_t i = 0; i < rec_count; i++) {
        char rb_sha[65] = {0};
        fprintf(stderr, "[t23-ota] Flashing %s (%u B) -> %s...\n",
                recs[i].ap->name, recs[i].payload_size, part_dev_path(recs[i].ap));
        if (flash_fd_slice(recs[i].ap, fd, recs[i].payload_off, recs[i].payload_size,
                           recs[i].sha256, wdt_fd, rb_sha) != 0) {
            close(fd);
            return 6;
        }
        fprintf(stderr, "[t23-ota] Verified %s read-back SHA-256=%s\n", recs[i].ap->name, rb_sha);
    }

    close(fd);
    fputs("{\"ok\":true,\"mode\":\"vp-ota-execute\",\"version\":", stdout);
    json_print_escaped(ver_str);
    printf(",\"file_sha256\":\"%s\",\"sidecar_verified\":%s,\"flashed\":%zu,\"verified\":true}\n",
           file_sha, have_file_sha ? "true" : "false", rec_count);
    return 0;
}

/* ---------------- Boot-Time MicroSD Recovery (--sd-boot) ---------------- */
static int write_sysfs_str(const char *path, const char *val) {
    int fd = open(path, O_WRONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    ssize_t n = write(fd, val, strlen(val));
    close(fd);
    return (n == (ssize_t)strlen(val)) ? 0 : -1;
}

/* Returns 1 if Reset button (PB26 = GPIO 58, active-low) is pressed, 0 otherwise. */
static int reset_button_pressed(int *exported_gpio) {
    *exported_gpio = 0;
    const char *ov = getenv("T23_RST_BTN_PATH");
    char val_path_buf[96];
    const char *val_path = NULL;
    if (ov && ov[0]) {
        val_path = ov;
    } else {
        char dir_path[96];
        char pin_str[16];
        snprintf(pin_str, sizeof pin_str, "%d", T23_GPIO_RST_BTN);
        snprintf(val_path_buf, sizeof val_path_buf, "/sys/class/gpio/gpio%d/value", T23_GPIO_RST_BTN);
        snprintf(dir_path, sizeof dir_path, "/sys/class/gpio/gpio%d/direction", T23_GPIO_RST_BTN);
        if (access(val_path_buf, R_OK) != 0) {
            if (write_sysfs_str("/sys/class/gpio/export", pin_str) == 0) {
                *exported_gpio = 1;
                usleep(50000);
            }
        }
        (void)write_sysfs_str(dir_path, "in");
        val_path = val_path_buf;
    }
    int fd = open(val_path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    char ch = '1';
    ssize_t n = read(fd, &ch, 1);
    close(fd);
    return (n == 1 && ch == '0') ? 1 : 0;
}

static void cleanup_reset_gpio(int exported_gpio) {
    if (!exported_gpio) return;
    char pin_str[16];
    snprintf(pin_str, sizeof pin_str, "%d", T23_GPIO_RST_BTN);
    (void)write_sysfs_str("/sys/class/gpio/unexport", pin_str);
}

static int find_vp_ota_in_dir(const char *dir_path, char out_path[512]) {
    DIR *dp = opendir(dir_path);
    if (!dp) return -1;
    char best[256] = {0};
    struct dirent *de;
    while ((de = readdir(dp)) != NULL) {
        const char *name = de->d_name;
        size_t len = strlen(name);
        if (len <= 11 || strncasecmp(name, "VP_OTA_", 7) != 0 || strcasecmp(name + len - 4, ".bin") != 0) {
            continue;
        }
        if (len >= sizeof best) continue;
        char cand[512];
        int cn = snprintf(cand, sizeof cand, "%s/%s", dir_path, name);
        if (cn <= 0 || (size_t)cn >= sizeof cand) continue;
        struct stat cst;
        if (stat(cand, &cst) != 0 || !S_ISREG(cst.st_mode)) continue;
        if (!best[0] || strcmp(name, best) < 0) {
            snprintf(best, sizeof best, "%s", name);
        }
    }
    closedir(dp);
    if (!best[0]) return -1;
    int n = snprintf(out_path, 512, "%s/%s", dir_path, best);
    return (n > 0 && n < 512) ? 0 : -1;
}

static int mount_sd_readonly(const char *mnt_dir, int wdt_fd) {
    static const char *const DEVS[] = {
        "/dev/mmcblk0p1", "/dev/mmcblk0p0", "/dev/mmcblk0p2", "/dev/mmcblk0"
    };
    const unsigned long mflags = MS_RDONLY | MS_NOSUID | MS_NODEV | MS_NOEXEC;
    (void)mkdir(mnt_dir, 0755);
    /* Create fallback block nodes in /dev in case mdev has not populated /dev yet */
    if (access("/dev/mmcblk0p1", F_OK) != 0) {
        (void)mknod("/dev/mmcblk0p1", S_IFBLK | 0600, makedev(179, 1));
    }
    if (access("/dev/mmcblk0", F_OK) != 0) {
        (void)mknod("/dev/mmcblk0", S_IFBLK | 0600, makedev(179, 0));
    }
    for (int attempt = 0; attempt < 16; attempt++) {
        wdt_pet(wdt_fd);
        for (size_t i = 0; i < sizeof(DEVS) / sizeof(DEVS[0]); i++) {
            if (access(DEVS[i], R_OK) != 0) continue;
            if (mount(DEVS[i], mnt_dir, "vfat", mflags, NULL) == 0) {
                fprintf(stderr, "[t23-ota] Mounted %s (vfat, ro) on %s\n", DEVS[i], mnt_dir);
                return 0;
            }
            if (mount(DEVS[i], mnt_dir, "exfat", mflags, NULL) == 0) {
                fprintf(stderr, "[t23-ota] Mounted %s (exfat, ro) on %s\n", DEVS[i], mnt_dir);
                return 0;
            }
        }
        usleep(500000);
    }
    return -1;
}

static int run_sd_boot(int dry_run) {
    int exported_gpio = 0;
    if (!reset_button_pressed(&exported_gpio)) {
        cleanup_reset_gpio(exported_gpio);
        /* Lock lower-half SPI NOR on normal boot */
        (void)sfc_set_lock(1);
        return 0;
    }

    /* Pin all executable/data pages into RAM BEFORE mtd2 rootfs could be overwritten */
    if (!dry_run) (void)mlockall(MCL_CURRENT | MCL_FUTURE);

    fprintf(stderr, "[t23-ota] Reset button (PB26/GPIO%d) held — entering MicroSD recovery/upgrade mode\n",
            T23_GPIO_RST_BTN);
    int wdt_fd = wdt_open_and_arm();
    const char *mock_sd = getenv("T23_SD_DIR");
    const char *sd_dir = (mock_sd && mock_sd[0]) ? mock_sd : "/run/sd_ota";
    int mounted = 0;

    if (!mock_sd || !mock_sd[0]) {
        if (mount_sd_readonly(sd_dir, wdt_fd) != 0) {
            fprintf(stderr, "[t23-ota] No FAT32/exFAT MicroSD detected; continuing normal boot\n");
            cleanup_reset_gpio(exported_gpio);
            (void)sfc_set_lock(1);
            wdt_close_graceful(wdt_fd);
            return 0;
        }
        mounted = 1;
    }

    char ota_file[512];
    int rc = 0;
    int did_flash = 0;
    /* Pre-load completion/failure voice prompts into RAM BEFORE mtd2 is overwritten! */
    size_t ok_ulen = 0, fail_ulen = 0;
    uint8_t *ok_ubuf = t23_load_prompt_ram("sd_ok", &ok_ulen);
    uint8_t *fail_ubuf = t23_load_prompt_ram("sd_fail", &fail_ulen);
    if (find_vp_ota_in_dir(sd_dir, ota_file) != 0) {
        fprintf(stderr, "[t23-ota] No VP_OTA_*.bin found on %s; continuing normal boot\n", sd_dir);
    } else {
        fprintf(stderr, "[t23-ota] Found %s\n", ota_file);
        rc = handle_vp_ota(ota_file, NULL, dry_run ? 0 : 1, wdt_fd);
        if (rc == 0 && !dry_run) {
            did_flash = 1;
            if (ok_ubuf) (void)t23_play_ulaw_buffer(ok_ubuf, ok_ulen, T23_AO_DEFAULT_GAIN, 90, NULL);
        } else if (rc != 0) {
            if (fail_ubuf) (void)t23_play_ulaw_buffer(fail_ubuf, fail_ulen, T23_AO_DEFAULT_GAIN, 90, NULL);
        }
    }
    free(ok_ubuf);
    free(fail_ubuf);

    if (mounted) {
        (void)umount2(sd_dir, 0);
    }
    cleanup_reset_gpio(exported_gpio);
    (void)sfc_set_lock(1);

    if (did_flash) {
        const char *no_reb = getenv("T23_NO_REBOOT");
        if (!no_reb || strcmp(no_reb, "1") != 0) {
            sync();
            fprintf(stderr, "[t23-ota] MicroSD flash complete and verified! Rebooting...\n");
            sleep(1);
            (void)reboot(RB_AUTOBOOT);
        }
    }

    wdt_close_graceful(wdt_fd);
    return rc;
}

int main(int argc, char **argv) {
    const char *part_name = NULL, *img_path = NULL, *want_sha = NULL, *vp_ota_path = NULL;
    int execute = 0;
    int saw_dry_run = 0;
    int sd_boot = 0;
    int lock_only = 0;

    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--part")) {
            if (i + 1 >= argc) { fprintf(stderr, "ERROR: --part requires a value\n"); return 2; }
            part_name = argv[++i];
        } else if (!strcmp(argv[i], "--image")) {
            if (i + 1 >= argc) { fprintf(stderr, "ERROR: --image requires a value\n"); return 2; }
            img_path = argv[++i];
        } else if (!strcmp(argv[i], "--sha256")) {
            if (i + 1 >= argc || !argv[i + 1][0]) { fprintf(stderr, "ERROR: --sha256 requires a non-empty 64-hex value\n"); return 2; }
            want_sha = argv[++i];
        } else if (!strcmp(argv[i], "--vp-ota")) {
            if (i + 1 >= argc || !argv[i + 1][0]) { fprintf(stderr, "ERROR: --vp-ota requires a value\n"); return 2; }
            vp_ota_path = argv[++i];
        } else if (!strcmp(argv[i], "--sd-boot")) {
            sd_boot = 1;
        } else if (!strcmp(argv[i], "--lock")) {
            lock_only = 1;
        } else if (!strcmp(argv[i], "--execute")) {
            execute = 1;
        } else if (!strcmp(argv[i], "--dry-run")) {
            execute = 0; saw_dry_run = 1;
        } else {
            fprintf(stderr, "ERROR: unknown argument '%s'\n", argv[i]);
            return 2;
        }
    }

    if (lock_only) {
        int lfd = ota_lock_acquire();
        if (lfd < 0) return 5;
        int rc = sfc_set_lock(1) == 0 ? 0 : 1;
        ota_lock_release(lfd);
        return rc;
    }

    if (sd_boot) {
        int lfd = ota_lock_acquire();
        if (lfd < 0) return 5;
        int rc = run_sd_boot(saw_dry_run);
        ota_lock_release(lfd);
        return rc;
    }

    if (vp_ota_path) {
        int lfd = execute ? ota_lock_acquire() : -1;
        if (execute && lfd < 0) return 5;
        int wdt_fd = execute ? wdt_open_and_arm() : -1;
        int rc = handle_vp_ota(vp_ota_path, want_sha, execute, wdt_fd);
        wdt_close_graceful(wdt_fd);
        ota_lock_release(lfd);
        return rc;
    }

    if (!part_name || !img_path) {
        fprintf(stderr,
                "Usage:\n"
                "  t23-ota --part <mtd2|mtd3|mtd4> --image <file.sqsh> [--sha256 <hex>] [--dry-run|--execute]\n"
                "  t23-ota --vp-ota <VP_OTA_*.bin> [--sha256 <hex>] [--dry-run|--execute]\n"
                "  t23-ota --sd-boot\n"
                "  t23-ota --lock\n");
        return 2;
    }

    const struct allowed_part *ap = lookup_part_by_name(part_name);
    if (!ap) {
        fprintf(stderr, "REFUSED: partition '%s' is protected (only mtd2, mtd3, mtd4 permitted; mtd0/mtd1/mtd5 are immutable).\n",
                part_name);
        return 3;
    }

    int src_fd = open(img_path, O_RDONLY | O_CLOEXEC);
    if (src_fd < 0) {
        fprintf(stderr, "ERROR: cannot open %s: %s\n", img_path, strerror(errno));
        return 4;
    }

    char got_sha[65];
    uint32_t img_sz = 0;
    if (verify_sqsh_fd(src_fd, ap->max_bytes, want_sha, got_sha, &img_sz) != 0) {
        close(src_fd);
        return 4;
    }

    if (!execute) {
        close(src_fd);
        printf("{\"ok\":true,\"mode\":\"dry-run\",\"part\":\"%s\",\"dev\":", ap->name);
        json_print_escaped(part_dev_path(ap));
        printf(",\"size\":%u,\"max_bytes\":%u,\"needs_sfc_unlock\":%s,\"sha256\":\"%s\"}\n",
               img_sz, ap->max_bytes, ap->needs_sfc_unlock ? "true" : "false", got_sha);
        return 0;
    }

    int lfd = ota_lock_acquire();
    if (lfd < 0) { close(src_fd); return 5; }
    (void)mlockall(MCL_CURRENT | MCL_FUTURE);
    int wdt_fd = wdt_open_and_arm();
    char rb_sha[65] = {0};
    int frc = flash_fd_slice(ap, src_fd, 0, img_sz, got_sha, wdt_fd, rb_sha);
    close(src_fd);
    wdt_close_graceful(wdt_fd);
    ota_lock_release(lfd);
    if (frc != 0) return 6;

    printf("{\"ok\":true,\"mode\":\"execute\",\"part\":\"%s\",\"size\":%u,\"sha256\":\"%s\",\"verified\":true}\n",
           ap->name, img_sz, rb_sha);
    return 0;
}

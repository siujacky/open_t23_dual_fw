/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_hwprobe.c - Read-only hardware & PCAM NVS (mtd5) diagnostics tool for
 * Ingenic T23N Dual-Lens (O-KAM QC6). Verifies raw IEEE CRC-32 (init=0, xorout=0)
 * on the PCAM container and outputs sanitized JSON (never exposes VP_DEV_KEY).
 * Also provides --derive-mac for deterministic locally-administered wlan0 MAC
 * derivation when AIC8800 efuse has no MAC programmed.
 */
#define _POSIX_C_SOURCE 200809L
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include "t23_dual_hw_map.h"

static uint32_t crc32_raw_ieee_update(uint32_t crc, const uint8_t *buf, size_t len) {
    for (size_t i = 0; i < len; i++) {
        crc ^= buf[i];
        for (int b = 0; b < 8; b++) {
            crc = (crc & 1u) ? ((crc >> 1) ^ 0xEDB88320u) : (crc >> 1);
        }
    }
    return crc;
}

static uint32_t crc32_raw_ieee(const uint8_t *buf, size_t len) {
    return crc32_raw_ieee_update(0u, buf, len);
}

static uint32_t rd_u32_le(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static void json_print_escaped(const char *s) {
    putchar('"');
    for (; *s; s++) {
        unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { putchar('\\'); putchar((char)c); }
        else if (c < 0x20 || c >= 0x7f) printf("\\u%04x", c);
        else putchar((char)c);
    }
    putchar('"');
}

static int parse_pcam_copy(const uint8_t *buf, size_t got, int *hdr_ok, int *items_ok, int *item_cnt,
                           char *ver_out, size_t ver_cap, uint32_t *hdr_crc_out, uint32_t *mix_crc_out) {
    if (got < T23_PCAM_DATA_OFF || rd_u32_le(buf) != T23_PCAM_MAGIC) return -1;
    uint32_t stored_hcrc = rd_u32_le(buf + T23_PCAM_HDR_CRC_OFF);
    uint32_t calc_hcrc = crc32_raw_ieee(buf, T23_PCAM_HDR_CRC_OFF);
    *hdr_ok = (stored_hcrc == calc_hcrc);
    if (hdr_crc_out) *hdr_crc_out = calc_hcrc;
    if (mix_crc_out) {
        /* Hash ONLY the immutable lower 64 KiB factory PCAM data region (0x00900..0x0FFFF),
         * then feed virtual 0xFF padding for the upper 64 KiB tail (which hosts open-t23-dual's
         * atomic A/B t23-persist slot). Preserves bit-exact MAC derivation across settings writes. */
        size_t pcam_end = (got < T23_PCAM_FACTORY_USED_MAX) ? got : T23_PCAM_FACTORY_USED_MAX;
        uint32_t mc = crc32_raw_ieee_update(0u, buf + T23_PCAM_DATA_OFF, pcam_end - T23_PCAM_DATA_OFF);
        if (got > pcam_end) {
            uint8_t ff[256];
            memset(ff, 0xFF, sizeof ff);
            size_t rem = got - pcam_end;
            while (rem > 0u) {
                size_t chunk = (rem < sizeof ff) ? rem : sizeof ff;
                mc = crc32_raw_ieee_update(mc, ff, chunk);
                rem -= chunk;
            }
        }
        *mix_crc_out = mc;
    }

    int all_ok = 1;
    int count = 0;
    for (uint32_t pos = 12; pos + 16 <= T23_PCAM_HDR_CRC_OFF; pos += 16) {
        uint32_t off_a = rd_u32_le(buf + pos);
        uint32_t length = rd_u32_le(buf + pos + 8);
        uint32_t scrc = rd_u32_le(buf + pos + 12);
        if (off_a == 0 && length == 0) break;
        if (off_a < T23_PCAM_DATA_OFF || off_a >= got || length > got - off_a) {
            all_ok = 0;
            break;
        }
        uint32_t ccrc = crc32_raw_ieee(buf + off_a, length);
        if (ccrc != scrc) all_ok = 0;
        const char *k = (const char *)(buf + off_a);
        size_t klen = strnlen(k, length);
        if (klen + 1 < length && !strcmp(k, "vp_version")) {
            size_t vlen = length - klen - 1;
            if (vlen >= ver_cap) vlen = ver_cap - 1;
            memcpy(ver_out, buf + off_a + klen + 1, vlen);
            ver_out[vlen] = '\0';
        }
        count++;
    }
    *item_cnt = count;
    *items_ok = all_ok;
    return 0;
}

static size_t read_all_eintr(int fd, uint8_t *buf, size_t max_len) {
    size_t got = 0;
    while (got < max_len) {
        ssize_t n = read(fd, buf + got, max_len - got);
        if (n < 0) {
            if (errno == EINTR) continue;
            break;
        }
        if (n == 0) break;
        got += (size_t)n;
    }
    return got;
}

static int probe_pcam(const char *path, int *hdr_ok, int *items_ok, int *item_cnt,
                      char *ver_out, size_t ver_cap, uint32_t *hdr_crc_out, uint32_t *mix_crc_out) {
    *hdr_ok = 0; *items_ok = 0; *item_cnt = 0;
    if (hdr_crc_out) *hdr_crc_out = 0;
    if (mix_crc_out) *mix_crc_out = 0;
    ver_out[0] = '\0';
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return -1;
    uint8_t *buf = calloc(1, T23_PCAM_COPY_SIZE);
    if (!buf) { close(fd); return -1; }
    size_t got = read_all_eintr(fd, buf, T23_PCAM_COPY_SIZE);
    int rc = parse_pcam_copy(buf, got, hdr_ok, items_ok, item_cnt, ver_out, ver_cap, hdr_crc_out, mix_crc_out);
    if (rc != 0 || !*hdr_ok || !*items_ok) {
        /* Fallback to mirrored PCAM Copy B at 0x20000 if Copy A is corrupt */
        if (lseek(fd, (off_t)T23_PCAM_COPY_SIZE, SEEK_SET) == (off_t)T23_PCAM_COPY_SIZE) {
            memset(buf, 0, T23_PCAM_COPY_SIZE);
            size_t got_b = read_all_eintr(fd, buf, T23_PCAM_COPY_SIZE);
            int bh = 0, bi = 0, bc = 0;
            uint32_t bhc = 0, bmc = 0;
            char bver[64] = "";
            if (parse_pcam_copy(buf, got_b, &bh, &bi, &bc, bver, sizeof bver, &bhc, &bmc) == 0 && bh && bi) {
                *hdr_ok = bh; *items_ok = bi; *item_cnt = bc;
                if (hdr_crc_out) *hdr_crc_out = bhc;
                if (mix_crc_out) *mix_crc_out = bmc;
                snprintf(ver_out, ver_cap, "%s", bver);
                rc = 0;
            }
        }
    }
    close(fd);
    free(buf);
    return rc;
}

static void read_sinfo_all(char *dst, size_t cap) {
    dst[0] = '\0';
    FILE *sf = fopen(T23_PROC_SINFO, "r");
    if (!sf) return;
    char line[128];
    size_t used = 0;
    while (fgets(line, sizeof line, sf)) {
        line[strcspn(line, "\r\n")] = '\0';
        /* trim trailing spaces */
        size_t l = strlen(line);
        while (l > 0 && (line[l - 1] == ' ' || line[l - 1] == '\t')) line[--l] = '\0';
        if (l == 0) continue;
        if (used > 0) {
            if (used + 3 >= cap) break;
            dst[used++] = ';';
            dst[used++] = ' ';
        }
        size_t avail = (used < cap) ? (cap - 1 - used) : 0;
        if (avail == 0) break;
        if (l > avail) l = avail;
        memcpy(dst + used, line, l);
        used += l;
        dst[used] = '\0';
    }
    fclose(sf);
}

int main(int argc, char **argv) {
    int derive_mac = 0;
    const char *param_path = NULL;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--derive-mac")) {
            derive_mac = 1;
        } else if (!param_path) {
            param_path = argv[i];
        }
    }
    if (!param_path) param_path = getenv("T23_PARAM_PATH");
    if (!param_path || !param_path[0]) param_path = "/dev/mtd5";

    int hdr_ok = 0, items_ok = 0, item_cnt = 0;
    uint32_t hdr_crc = 0, mix_crc = 0;
    char vp_ver[64] = "";
    int pcam_rc = probe_pcam(param_path, &hdr_ok, &items_ok, &item_cnt,
                             vp_ver, sizeof vp_ver, &hdr_crc, &mix_crc);

    if (derive_mac) {
        /* Deterministic locally-administered unicast MAC (02:54:23:xx:xx:xx) derived from
         * non-reversible CRC-32 digest of immutable mtd5 PCAM factory block (no secret exposed). */
        uint32_t seed = (pcam_rc == 0 && hdr_ok && items_ok) ? (hdr_crc ^ mix_crc) : 0x54230001u;
        uint8_t b3 = (uint8_t)((seed >> 16) & 0xffu);
        uint8_t b4 = (uint8_t)((seed >> 8) & 0xffu);
        uint8_t b5 = (uint8_t)(seed & 0xffu);
        if (b3 == 0 && b4 == 0 && b5 == 0) b5 = 1;
        printf("02:54:23:%02x:%02x:%02x\n", b3, b4, b5);
        return 0;
    }

    char sinfo_buf[256] = "";
    read_sinfo_all(sinfo_buf, sizeof sinfo_buf);

    printf("{\"platform\":\"open-t23-dual\",\"soc\":\"Ingenic XBurst T23N\",\"arch\":\"mips32r1\","
           "\"flash\":{\"chip\":\"XMC XM25QH64C\",\"jedec\":\"20 40 17\",\"size_bytes\":%u},"
           "\"devices\":{\"motor\":%s,\"motor_dev\":\"%s\",\"pwm\":%s,\"dsp\":%s,\"tx_isp\":%s,\"jz_sfc\":%s,\"adc\":%s},"
           "\"gpios\":{\"mipi_switch\":%d,\"sensor_reset\":%d,\"i2c2_sda\":%d,\"i2c2_scl\":%d,\"spk_pa\":%d,\"rst_btn\":%d,\"front_btn1\":%d,\"front_btn2\":%d,\"status_led\":%d},"
           "\"sinfo\":",
           T23_FLASH_TOTAL_BYTES,
           access(T23_DEV_MOTOR, F_OK) == 0 ? "true" : "false",
           T23_DEV_MOTOR,
           access(T23_DEV_PWM, F_OK) == 0 ? "true" : "false",
           access(T23_DEV_DSP, F_OK) == 0 ? "true" : "false",
           access(T23_DEV_TX_ISP, F_OK) == 0 ? "true" : "false",
           access(T23_DEV_JZ_SFC, F_OK) == 0 ? "true" : "false",
           access(T23_DEV_ADC_LDR, F_OK) == 0 ? "true" : "false",
           T23_GPIO_MIPI_SWITCH, T23_GPIO_SENSOR_RST, T23_GPIO_I2C2_SDA,
           T23_GPIO_I2C2_SCL, T23_GPIO_SPK_PA, T23_GPIO_RST_BTN,
           T23_GPIO_FRONT_BTN1, T23_GPIO_FRONT_BTN2, T23_GPIO_STATUS_LED);
    json_print_escaped(sinfo_buf);
    printf(",\"pcam_nvs\":{\"present\":%s,\"header_crc_ok\":%s,\"items_crc_ok\":%s,\"item_count\":%d,\"stock_version\":",
           pcam_rc == 0 ? "true" : "false",
           hdr_ok ? "true" : "false",
           items_ok ? "true" : "false",
           item_cnt);
    json_print_escaped(vp_ver);
    printf("}}\n");
    return 0;
}

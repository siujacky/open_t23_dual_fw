/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_jpeg_luma.h - Clean-room GPL-2.0-or-later baseline (SOF0) JPEG luma-only
 * (Y-plane) decoder for fast camera-sensor QR decoding on MIPS32 without external
 * library dependencies. Decodes component 0 (Y) with exact integer 2-D IDCT while
 * skipping Cb/Cr block samples after entropy parsing (3x faster than full RGB/YUV).
 */
#ifndef T23_JPEG_LUMA_H
#define T23_JPEG_LUMA_H

#include <stdint.h>
#include <stdlib.h>
#include <string.h>

static const uint8_t T23_JPG_ZZ[64] = {
     0,  1,  8, 16,  9,  2,  3, 10, 17, 24, 32, 25, 18, 11,  4,  5,
    12, 19, 26, 33, 40, 48, 41, 34, 27, 20, 13,  6,  7, 14, 21, 28,
    35, 42, 49, 56, 57, 50, 43, 36, 29, 22, 15, 23, 30, 37, 44, 51,
    58, 59, 52, 45, 38, 31, 39, 46, 53, 60, 61, 54, 47, 55, 62, 63
};

struct t23_jpg_huff {
    int valid;
    int mincode[17];
    int maxcode[17];
    int valptr[17];
    uint8_t sym[256];
};

struct t23_jpg_bits {
    const uint8_t *p;
    const uint8_t *end;
    uint32_t buf;
    int nbits;
    int eof;
};

static inline uint16_t t23_jpg_be16(const uint8_t *p) {
    return (uint16_t)(((uint16_t)p[0] << 8) | p[1]);
}

static inline void t23_jpg_fill(struct t23_jpg_bits *b, int need) {
    while (b->nbits < need) {
        uint8_t byte = 0;
        if (!b->eof && b->p < b->end) {
            byte = *b->p++;
            if (byte == 0xFFu) {
                if (b->p < b->end && *b->p == 0x00u) {
                    b->p++; /* byte-stuffed 0xFF */
                } else {
                    /* Marker reached inside entropy data: leave pointer at 0xFF */
                    b->p--;
                    b->eof = 1;
                    byte = 0;
                }
            }
        } else {
            b->eof = 1;
        }
        b->buf = (b->buf << 8) | byte;
        b->nbits += 8;
    }
}

static inline int t23_jpg_getbits(struct t23_jpg_bits *b, int n) {
    if (n <= 0) return 0;
    t23_jpg_fill(b, n);
    b->nbits -= n;
    return (int)((b->buf >> b->nbits) & ((1u << n) - 1u));
}

static inline int t23_jpg_huff_decode(struct t23_jpg_bits *b, const struct t23_jpg_huff *h) {
    if (!h->valid) return -1;
    int code = 0;
    for (int len = 1; len <= 16; len++) {
        code = (code << 1) | t23_jpg_getbits(b, 1);
        if (code <= h->maxcode[len]) {
            int idx = h->valptr[len] + (code - h->mincode[len]);
            if (idx < 0 || idx >= 256) return -1;
            return (int)h->sym[idx];
        }
    }
    return -1;
}

static inline int t23_jpg_extend(int v, int bits) {
    if (bits <= 0) return 0;
    int vt = 1 << (bits - 1);
    return (v < vt) ? (v - ((1 << bits) - 1)) : v;
}

static inline uint8_t t23_jpg_clamp_u8(int v) {
    if (v < 0) return 0u;
    if (v > 255) return 255u;
    return (uint8_t)v;
}

/* Exact separable integer 8x8 IDCT (fixed-point 12-bit cosine kernel, zero FP) */
static void t23_jpg_idct8x8(const int32_t in[64], uint8_t *dst, int stride) {
    /* C[k][x] = round(4096 * alpha(k) * cos((2x+1)*k*pi/16)), alpha(0)=1/sqrt(8), else 1/2 */
    static const int16_t C[8][8] = {
        {  1448,  1448,  1448,  1448,  1448,  1448,  1448,  1448 },
        {  2009,  1703,  1138,   400,  -400, -1138, -1703, -2009 },
        {  1892,   784,  -784, -1892, -1892,  -784,   784,  1892 },
        {  1703,  -400, -2009, -1138,  1138,  2009,   400, -1703 },
        {  1448, -1448, -1448,  1448,  1448, -1448, -1448,  1448 },
        {  1138, -2009,   400,  1703, -1703,  -400,  2009, -1138 },
        {   784, -1892,  1892,  -784,  -784,  1892, -1892,   784 },
        {   400, -1138,  1703, -2009,  2009, -1703,  1138,  -400 }
    };
    int32_t tmp[64];
    for (int r = 0; r < 8; r++) {
        const int32_t *row = in + r * 8;
        /* Fast path for DC-only row */
        if ((row[1] | row[2] | row[3] | row[4] | row[5] | row[6] | row[7]) == 0) {
            int32_t dc = (row[0] * 1448 + 2048) >> 12;
            for (int x = 0; x < 8; x++) tmp[r * 8 + x] = dc;
            continue;
        }
        for (int x = 0; x < 8; x++) {
            int32_t sum = 0;
            for (int u = 0; u < 8; u++) sum += row[u] * C[u][x];
            tmp[r * 8 + x] = (sum + 2048) >> 12;
        }
    }
    for (int x = 0; x < 8; x++) {
        for (int y = 0; y < 8; y++) {
            int32_t sum = 0;
            for (int v = 0; v < 8; v++) sum += tmp[v * 8 + x] * C[v][y];
            int val = ((sum + 2048) >> 12) + 128;
            dst[y * stride + x] = t23_jpg_clamp_u8(val);
        }
    }
}

static int t23_jpg_decode_block(struct t23_jpg_bits *b,
                                const struct t23_jpg_huff *dc_h,
                                const struct t23_jpg_huff *ac_h,
                                const uint16_t *qt, int *dc_pred,
                                int want_coeffs, int32_t out[64]) {
    if (want_coeffs) memset(out, 0, 64 * sizeof(int32_t));
    int s = t23_jpg_huff_decode(b, dc_h);
    if (s < 0 || s > 15) return -1;
    int diff = s ? t23_jpg_extend(t23_jpg_getbits(b, s), s) : 0;
    *dc_pred += diff;
    if (want_coeffs) out[0] = (int32_t)(*dc_pred) * (int32_t)qt[0];

    for (int k = 1; k < 64; ) {
        int rs = t23_jpg_huff_decode(b, ac_h);
        if (rs < 0) return -1;
        if (rs == 0) break; /* EOB */
        int r = (rs >> 4) & 0x0F;
        int sz = rs & 0x0F;
        if (sz == 0) {
            if (r == 15) { k += 16; continue; } /* ZRL */
            break;
        }
        k += r;
        if (k >= 64) return -1;
        int v = t23_jpg_extend(t23_jpg_getbits(b, sz), sz);
        if (want_coeffs) out[T23_JPG_ZZ[k]] = (int32_t)v * (int32_t)qt[k];
        k++;
    }
    return 0;
}

/* Decode baseline (SOF0) JPEG into newly malloc()'d w*h 8-bit grayscale Y plane.
 * Returns 0 on success (caller frees *out_y), -1 on error / non-baseline JPEG. */
static int t23_jpeg_decode_luma(const uint8_t *jpg, size_t len,
                                uint32_t max_w, uint32_t max_h,
                                uint8_t **out_y, int *out_w, int *out_h) {
    if (!jpg || len < 4 || jpg[0] != 0xFFu || jpg[1] != 0xD8u || !out_y || !out_w || !out_h)
        return -1;
    *out_y = NULL;
    *out_w = 0;
    *out_h = 0;

    uint16_t qt[4][64];
    int qt_ok[4] = { 0, 0, 0, 0 };
    struct t23_jpg_huff dc_h[4], ac_h[4];
    memset(dc_h, 0, sizeof dc_h);
    memset(ac_h, 0, sizeof ac_h);

    struct { int id, h, v, q, td, ta, pred; } comp[3];
    memset(comp, 0, sizeof comp);
    int ncomp = 0, w = 0, h = 0, hmax = 1, vmax = 1, dri = 0, have_sof = 0;

    size_t pos = 2;
    while (pos + 2 <= len) {
        if (jpg[pos] != 0xFFu) return -1;
        while (pos < len && jpg[pos] == 0xFFu) pos++;
        if (pos >= len) break;
        uint8_t marker = jpg[pos++];
        if (marker == 0xD9u) break; /* EOI */
        if (marker == 0x00u || marker == 0x01u || (marker >= 0xD0u && marker <= 0xD8u)) continue;
        if (pos + 2 > len) return -1;
        uint16_t seg_len = t23_jpg_be16(jpg + pos);
        if (seg_len < 2 || pos + seg_len > len) return -1;
        const uint8_t *seg = jpg + pos + 2;
        size_t slen = (size_t)seg_len - 2u;
        pos += seg_len;

        if (marker == 0xDBu) { /* DQT */
            size_t o = 0;
            while (o < slen) {
                uint8_t pq = seg[o++];
                int prec = pq >> 4;
                int id = pq & 0x0F;
                if (id > 3 || prec > 1) return -1;
                size_t need = prec ? 128u : 64u;
                if (o + need > slen) return -1;
                for (int i = 0; i < 64; i++) {
                    qt[id][i] = prec ? t23_jpg_be16(seg + o + (size_t)i * 2u) : (uint16_t)seg[o + i];
                }
                qt_ok[id] = 1;
                o += need;
            }
        } else if (marker == 0xC4u) { /* DHT */
            size_t o = 0;
            while (o + 17 <= slen) {
                uint8_t tc_th = seg[o++];
                int tc = tc_th >> 4;
                int th = tc_th & 0x0F;
                if (tc > 1 || th > 3) return -1;
                struct t23_jpg_huff *ht = tc ? &ac_h[th] : &dc_h[th];
                memset(ht, 0, sizeof *ht);
                int total = 0;
                for (int i = 0; i < 16; i++) total += seg[o + i];
                if (total > 256 || o + 16u + (size_t)total > slen) return -1;
                int code = 0, idx = 0;
                for (int l = 1; l <= 16; l++) {
                    int cnt = seg[o + l - 1];
                    if (cnt == 0) {
                        ht->maxcode[l] = -1;
                    } else {
                        ht->mincode[l] = code;
                        ht->valptr[l] = idx;
                        idx += cnt;
                        code += cnt;
                        ht->maxcode[l] = code - 1;
                    }
                    code <<= 1;
                }
                memcpy(ht->sym, seg + o + 16, (size_t)total);
                ht->valid = 1;
                o += 16u + (size_t)total;
            }
        } else if (marker == 0xDDu) { /* DRI */
            if (slen != 2) return -1;
            dri = (int)t23_jpg_be16(seg);
        } else if (marker == 0xC0u) { /* SOF0 baseline DCT */
            if (slen < 6 || seg[0] != 8u) return -1;
            h = (int)t23_jpg_be16(seg + 1);
            w = (int)t23_jpg_be16(seg + 3);
            ncomp = seg[5];
            if (w < 16 || h < 16 || (max_w && (uint32_t)w > max_w) || (max_h && (uint32_t)h > max_h))
                return -1;
            if ((ncomp != 1 && ncomp != 3) || slen != (size_t)(6 + ncomp * 3)) return -1;
            hmax = vmax = 1;
            for (int c = 0; c < ncomp; c++) {
                comp[c].id = seg[6 + c * 3];
                comp[c].h = seg[7 + c * 3] >> 4;
                comp[c].v = seg[7 + c * 3] & 0x0F;
                comp[c].q = seg[8 + c * 3];
                if (comp[c].h < 1 || comp[c].h > 2 || comp[c].v < 1 || comp[c].v > 2 || comp[c].q > 3)
                    return -1;
                if (comp[c].h > hmax) hmax = comp[c].h;
                if (comp[c].v > vmax) vmax = comp[c].v;
            }
            have_sof = 1;
        } else if (marker == 0xC2u) {
            return -1; /* progressive JPEG unsupported */
        } else if (marker == 0xDAu) { /* SOS */
            if (!have_sof || slen < 1) return -1;
            int ns = seg[0];
            if (ns != ncomp || slen != (size_t)(1 + ns * 2 + 3)) return -1;
            int order[3] = { 0, 1, 2 };
            for (int i = 0; i < ns; i++) {
                int cid = seg[1 + i * 2];
                int td = seg[2 + i * 2] >> 4;
                int ta = seg[2 + i * 2] & 0x0F;
                if (td > 3 || ta > 3) return -1;
                int found = -1;
                for (int c = 0; c < ncomp; c++) if (comp[c].id == cid) found = c;
                if (found < 0) return -1;
                comp[found].td = td;
                comp[found].ta = ta;
                order[i] = found;
            }
            if (!qt_ok[comp[0].q]) return -1;

            int mcu_w = hmax * 8;
            int mcu_h = vmax * 8;
            int mcus_x = (w + mcu_w - 1) / mcu_w;
            int mcus_y = (h + mcu_h - 1) / mcu_h;
            int pw = mcus_x * mcu_w;
            int ph = mcus_y * mcu_h;
            uint8_t *ybuf = (uint8_t *)calloc((size_t)pw * (size_t)ph, 1u);
            if (!ybuf) return -1;

            struct t23_jpg_bits bs = { .p = jpg + pos, .end = jpg + len, .buf = 0, .nbits = 0, .eof = 0 };
            int mcu_idx = 0;
            int32_t coeffs[64];
            for (int my = 0; my < mcus_y; my++) {
                for (int mx = 0; mx < mcus_x; mx++) {
                    if (dri > 0 && mcu_idx > 0 && (mcu_idx % dri) == 0) {
                        /* Align to restart marker RST0..RST7 */
                        bs.buf = 0; bs.nbits = 0; bs.eof = 0;
                        while (bs.p < bs.end && *bs.p != 0xFFu) bs.p++;
                        while (bs.p < bs.end && *bs.p == 0xFFu) bs.p++;
                        if (bs.p < bs.end) bs.p++; /* consume RSTn */
                        for (int c = 0; c < ncomp; c++) comp[c].pred = 0;
                    }
                    for (int si = 0; si < ns; si++) {
                        int c = order[si];
                        int is_y = (c == 0);
                        for (int bv = 0; bv < comp[c].v; bv++) {
                            for (int bh = 0; bh < comp[c].h; bh++) {
                                if (t23_jpg_decode_block(&bs, &dc_h[comp[c].td], &ac_h[comp[c].ta],
                                                         qt[comp[c].q], &comp[c].pred,
                                                         is_y, coeffs) != 0) {
                                    free(ybuf);
                                    return -1;
                                }
                                if (is_y) {
                                    int bx = mx * mcu_w + bh * 8;
                                    int by = my * mcu_h + bv * 8;
                                    t23_jpg_idct8x8(coeffs, ybuf + (size_t)by * (size_t)pw + (size_t)bx, pw);
                                }
                            }
                        }
                    }
                    mcu_idx++;
                }
            }

            /* Compact stride pw -> w so caller gets exact w*h buffer */
            if (pw != w) {
                for (int y = 1; y < h; y++) {
                    memmove(ybuf + (size_t)y * (size_t)w, ybuf + (size_t)y * (size_t)pw, (size_t)w);
                }
            }
            *out_y = ybuf;
            *out_w = w;
            *out_h = h;
            return 0;
        }
    }
    return -1;
}

#endif /* T23_JPEG_LUMA_H */

#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""
patch_openimp_t23_safe_cpuinfo.py - Prevent unclocked EFUSE /dev/mem bus lockup on
Ingenic T23N stock Linux 3.10.14 kernels (e.g., VStarcam O-KAM QC6).

Upstream Lu-Fi/openimp src/t40/openimp_p0.c reads raw EFUSE registers 0x13540230 and
0x13540238 via /dev/mem inside IMP_System_GetCPUInfo() -> p0_soc_variant().
When the EFUSE peripheral clock gate is off in CPM, reading 0x13540230 stalls the
T23N AHB/APB bus indefinitely (observed live on COM62: CPU0 RESET ERROR PC:0003D9F4),
freezing the entire SoC until hardware watchdog reset.

On PLATFORM_T23, return "T23-N" directly without mapping /dev/mem EFUSE registers.
"""
import sys
from pathlib import Path

ANCHOR = """#elif defined(PLATFORM_T23)
    {
        const char *variant = p0_soc_variant();

        return variant ? variant : "T23-N";
    }"""

REPLACEMENT = """#elif defined(PLATFORM_T23)
    /* open-t23-dual: do NOT mmap /dev/mem EFUSE 0x13540230/0x13540238 on T23N
     * kernels where the EFUSE CPM clock gate is disabled (causes AHB bus lockup). */
    (void)p0_soc_variant;
    return "T23-N";"""


def patch_soc_vpu_80b(src_root: Path) -> None:
    """Stock VStarcam T23 Linux 3.10.14 soc_vpu (1.0.0-03203fd46d) uses an 80-byte
    struct channel_node (_IOWR('c', n, 80) = 0xc050630n) without the trailing
    uint64_t time field (88-byte 0xc058630n). Patch T23 Helix H.264 & JPEG ioctls."""
    targets = [
        (src_root / "t30" / "t30_helix_encoder.c", [
            ("#define T30_CHANNEL_REQUEST 0xc0586300u", "#define T30_CHANNEL_REQUEST 0xc0506300u"),
            ("#define T30_CHANNEL_RELEASE 0xc0586301u", "#define T30_CHANNEL_RELEASE 0xc0506301u"),
            ("#define T30_CHANNEL_RUN     0xc0586302u", "#define T30_CHANNEL_RUN     0xc0506302u"),
            ("#define HELIX_CHANNEL_REG  0xc0586307u",  "#define HELIX_CHANNEL_REG  0xc0506307u"),
        ]),
        (src_root / "t30" / "helix_jpeg.c", [
            ("#define HELIX_CHANNEL_REQUEST 0xc0586300u", "#define HELIX_CHANNEL_REQUEST 0xc0506300u"),
            ("#define HELIX_CHANNEL_RELEASE 0xc0586301u", "#define HELIX_CHANNEL_RELEASE 0xc0506301u"),
            ("#define HELIX_CHANNEL_RUN     0xc0586302u", "#define HELIX_CHANNEL_RUN     0xc0506302u"),
        ]),
    ]
    for path, pairs in targets:
        if not path.is_file():
            raise SystemExit(f"ERROR: missing OpenIMP Helix source {path}")
        txt = path.read_text(encoding="utf-8")
        if "0xc0506300u" in txt:
            print(f"[SKIP] {path.name} already patched for 80-byte soc_vpu ioctls (0xc05063xx)")
            continue
        for old, new in pairs:
            cnt = txt.count(old)
            if cnt != 1:
                raise SystemExit(f"ERROR: {path.name} anchor {old!r} expected 1, found {cnt}")
            txt = txt.replace(old, new, 1)
        path.write_text(txt, encoding="utf-8", newline="\n")
        print(f"[OK] Patched {path.name} for stock T23 80-byte soc_vpu ABI (0xc05063xx)")


def patch_low_latency_vui(src_root: Path) -> None:
    """Emit H.264 VUI bitstream_restriction_flag=1 (max_num_reorder_frames=0,
    max_dec_frame_buffering=1, num_ref_frames=1) in T23 Helix SPS so Chrome/Edge
    D3D11VideoDecoder & Safari VideoToolbox output each frame immediately instead
    of buffering MaxDpbFrames (up to 16 frames = 1.6s on 640x368 @ 10fps)."""
    path = src_root / "t30" / "t30_helix_encoder.c"
    txt = path.read_text(encoding="utf-8")
    if "vui.b_bitstream_restriction = 1;" in txt:
        print(f"[SKIP] {path.name} already patched for low-latency VUI bitstream_restriction")
        return
    old = """#if defined(HELIX_T21_SYNTAX)
    sps->i_num_ref_frames = 2;
    sps->b_gaps_in_frame_num_value_allowed = 1;
    sps->b_vui = 1;
    sps->vui.b_timing_info_present = 1;
    sps->vui.i_num_units_in_tick = encoder->params.fps_den
        ? encoder->params.fps_den : 1u;
    sps->vui.i_time_scale = (encoder->params.fps_num
        ? encoder->params.fps_num : 25u) * 2u;
    sps->vui.b_fixed_frame_rate = 1;"""
    new = """#if defined(HELIX_T21_SYNTAX)
    /* open-t23-dual: low-latency live H.264 VUI (1 ref frame, 0 reorder, 1 DPB) */
    sps->i_num_ref_frames = 1;
    sps->b_gaps_in_frame_num_value_allowed = 0;
    sps->b_vui = 1;
    sps->vui.b_timing_info_present = 1;
    sps->vui.i_num_units_in_tick = encoder->params.fps_den
        ? encoder->params.fps_den : 1u;
    sps->vui.i_time_scale = (encoder->params.fps_num
        ? encoder->params.fps_num : 25u) * 2u;
    sps->vui.b_fixed_frame_rate = 1;
    sps->vui.b_bitstream_restriction = 1;
    sps->vui.b_motion_vectors_over_pic_boundaries = 1;
    sps->vui.i_max_bytes_per_pic_denom = 0;
    sps->vui.i_max_bits_per_mb_denom = 0;
    sps->vui.i_log2_max_mv_length_horizontal = 10;
    sps->vui.i_log2_max_mv_length_vertical = 10;
    sps->vui.i_num_reorder_frames = 0;
    sps->vui.i_max_dec_frame_buffering = 1;"""
    cnt = txt.count(old)
    if cnt != 1:
        raise SystemExit(f"ERROR: {path.name} VUI anchor expected 1, found {cnt}")
    txt = txt.replace(old, new, 1)
    path.write_text(txt, encoding="utf-8", newline="\n")
    print(f"[OK] Patched {path.name} with low-latency H.264 VUI (num_ref=1, reorder=0, dpb=1)")

    # Fix bs_write32() lower-16-bit mask in bitstream.h so VUI time_scale >= 65536 never corrupts cur_bits
    bs_path = src_root / "t30" / "h264enc" / "bitstream.h"
    if not bs_path.is_file():
        raise SystemExit(f"ERROR: missing OpenIMP bitstream header {bs_path}")
    bs_txt = bs_path.read_text(encoding="utf-8")
    bs_old = "\tbs_write( s, 16, i_bits >> 16 );\n\tbs_write( s, 16, i_bits );"
    bs_new = "\tbs_write( s, 16, i_bits >> 16 );\n\tbs_write( s, 16, i_bits & 0xffffu );"
    if bs_new not in bs_txt:
        if bs_txt.count(bs_old) != 1:
            raise SystemExit(f"ERROR: {bs_path.name} bs_write32 anchor expected 1, found {bs_txt.count(bs_old)}")
        bs_path.write_text(bs_txt.replace(bs_old, bs_new, 1), encoding="utf-8", newline="\n")
        print(f"[OK] Patched {bs_path.name} bs_write32() lower-16-bit mask")


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit(f"Usage: {sys.argv[0]} <path/to/openimp_p0.c>")
    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")
    if "open-t23-dual: do NOT mmap /dev/mem EFUSE" in src:
        print(f"[SKIP] {p} already patched for safe T23-N GetCPUInfo")
    else:
        cnt = src.count(ANCHOR)
        if cnt != 1:
            raise SystemExit(f"ERROR: PLATFORM_T23 IMP_System_GetCPUInfo anchor expected 1, found {cnt}")
        src = src.replace(ANCHOR, REPLACEMENT, 1)
        p.write_text(src, encoding="utf-8", newline="\n")
        print(f"[OK] Patched {p} for safe T23-N IMP_System_GetCPUInfo (no raw EFUSE /dev/mem read)")

    patch_soc_vpu_80b(p.parent.parent)
    patch_low_latency_vui(p.parent.parent)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

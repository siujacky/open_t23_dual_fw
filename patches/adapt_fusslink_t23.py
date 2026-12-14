#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
adapt_fusslink_t23.py - Deterministic adaptation of cctv-1-fuss-cam cctv_fusslink.c
for Ingenic T23N Dual-Lens (O-KAM QC6 / open-t23-dual).
  - Sets default g_platform to "open-t23-dual"
  - Adds accurate UDCP v1 device_caps profile for O-KAM QC6 (no front_led, no HTTP factory_reset)
  - Routes siren, floodlight, and ir_mode device control RPCs to /api/hw on open-t23-dual
"""
import sys
from pathlib import Path


def replace_exact(src: str, old: str, new: str, label: str, count: int = 1) -> str:
    found = src.count(old)
    if found != count:
        raise SystemExit(f"ERROR: anchor '{label}' expected {count}, found {found}")
    return src.replace(old, new)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: adapt_fusslink_t23.py <path/to/cctv_fusslink.c>")
    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")

    src = replace_exact(
        src,
        'static char g_platform[40] = "swann-se3kpt";\n',
        'static char g_platform[40] = "open-t23-dual";\n',
        "default g_platform open-t23-dual",
    )
    src = replace_exact(
        src,
        '    int is_fh = !strcmp(g_platform, "fh8632v2");\n',
        '    int is_fh = !strcmp(g_platform, "fh8632v2");\n'
        '    int is_t23_dual = !strcmp(g_platform, "open-t23-dual");\n',
        "is_t23_dual flag",
    )
    src = replace_exact(
        src,
        '    } else if (is_fh) {\n',
        '    } else if (is_t23_dual) {\n'
        '        snprintf(msg, sizeof msg,\n'
        '                 "{\\"type\\":\\"device_caps\\",\\"proto\\":\\"udcp/1\\"%s,\\"channel\\":\\"\\","\n'
        '                 "\\"device_class\\":\\"camera\\",\\"platform\\":\\"%s\\",\\"model\\":\\"O-KAM QC6 T23N Dual-Lens PTZ\\","\n'
        '                 "\\"firmware\\":\\"open-t23-dual v1.0\\","\n'
        '                 "\\"features\\":[\\"video\\",\\"dual_lens\\",\\"audio\\",\\"talk\\",\\"ptz\\",\\"presets\\",\\"home\\",\\"calibrate\\",\\"privacy_pos\\","\n'
        '                 "\\"siren\\",\\"floodlight\\",\\"ir_led\\",\\"ircut\\",\\"snapshot\\",\\"events\\",\\"ota\\",\\"reboot\\"],"\n'
        '                 "\\"controls\\":{\\"chime\\":false,\\"siren\\":true,\\"floodlight\\":true,"\n'
        '                 "\\"ir_mode\\":[\\"on\\",\\"off\\"],\\"front_led\\":[],"\n'
        '                 "\\"ai_detect\\":false,\\"speak_ip\\":false,\\"ptz\\":true,\\"talk\\":true,\\"ble_setup\\":false,"\n'
        '                 "\\"snapshot\\":true,\\"ota_status\\":true,\\"reboot\\":true,\\"factory_reset\\":false}}",\n'
        '                 to_part, plat_clean);\n'
        '    } else if (is_fh) {\n',
        "open-t23-dual device_caps branch",
    )
    src = replace_exact(
        src,
        '        path = "/api/event";\n'
        '        if (on) snprintf(body, sizeof body, "siren=1&duration=%lld", (long long)dur);\n'
        '        else snprintf(body, sizeof body, "siren=0");\n',
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            path = "/api/hw";\n'
        '            snprintf(body, sizeof body, "cmd=siren&val=%s", on ? "on" : "off");\n'
        '        } else {\n'
        '            path = "/api/event";\n'
        '            if (on) snprintf(body, sizeof body, "siren=1&duration=%lld", (long long)dur);\n'
        '            else snprintf(body, sizeof body, "siren=0");\n'
        '        }\n',
        "t23-dual siren via /api/hw",
    )
    src = replace_exact(
        src,
        '        path = "/api/config";\n'
        '        snprintf(body, sizeof body, "floodlight=%d&white_led=%d", on ? 1 : 0, on ? 1 : 0);\n',
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            path = "/api/hw";\n'
        '            snprintf(body, sizeof body, "cmd=white_led&val=%d", on ? 100 : 0);\n'
        '        } else {\n'
        '            path = "/api/config";\n'
        '            snprintf(body, sizeof body, "floodlight=%d&white_led=%d", on ? 1 : 0, on ? 1 : 0);\n'
        '        }\n',
        "t23-dual floodlight via /api/hw",
    )
    src = replace_exact(
        src,
        '    if (local_ptz_http(ptz_port, cam_conf_path, "GET", "/api/status", "", &st_code, resp, sizeof resp) == 0 && st_code == 200) {\n'
        '        (void)json_get_int(resp, "uptime", &up);\n'
        '        (void)json_get_int(resp, "rssi", &rssi);\n'
        '        (void)json_get_str(resp, "ir_mode", ir, sizeof ir);\n'
        '        (void)udcp_json_get_bool(resp, "floodlight", &fl);\n'
        '    }\n',
        '    if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '        if (local_ptz_http(ptz_port, cam_conf_path, "GET", "/api/debug", "", &st_code, resp, sizeof resp) == 0 && st_code == 200) {\n'
        '            (void)json_get_int(resp, "uptime_s", &up);\n'
        '            (void)json_get_int(resp, "wifi_rssi_dbm", &rssi);\n'
        '        }\n'
        '        resp[0] = 0;\n'
        '        if (local_ptz_http(ptz_port, cam_conf_path, "GET", "/api/hw", "", &st_code, resp, sizeof resp) == 0 && st_code == 200) {\n'
        '            int64_t ir_v = -1, wh_v = -1;\n'
        '            char ic[16] = "";\n'
        '            (void)json_get_int(resp, "ir_led", &ir_v);\n'
        '            (void)json_get_int(resp, "white_led", &wh_v);\n'
        '            (void)json_get_str(resp, "ircut", ic, sizeof ic);\n'
        '            if (ir_v > 0 || !strcmp(ic, "night")) snprintf(ir, sizeof ir, "on");\n'
        '            else if (ir_v == 0) snprintf(ir, sizeof ir, "off");\n'
        '            if (wh_v >= 0) fl = (wh_v > 0) ? 1 : 0;\n'
        '        }\n'
        '    } else if (local_ptz_http(ptz_port, cam_conf_path, "GET", "/api/status", "", &st_code, resp, sizeof resp) == 0 && st_code == 200) {\n'
        '        (void)json_get_int(resp, "uptime", &up);\n'
        '        (void)json_get_int(resp, "rssi", &rssi);\n'
        '        (void)json_get_str(resp, "ir_mode", ir, sizeof ir);\n'
        '        (void)udcp_json_get_bool(resp, "floodlight", &fl);\n'
        '    }\n',
        "t23-dual udcp device_state from /api/debug + /api/hw",
    )
    src = replace_exact(
        src,
        '        path = "/api/config";\n'
        '        snprintf(body, sizeof body, "ir_mode=%s", mode);\n',
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            if (!strcmp(mode, "auto")) {\n'
        '                udcp_send_result(ws, to, req_id, act, 0, "ctrl_unsupported", "auto IR mode not supported on open-t23-dual (use on/off)", NULL);\n'
        '                return;\n'
        '            }\n'
        '            /* Switch physical TMI8150B IR-cut filter in sync with 850nm IR LED */\n'
        '            int ic_st = 0; char ic_resp[256] = "";\n'
        '            (void)local_ptz_http(ptz_port, cam_conf_path, "POST", "/api/hw",\n'
        '                                 !strcmp(mode, "on") ? "cmd=ircut&val=night" : "cmd=ircut&val=day",\n'
        '                                 &ic_st, ic_resp, sizeof ic_resp);\n'
        '            path = "/api/hw";\n'
        '            snprintf(body, sizeof body, "cmd=ir_led&val=%s", !strcmp(mode, "on") ? "100" : "0");\n'
        '        } else {\n'
        '            path = "/api/config";\n'
        '            snprintf(body, sizeof body, "ir_mode=%s", mode);\n'
        '        }\n',
        "t23-dual ir_mode switches ircut + ir_led and rejects auto",
    )
    src = replace_exact(
        src,
        '    } else if (!strcmp(act, "front_led")) {\n',
        '    } else if (!strcmp(act, "front_led")) {\n'
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            udcp_send_result(ws, to, req_id, act, 0, "ctrl_unsupported", "no front status LED on O-KAM QC6", NULL);\n'
        '            return;\n'
        '        }\n',
        "t23-dual reject front_led",
    )
    src = replace_exact(
        src,
        '    } else if (!strcmp(act, "speak_ip")) {\n',
        '    } else if (!strcmp(act, "speak_ip")) {\n'
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            udcp_send_result(ws, to, req_id, act, 0, "ctrl_unsupported", "speak_ip not supported on open-t23-dual", NULL);\n'
        '            return;\n'
        '        }\n',
        "t23-dual reject speak_ip",
    )
    src = replace_exact(
        src,
        '    } else if (!strcmp(act, "ble_setup")) {\n',
        '    } else if (!strcmp(act, "ble_setup")) {\n'
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            udcp_send_result(ws, to, req_id, act, 0, "ctrl_unsupported", "BLE setup permanently disabled on open-t23-dual", NULL);\n'
        '            return;\n'
        '        }\n',
        "t23-dual reject ble_setup",
    )
    src = replace_exact(
        src,
        '    } else if (!strcmp(act, "factory_reset")) {\n',
        '    } else if (!strcmp(act, "factory_reset")) {\n'
        '        if (!strcmp(g_platform, "open-t23-dual")) {\n'
        '            udcp_send_result(ws, to, req_id, act, 0, "ctrl_unsupported", "remote factory_reset disabled on open-t23-dual", NULL);\n'
        '            return;\n'
        '        }\n',
        "t23-dual reject remote factory_reset",
    )

    p.write_text(src, encoding="utf-8", newline="\n")
    print(f"[OK] adapt_fusslink_t23.py patched {p}")


if __name__ == "__main__":
    main()

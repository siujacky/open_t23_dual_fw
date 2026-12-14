#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
adapt_onvifd_t23.py - Clean, deterministic adaptation of cctv-1-fuss-cam onvifd.c
for Ingenic T23N Dual-Lens (O-KAM QC6 / open-t23-dual).
  - Removes 100% of system()/popen() calls (replaces with pure fork+execv)
  - Sets model/firmware identity to O-KAM_QC6_T23N_DUAL / open-t23-dual v1.0
  - Sets GC1084 native 1280x720@25fps Main + 640x368@25fps Sub stream metadata
  - Remaps GPIOs to verified QC6 Reset button PB26 (58), removing Swann LED exports
  - Wires /api/hwprobe, /api/hw, /api/ptz/t23, and Web UI /api/ptz via t23_onvif_ext.h
  - Tracks t23-capture process health and hands off /dev/watchdog cleanly to onvifd
"""
import re
import sys
from pathlib import Path


def replace_exact(src: str, old: str, new: str, label: str, count: int = 1) -> str:
    found = src.count(old)
    if found != count:
        raise SystemExit(f"ERROR: anchor '{label}' expected {count}, found {found}")
    return src.replace(old, new)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: adapt_onvifd_t23.py <path/to/onvifd.c>")
    p = Path(sys.argv[1])
    src = p.read_text(encoding="utf-8")

    # 1. Include t23_dual_hw_map.h & forward-declare T23 helpers
    src = replace_exact(
        src,
        '#include "web_assets.h"\n',
        '#include "web_assets.h"\n#include "t23_dual_hw_map.h"\n'
        'struct axis;\n'
        'struct buf;\n'
        'static void t23_close_child_fds(void);\n'
        'static int t23_exec_simple(char *const argv[]);\n'
        'static int t23_exec_simple_timeout(char *const argv[], long timeout_ms);\n'
        'static void t23_persist_flash_sync(void);\n'
        'static void t23_debug_persist_json(struct buf *b);\n'
        'static int t23_ptz_axis_read(struct axis *a);\n'
        'static int t23_ptz_stop_hw(char *out, size_t cap, int *trunc);\n'
        'static int t23_ptz_goto_hw(double pan, double tilt, char *out, size_t cap, int *trunc);\n'
        'static int t23_ptz_relative_hw(double dpan, double dtilt, char *out, size_t cap, int *trunc);\n'
        'static int t23_ptz_continuous_hw(double vx, double vy, long timeout_ms, char *out, size_t cap, int *trunc);\n',
        "include t23_dual_hw_map.h",
    )

    # 2. Hardware identity, GC1084 native 1280x720@25fps Main + 640x368@25fps Sub, and /dev/key_gpio motor device
    src = replace_exact(
        src,
        '#define MODEL      "SWIFI-SE3KPT"\n'
        '#define FIRMWARE   "cctv-sd v0.8"\n',
        '#define MODEL      "O-KAM_QC6_T23N_DUAL"\n'
        '#define FIRMWARE   "open-t23-dual v1.0"\n',
        "MODEL/FIRMWARE",
    )
    src = replace_exact(
        src,
        '#define REALM      "cctv-sd"\n'
        '#define WIDTH      960\n'
        '#define HEIGHT     720\n'
        '#define FPS        20\n'
        '#define BITRATE    1536\n'
        '#define WSD_ADDR   "239.255.255.250"\n'
        '#define WSD_PORT   3702\n'
        '#define DEV_PAN    "/dev/stepper1"\n'
        '#define DEV_TILT   "/dev/stepper0"\n'
        '#define APP_LOG    "/var/log/main/current"\n'
        '#define APP_CONFIG "/mnt/config/swann_config.dat"\n',
        '#define REALM      "open-t23-dual"\n'
        '#define WIDTH      1280\n'
        '#define HEIGHT     720\n'
        '#define FPS        25\n'
        '#define BITRATE    1500\n'
        '#define WSD_ADDR   "239.255.255.250"\n'
        '#define WSD_PORT   3702\n'
        '#define DEV_PAN    T23_DEV_MOTOR\n'
        '#define DEV_TILT   T23_DEV_MOTOR\n'
        '#define APP_LOG    "/var/log/capture/current"\n'
        '#define APP_CONFIG "/tmp/t23_unused_app_config.dat"\n',
        "Hardware constants",
    )
    src = replace_exact(
        src,
        '<tds:Manufacturer>cctv-sd</tds:Manufacturer>"\n'
        '                   "<tds:Model>" MODEL "</tds:Model><tds:FirmwareVersion>" FIRMWARE "</tds:FirmwareVersion>"\n'
        '                   "<tds:SerialNumber>%s</tds:SerialNumber><tds:HardwareId>ipro8500</tds:HardwareId>"',
        '<tds:Manufacturer>Open-T23-Dual</tds:Manufacturer>"\n'
        '                   "<tds:Model>" MODEL "</tds:Model><tds:FirmwareVersion>" FIRMWARE "</tds:FirmwareVersion>"\n'
        '                   "<tds:SerialNumber>%s</tds:SerialNumber><tds:HardwareId>T23N_DUAL</tds:HardwareId>"',
        "ONVIF DeviceInformation",
    )
    src = replace_exact(src, 'snprintf(def, sizeof def, "cctv-sd");', 'snprintf(def, sizeof def, "open-t23-dual");', "default cam_name")
    src = replace_exact(
        src,
        '               " onvif://www.onvif.org/Profile/Streaming onvif://www.onvif.org/name/cctv-sd"\n'
        '               " onvif://www.onvif.org/hardware/" MODEL "</d:Scopes>"\n'
        '               "<d:XAddrs>http://%s:%d/onvif/device_service</d:XAddrs><d:MetadataVersion>1</d:MetadataVersion>",\n'
        '            g_uuid, ip, http_port);',
        '               " onvif://www.onvif.org/Profile/Streaming onvif://www.onvif.org/name/%s"\n'
        '               " onvif://www.onvif.org/hardware/" MODEL "</d:Scopes>"\n'
        '               "<d:XAddrs>http://%s:%d/onvif/device_service</d:XAddrs><d:MetadataVersion>1</d:MetadataVersion>",\n'
        '            g_uuid, cam_name(), ip, http_port);',
        "WS-Discovery dynamic cam_name scope",
    )
    # 2a0. ONVIF SOAP GetProfiles/GetStreamUri: Profile_1 -> 1280x720 (/live/HD), Profile_2 -> 640x368 (/live/profile.0)
    src = replace_exact(
        src,
        'static void vec_xml(struct buf *b, const char *elem, int idx) {\n'
        '    bprintf(b, "<%s token=\\"VEC_%d\\"><tt:Name>VEC_%d</tt:Name><tt:UseCount>1</tt:UseCount>"\n'
        '               "<tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>%d</tt:Width><tt:Height>%d</tt:Height>"\n'
        '               "</tt:Resolution><tt:Quality>4</tt:Quality><tt:RateControl><tt:FrameRateLimit>%d</tt:FrameRateLimit>"\n'
        '               "<tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>%d</tt:BitrateLimit></tt:RateControl>"\n'
        '               "<tt:H264><tt:GovLength>%d</tt:GovLength><tt:H264Profile>High</tt:H264Profile></tt:H264>"\n'
        '               "%s<tt:SessionTimeout>PT60S</tt:SessionTimeout></%s>",\n'
        '            elem, idx + 1, idx + 1, WIDTH, HEIGHT, FPS, BITRATE, FPS, MULTICAST, elem);\n'
        '}',
        'static void vec_xml(struct buf *b, const char *elem, int idx) {\n'
        '    int w = (idx == 0) ? WIDTH : 640;\n'
        '    int h = (idx == 0) ? HEIGHT : 368;\n'
        '    int br = (idx == 0) ? BITRATE : 768;\n'
        '    bprintf(b, "<%s token=\\"VEC_%d\\"><tt:Name>VEC_%d</tt:Name><tt:UseCount>1</tt:UseCount>"\n'
        '               "<tt:Encoding>H264</tt:Encoding><tt:Resolution><tt:Width>%d</tt:Width><tt:Height>%d</tt:Height>"\n'
        '               "</tt:Resolution><tt:Quality>4</tt:Quality><tt:RateControl><tt:FrameRateLimit>%d</tt:FrameRateLimit>"\n'
        '               "<tt:EncodingInterval>1</tt:EncodingInterval><tt:BitrateLimit>%d</tt:BitrateLimit></tt:RateControl>"\n'
        '               "<tt:H264><tt:GovLength>%d</tt:GovLength><tt:H264Profile>Main</tt:H264Profile></tt:H264>"\n'
        '               "%s<tt:SessionTimeout>PT60S</tt:SessionTimeout></%s>",\n'
        '            elem, idx + 1, idx + 1, w, h, FPS, br, FPS, MULTICAST, elem);\n'
        '}',
        "ONVIF vec_xml Main 1280x720 + Sub 640x368",
    )
    src = replace_exact(
        src,
        '    } else if (!strcmp(A, "GetStreamUri")) {\n'
        '        bprintf(b, "<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>rtsp://%s:%d/live/profile.%d</tt:Uri>"\n'
        '                   "<tt:InvalidAfterConnect>false</tt:InvalidAfterConnect><tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>"\n'
        '                   "<tt:Timeout>PT0S</tt:Timeout></trt:MediaUri></trt:GetStreamUriResponse>",\n'
        '                ip, RTSP_PORT, profile_index(body));',
        '    } else if (!strcmp(A, "GetStreamUri")) {\n'
        '        int pidx = profile_index(body);\n'
        '        const char *rpath = (pidx == 0) ? "/live/HD" : "/live/profile.0";\n'
        '        bprintf(b, "<trt:GetStreamUriResponse><trt:MediaUri><tt:Uri>rtsp://%s:%d%s</tt:Uri>"\n'
        '                   "<tt:InvalidAfterConnect>false</tt:InvalidAfterConnect><tt:InvalidAfterReboot>false</tt:InvalidAfterReboot>"\n'
        '                   "<tt:Timeout>PT0S</tt:Timeout></trt:MediaUri></trt:GetStreamUriResponse>",\n'
        '                ip, RTSP_PORT, rpath);',
        "ONVIF GetStreamUri Profile_1 -> /live/HD, Profile_2 -> /live/profile.0",
    )

    # 2a. Route core PTZ primitives (axis_read, ptz_stop, ptz_goto, axis_relative, ptz_continuous)
    #     directly through TMI8150B /usr/sbin/t23-ptz so /api/status, /api/ptz/presets, ONVIF SOAP PTZ,
    #     and main-loop ptz_deadline continuous-move safety timeout all work natively on O-KAM QC6.
    src = replace_exact(
        src,
        'static int axis_read(struct axis *a) {\n'
        '    char b[256], st[16] = "";\n'
        '    if (read_file(a->dev, b, sizeof b) <= 0) return 0;\n'
        '    if (sscanf(b, "pos: %ld, status: %15[a-z], limits: [%ld, %ld]", &a->pos, st, &a->min, &a->max) < 2) return 0;\n'
        '    a->moving = !strcmp(st, "moving");\n'
        '    return 1;\n'
        '}\n',
        'static int axis_read(struct axis *a) {\n'
        '    return t23_ptz_axis_read(a);\n'
        '}\n',
        "TMI8150B axis_read",
    )
    src = replace_exact(
        src,
        'static void axis_continuous(struct axis *a, double v) {',
        'static void __attribute__((unused)) axis_continuous(struct axis *a, double v) {',
        "mark unused Swann axis_continuous",
    )
    src = replace_exact(
        src,
        'static void axis_absolute(struct axis *a, double norm, double speed) {',
        'static void __attribute__((unused)) axis_absolute(struct axis *a, double norm, double speed) {',
        "mark unused Swann axis_absolute",
    )
    src = replace_exact(
        src,
        'static void axis_relative(struct axis *a, double delta, double speed) {\n'
        '    if (!isfinite(delta) || !axis_read(a)) return;\n'
        '    if (delta < -2) delta = -2;                          /* 2 = end to end: more is never meant */\n'
        '    if (delta > 2) delta = 2;\n'
        '    long lo, hi;\n'
        '    axis_range(a, &lo, &hi);\n'
        '    long steps = (long)(delta * (double)(hi - lo) / 2.0);\n'
        '    if (*a->invert) steps = -steps;\n'
        '    long long to = (long long)a->pos + steps;            /* (long has 32 bits on the camera) */\n'
        '    axis_goto_steps(a, to < lo ? lo : to > hi ? hi : (long)to, speed_period(speed));\n'
        '}\n',
        'static void axis_relative(struct axis *a, double delta, double speed) {\n'
        '    (void)speed;\n'
        '    if (!isfinite(delta)) return;\n'
        '    if (a == &g_pan) (void)t23_ptz_relative_hw(delta, 0.0, NULL, 0, NULL);\n'
        '    else (void)t23_ptz_relative_hw(0.0, delta, NULL, 0, NULL);\n'
        '}\n',
        "TMI8150B axis_relative",
    )
    src = replace_exact(
        src,
        'static void ptz_stop(void) {\n'
        '    axis_write(&g_pan, "3");\n'
        '    axis_write(&g_tilt, "3");\n'
        '    ptz_deadline = 0;\n'
        '}\n'
        '\n'
        'static void ptz_goto(double x, double y, double speed) {\n'
        '    axis_absolute(&g_pan, x, speed);\n'
        '    axis_absolute(&g_tilt, y, speed);\n'
        '}\n'
        '\n'
        'static void ptz_continuous(double vx, double vy, long timeout_ms) {\n'
        '    axis_continuous(&g_pan, vx);\n'
        '    axis_continuous(&g_tilt, vy);\n'
        '    ptz_deadline = (fabs(vx) < 0.01 && fabs(vy) < 0.01) ? 0 : now_ms() + (timeout_ms > 0 ? timeout_ms : PTZ_TIMEOUT_MS);\n'
        '}\n',
        'static void ptz_stop(void) {\n'
        '    (void)t23_ptz_stop_hw(NULL, 0, NULL);\n'
        '}\n'
        '\n'
        'static void ptz_goto(double x, double y, double speed) {\n'
        '    (void)speed;\n'
        '    (void)t23_ptz_goto_hw(x, y, NULL, 0, NULL);\n'
        '}\n'
        '\n'
        'static void ptz_continuous(double vx, double vy, long timeout_ms) {\n'
        '    (void)t23_ptz_continuous_hw(vx, vy, timeout_ms, NULL, 0, NULL);\n'
        '}\n',
        "TMI8150B ptz_stop/goto/continuous",
    )

    # 2a1. Expose live hardware moving + QC6 optical geometry in GET /api/ptz/status for pano360
    src = replace_exact(
        src,
        'static void ptz_status_json(struct buf *b) {\n'
        '    if (!cal_running) { axis_read(&g_pan); axis_read(&g_tilt); }\n'
        '    bprintf(b, "{\\"ok\\":true,\\"pan\\":%.3f,\\"tilt\\":%.3f,\\"home\\":[%.3f,%.3f],"\n'
        '               "\\"calibrating\\":%s,\\"ptz_calibrated\\":%s,\\"presets\\":",\n'
        '            axis_norm(&g_pan), axis_norm(&g_tilt), home_pos[0], home_pos[1],\n'
        '            cal_running ? "true" : "false",\n'
        '            !cal_running && axis_has_limits(&g_pan) && axis_has_limits(&g_tilt) ? "true" : "false");\n'
        '    ptz_presets_arr(b);\n'
        '    bprintf(b, "}");\n'
        '}\n',
        'static void ptz_status_json(struct buf *b) {\n'
        '    if (!cal_running) { axis_read(&g_pan); axis_read(&g_tilt); }\n'
        '    int mv = (g_pan.moving || g_tilt.moving || cal_running) ? 1 : 0;\n'
        '    bprintf(b, "{\\"ok\\":true,\\"pan\\":%.3f,\\"tilt\\":%.3f,\\"moving\\":%s,\\"home\\":[%.3f,%.3f],"\n'
        '               "\\"calibrating\\":%s,\\"ptz_calibrated\\":%s,"\n'
        '               "\\"pan_span_deg\\":%.1f,\\"tilt_span_deg\\":%.1f,\\"tilt_zero_pitch_deg\\":%.1f,\\"presets\\":",\n'
        '            axis_norm(&g_pan), axis_norm(&g_tilt), mv ? "true" : "false",\n'
        '            home_pos[0], home_pos[1],\n'
        '            cal_running ? "true" : "false",\n'
        '            !cal_running && axis_has_limits(&g_pan) && axis_has_limits(&g_tilt) ? "true" : "false",\n'
        '            T23_MOTOR_PAN_SPAN_DEG, T23_MOTOR_TILT_SPAN_DEG, T23_MOTOR_TILT_ZERO_PITCH_DEG);\n'
        '    ptz_presets_arr(b);\n'
        '    bprintf(b, "}");\n'
        '}\n',
        "ptz_status_json live moving and QC6 optical geometry",
    )
    # 2a2. Strict main UI CSP allowing OpenCV WASM 4.3 Web Worker (wasm-unsafe-eval + blob: + jsDelivr)
    src = replace_exact(
        src,
        '    snprintf(extra, sizeof extra,\n'
        '             "Content-Security-Policy: default-src \'none\'; script-src %s%s; style-src \'unsafe-inline\'; "\n'
        '             "img-src \'self\' data: blob:; media-src blob:; connect-src %s; "\n'
        '             "object-src \'none\'; base-uri \'none\'; form-action \'self\'; frame-ancestors \'none\'\\r\\n"\n'
        '             "Permissions-Policy: camera=(), microphone=%s, geolocation=(), payment=(), usb=()\\r\\n",\n'
        '             ho ? csp_hashes : "\'none\'",\n'
        '             (ho && allow_mic_and_ws) ? " blob:" : "",\n'
        '             conn,\n'
        '             allow_mic_and_ws ? "(self)" : "()");\n',
        '    snprintf(extra, sizeof extra,\n'
        '             "Content-Security-Policy: default-src \'none\'; script-src %s%s; %sstyle-src \'unsafe-inline\'; "\n'
        '             "img-src \'self\' data: blob:; media-src blob:; connect-src %s%s; "\n'
        '             "object-src \'none\'; base-uri \'none\'; form-action \'self\'; frame-ancestors \'none\'\\r\\n"\n'
        '             "Permissions-Policy: camera=(), microphone=%s, geolocation=(), payment=(), usb=()\\r\\n",\n'
        '             ho ? csp_hashes : "\'none\'",\n'
        '             (ho && allow_mic_and_ws) ? " blob: \'wasm-unsafe-eval\'" : "",\n'
        '             (ho && allow_mic_and_ws) ? "worker-src blob:; " : "",\n'
        '             conn,\n'
        '             (ho && allow_mic_and_ws) ? " https://cdn.jsdelivr.net" : "",\n'
        '             allow_mic_and_ws ? "(self)" : "()");\n',
        "main UI CSP wasm-unsafe-eval + blob worker + jsDelivr OpenCV WASM",
    )

    # 2b. Replace Swann GPIOs (16/19/21) with verified O-KAM QC6 Reset button (PB26=58);
    #     decouple Front Buttons (PB22=54, PB19=51) from Reset button ui_ok and force hardware dir=in!
    src = replace_exact(
        src,
        '#define GPIO_BUTTON   16\n'
        '#define GPIO_LED_RED  19\n'
        '#define GPIO_LED_BLUE 21\n',
        '#define GPIO_BUTTON   T23_GPIO_RST_BTN\n'
        '#define GPIO_LED_RED  (-1)\n'
        '#define GPIO_LED_BLUE (-1)\n',
        "QC6 GPIO_BUTTON/LED remap",
    )
    src = replace_exact(
        src,
        'static void ui_init(void) {\n',
        'static void t23_buttons_init(void);\n'
        'static void t23_buttons_tick(ms_t now);\n\n'
        'static void ui_init(void) {\n',
        "QC6 forward-declare front button hooks",
    )
    src = replace_exact(
        src,
        '    if (gpio_export(GPIO_BUTTON) != 0) {\n'
        '        logmsg("reset button GPIO %d not available", GPIO_BUTTON);\n'
        '        return;\n'
        '    }\n'
        '    button_init(&g_btn, GPIO_BUTTON, BUTTON_ACTIVE_LOW);\n'
        '    led_add(GPIO_LED_BLUE, LED_ACTIVE_LOW);\n'
        '    led_add(GPIO_LED_RED, LED_ACTIVE_LOW);\n'
        '    ui_ok = 1;\n',
        '    t23_buttons_init();\n'
        '    if (gpio_export(GPIO_BUTTON) != 0 || gpio_set_dir(GPIO_BUTTON, 0, 0) != 0) {\n'
        '        logmsg("reset button GPIO %d not available", GPIO_BUTTON);\n'
        '        return;\n'
        '    }\n'
        '    button_init(&g_btn, GPIO_BUTTON, BUTTON_ACTIVE_LOW);\n'
        '    /* open-t23-dual: QC6 DoorKey PCB has no dedicated status LED (PB22/PB19 are front buttons) */\n'
        '    ui_ok = 1;\n',
        "QC6 independent front buttons & explicit Reset dir=in",
    )
    src = replace_exact(
        src,
        'static void ui_tick(ms_t now) {\n'
        '    if (!ui_ok) return;\n',
        'static void ui_tick(ms_t now) {\n'
        '    t23_buttons_tick(now);\n'
        '    if (!ui_ok) return;\n',
        "QC6 poll front buttons independently in ui_tick",
    )
    src = replace_exact(
        src,
        '    { "tns1:Device/Trigger/DigitalInput",             "LogicalState",    "presence",           "presence", 2, 0, 0 },\n'
        '};\n',
        '    { "tns1:Device/Trigger/DigitalInput",             "LogicalState",    "presence",           "presence", 2, 0, 0 },\n'
        '    { "tns1:Device/Trigger/DigitalInput",             "LogicalState",    "button1",            "button1",  2, 0, 0 },\n'
        '    { "tns1:Device/Trigger/DigitalInput",             "LogicalState",    "button2",            "button2",  2, 0, 0 },\n'
        '};\n',
        "ONVIF DigitalInput topics for front buttons",
    )
    src = replace_exact(
        src,
        '        long timeout = 250, lt = led_next_ms((long)now_ms());\n',
        '        long timeout = 50, lt = led_next_ms((long)now_ms());\n',
        "50ms poll cadence for responsive front button taps",
    )
    src = replace_exact(
        src,
        '        for (int i = 0; i < n; i++) {\n'
        '            struct hist *h = &hist[(hist_n - 1 - i) % 20];\n'
        '            char t[32];\n'
        '            utc_str(h->t, t, sizeof t);\n'
        '            bprintf(&out, "%s{\\"t\\":\\"%s\\",\\"event\\":", i ? "," : "", t);\n'
        '            json_str(&out, h->name);\n'
        '            bprintf(&out, "}");\n'
        '        }\n'
        '        bprintf(&out, "]}");\n',
        '        for (int i = 0; i < n; i++) {\n'
        '            struct hist *h = &hist[(hist_n - 1 - i) % 20];\n'
        '            char t[32];\n'
        '            utc_str(h->t, t, sizeof t);\n'
        '            bprintf(&out, "%s{\\"t\\":\\"%s\\",\\"event\\":", i ? "," : "", t);\n'
        '            json_str(&out, h->name);\n'
        '            bprintf(&out, "}");\n'
        '        }\n'
        '        bprintf(&out, "]");\n'
        '        t23_events_json_extra(&out);\n'
        '        bprintf(&out, "}");\n',
        "/api/events include buttons metadata",
    )

    # 2b2. Live Watermark / OSD config (watermark=1 default + label persisted directly in camera.conf)
    src = replace_exact(
        src,
        'static int app_str_set(const char *key, const char *val) {\n',
        'static int __attribute__((unused)) app_str_set(const char *key, const char *val) {\n',
        "mark unused Swann app_str_set",
    )
    src = replace_exact(
        src,
        'static void app_str_get(const char *key, char *out, size_t n) {\n',
        'static void __attribute__((unused)) app_str_get(const char *key, char *out, size_t n) {\n',
        "mark unused Swann app_str_get",
    )
    src = replace_exact(
        src,
        'static int  cfg_led;                                    /* status light during normal operation */\n',
        'static int  cfg_led;                                    /* status light during normal operation */\n'
        'static int  cfg_watermark = 1;                          /* live OSD date/time + label watermark */\n',
        "cfg_watermark declaration",
    )
    src = replace_exact(
        src,
        '        else if (!strcmp(k, "led")) cfg_led = atoi(v) != 0;\n',
        '        else if (!strcmp(k, "led")) cfg_led = atoi(v) != 0;\n'
        '        else if (!strcmp(k, "watermark")) cfg_watermark = atoi(v) != 0;\n',
        "cfg_watermark load from camera.conf",
    )
    src = replace_exact(
        src,
        '    bprintf(b, ",\\"tracking\\":%d,\\"highlight\\":%d,\\"pan_invert\\":%d,\\"tilt_invert\\":%d,\\"led\\":%d,"\n'
        '               "\\"internet\\":%d,\\"admin_user\\":", app_opt_get("Motion Tracking"), app_opt_get("Highlight Detection"),\n'
        '            cfg_pan_invert, cfg_tilt_invert, cfg_led, atoi(inet) != 0);\n'
        '    json_str(b, cfg_user);\n'
        '    char label[64];\n'
        '    app_str_get("Name", label, sizeof label);\n',
        '    bprintf(b, ",\\"tracking\\":%d,\\"highlight\\":%d,\\"pan_invert\\":%d,\\"tilt_invert\\":%d,\\"led\\":%d,\\"watermark\\":%d,"\n'
        '               "\\"internet\\":%d,\\"admin_user\\":", app_opt_get("Motion Tracking"), app_opt_get("Highlight Detection"),\n'
        '            cfg_pan_invert, cfg_tilt_invert, cfg_led, cfg_watermark, atoi(inet) != 0);\n'
        '    json_str(b, cfg_user);\n'
        '    char label[64];\n'
        '    label[0] = \'\\0\';\n'
        '    conf_get_str("label", label, sizeof label);\n',
        "GET /api/config watermark and camera.conf label",
    )
    src = replace_exact(
        src,
        '        char cur[64];\n'
        '        app_str_get("Name", cur, sizeof cur);\n'
        '        const char *want = ln ? v : "SWIFI SE3KPT";                  /* empty = the vendor default */\n'
        '        conf_persist("label", ln ? v : NULL);\n'
        '        if (strcmp(cur, want) && app_str_set("Name", want)) {\n'
        '            logmsg("video label \\"%s\\" - restarting the vendor app", want);\n'
        '            if (system("killall swann_2505ac 2>/dev/null") != 0) { /* respawned by S99camera */ }\n'
        '        }\n',
        '        conf_persist("label", ln ? v : NULL);\n'
        '        logmsg("video watermark label updated: \\"%s\\"", ln ? v : "(default)");\n',
        "POST /api/config label live update without Swann restart",
    )
    src = replace_exact(
        src,
        '    if (form_get(f, "led", v, sizeof v) == 1) { cfg_led = atoi(v) != 0; conf_persist("led", cfg_led ? "1" : "0"); }\n',
        '    if (form_get(f, "led", v, sizeof v) == 1) { cfg_led = atoi(v) != 0; conf_persist("led", cfg_led ? "1" : "0"); }\n'
        '    {\n'
        '        int wr = form_get(f, "watermark", v, sizeof v);\n'
        '        if (wr < 0 || (wr == 1 && strcmp(v, "0") && strcmp(v, "1"))) {\n'
        '            snprintf(err, en, "watermark must be 0 or 1"); return -1;\n'
        '        }\n'
        '        if (wr == 1) { cfg_watermark = (v[0] == \'1\'); conf_persist("watermark", cfg_watermark ? "1" : "0"); }\n'
        '    }\n',
        "POST /api/config watermark strict 0|1 persist",
    )
    src = replace_exact(
        src,
        '    static const char *ok[] = { "tracking", "highlight", "tz", "pan_invert", "tilt_invert", "home", "internet", "label",\n',
        '    static const char *ok[] = { "tracking", "highlight", "tz", "pan_invert", "tilt_invert", "home", "internet", "label", "watermark", "mediad",\n',
        "import/export allowlist watermark and mediad",
    )
    src = replace_exact(
        src,
        '    static const char *ok[] = { "name", "tz", "tracking", "highlight", "label", "pan_invert", "tilt_invert", "led", "mediad",\n',
        '    static const char *ok[] = { "name", "tz", "tracking", "highlight", "label", "watermark", "pan_invert", "tilt_invert", "led", "mediad",\n',
        "POST /api/config allowlist watermark",
    )

    # 2b3. Wire on-board SPI NOR flash persistence (t23-persist save) into persist_sync() and all
    #      settings-mutating endpoints (config, vf.conf, presets, home, fusscam) + /api/debug diagnostics.
    src = replace_exact(
        src,
        'static void persist_sync(void) {\n'
        '    int fd = open("/mnt/persist", O_RDONLY | O_DIRECTORY);\n'
        '    if (fd >= 0) { syncfs(fd); close(fd); }\n'
        '}\n',
        'static void persist_sync(void) {\n'
        '    int fd = open("/mnt/persist", O_RDONLY | O_DIRECTORY);\n'
        '    if (fd >= 0) { syncfs(fd); close(fd); }\n'
        '    t23_persist_flash_sync();\n'
        '}\n',
        "persist_sync hook to t23-persist save",
    )
    src = replace_exact(
        src,
        '        conf_persist("admin_user", u);\n'
        '        conf_persist("admin_pass", v);\n'
        '        chmod(CONF_PATH, 0600);\n'
        '        memset(seen_digest, 0, sizeof seen_digest);\n'
        '        media_secret_rotate();\n'
        '    }\n'
        '    return 0;\n'
        '}\n',
        '        conf_persist("admin_user", u);\n'
        '        conf_persist("admin_pass", v);\n'
        '        chmod(CONF_PATH, 0600);\n'
        '        memset(seen_digest, 0, sizeof seen_digest);\n'
        '        media_secret_rotate();\n'
        '    }\n'
        '    persist_sync();\n'
        '    return 0;\n'
        '}\n',
        "apply_config immediate persist_sync",
    )
    src = replace_exact(
        src,
        '    if (vf_merge(VF_PERSIST_CONF, val, set) != 0) { snprintf(err, en, "could not save vf.conf"); return -1; }\n',
        '    if (vf_merge(VF_PERSIST_CONF, val, set) != 0) { snprintf(err, en, "could not save vf.conf"); return -1; }\n'
        '    persist_sync();\n',
        "vf_config_post immediate persist_sync",
    )
    src = replace_exact(
        src,
        '        if (rc == 0 && fout[0] == \'{\') {\n'
        '            if (has_en) net_request("reload", 1500);\n'
        '            bprintf(&out, "%s", fout);\n',
        '        if (rc == 0 && fout[0] == \'{\') {\n'
        '            persist_sync();\n'
        '            if (has_en) net_request("reload", 1500);\n'
        '            bprintf(&out, "%s", fout);\n',
        "POST /api/fusscam immediate persist_sync",
    )
    src = replace_exact(
        src,
        '            conf_persist(pk, pv);\n'
        '            ptz_presets_json(&out, idx + 1);\n',
        '            conf_persist(pk, pv);\n'
        '            persist_sync();\n'
        '            ptz_presets_json(&out, idx + 1);\n',
        "POST /api/ptz/presets set immediate persist_sync",
    )
    src = replace_exact(
        src,
        '                conf_persist(pk, NULL);\n'
        '                ptz_presets_json(&out, idx + 1);\n',
        '                conf_persist(pk, NULL);\n'
        '                persist_sync();\n'
        '                ptz_presets_json(&out, idx + 1);\n',
        "POST /api/ptz/presets remove immediate persist_sync",
    )
    src = replace_exact(
        src,
        '        conf_persist("home", v);\n'
        '        bprintf(b, "<tptz:SetHomePositionResponse/>");\n',
        '        conf_persist("home", v);\n'
        '        persist_sync();\n'
        '        bprintf(b, "<tptz:SetHomePositionResponse/>");\n',
        "ONVIF SetHomePosition immediate persist_sync",
    )
    src = replace_exact(
        src,
        '        conf_persist(k, v);\n'
        '        bprintf(b, "<tptz:SetPresetResponse><tptz:PresetToken>%d</tptz:PresetToken></tptz:SetPresetResponse>", i + 1);\n',
        '        conf_persist(k, v);\n'
        '        persist_sync();\n'
        '        bprintf(b, "<tptz:SetPresetResponse><tptz:PresetToken>%d</tptz:PresetToken></tptz:SetPresetResponse>", i + 1);\n',
        "ONVIF SetPreset immediate persist_sync",
    )
    src = replace_exact(
        src,
        '            conf_persist(k, NULL);\n'
        '            bprintf(b, "<tptz:RemovePresetResponse/>");\n',
        '            conf_persist(k, NULL);\n'
        '            persist_sync();\n'
        '            bprintf(b, "<tptz:RemovePresetResponse/>");\n',
        "ONVIF RemovePreset immediate persist_sync",
    )
    src = replace_exact(
        src,
        '    bprintf(b, ",\\"app_log\\":");\n'
        '    tail_json(b, APP_LOG, 40);\n'
        '    bprintf(b, "}");\n',
        '    bprintf(b, ",\\"app_log\\":");\n'
        '    tail_json(b, APP_LOG, 40);\n'
        '    t23_debug_persist_json(b);\n'
        '    bprintf(b, "}");\n',
        "debug_json include persist status",
    )

    # 2c. Report t23-capture process, TMI8150B /dev/key_gpio, Linux 3.10 MemAvailable fallback,
    #     /system/www docs path, CCTV-Setup-T23 SSID, and /dev/watchdog cleanly.
    src = replace_exact(
        src,
        '    const char *dir = getenv("CCTV_DOCS_DIR");\n'
        '    if (!dir || !dir[0]) dir = "/usr/share/cctv";\n',
        '    const char *dir = getenv("CCTV_DOCS_DIR");\n'
        '    if (!dir || !dir[0]) dir = "/system/www";\n',
        "CCTV_DOCS_DIR default /system/www",
    )
    src = replace_exact(
        src,
        'static void setup_ssid(char *out, size_t n) {\n'
        '    char m[5] = "0000";\n'
        '    if (strlen(g_mac) >= 17) snprintf(m, sizeof m, "%c%c%c%c", g_mac[12], g_mac[13], g_mac[15], g_mac[16]);\n'
        '    for (char *c = m; *c; c++) if (*c >= \'a\' && *c <= \'f\') *c = (char)(*c - 32);\n'
        '    snprintf(out, n, "CCTV-Setup-%s", m);\n'
        '}\n',
        'static void setup_ssid(char *out, size_t n) {\n'
        '    snprintf(out, n, "CCTV-Setup-T23");\n'
        '}\n',
        "setup_ssid CCTV-Setup-T23",
    )
    src = replace_exact(
        src,
        '    if ((m = strstr(mem, "MemFree:"))) memfree = atol(m + 8);\n'
        '    if ((m = strstr(mem, "MemAvailable:"))) memavail = atol(m + 13);\n',
        '    if ((m = strstr(mem, "MemFree:"))) memfree = atol(m + 8);\n'
        '    if ((m = strstr(mem, "MemAvailable:"))) memavail = atol(m + 13);\n'
        '    if (memavail == 0 && memfree > 0) {\n'
        '        long mbuf = 0, mcache = 0;\n'
        '        if ((m = strstr(mem, "Buffers:"))) mbuf = atol(m + 8);\n'
        '        if ((m = strstr(mem, "Cached:"))) mcache = atol(m + 7);\n'
        '        memavail = memfree + mbuf + mcache;\n'
        '    }\n',
        "Linux 3.10 MemAvailable fallback",
    )
    src = replace_exact(
        src,
        '    read_file(DEV_PAN, s0, sizeof s0);\n'
        '    read_file(DEV_TILT, s1, sizeof s1);\n',
        '    snprintf(s0, sizeof s0, "%s", access(T23_DEV_MOTOR, F_OK) == 0 ? "TMI8150B H (/dev/key_gpio)" : "absent");\n'
        '    snprintf(s1, sizeof s1, "%s", access(T23_DEV_MOTOR, F_OK) == 0 ? "TMI8150B V (/dev/key_gpio)" : "absent");\n',
        "debug_json TMI8150B stepper strings",
    )
    src = replace_exact(
        src,
        'proc_running("vf-capture") ? "true" : "false",',
        'proc_running("t23-capture") ? "true" : "false",',
        "debug_json t23-capture process check",
        count=2,
    )
    # 2c2. Fix /api/debug net_log path, router_ping last_ms numeric validation, key_gpio log filter, and /api/adopt/info vf check
    src = replace_exact(
        src,
        '        if (filter && (strcasestr(ln, "psk") || strcasestr(ln, "passw") || strcasestr(ln, "key") ||\n'
        '                       strcasestr(ln, "token") || strcasestr(ln, "secret"))) continue;\n',
        '        if (filter && (strcasestr(ln, "psk") || strcasestr(ln, "passw") || strcasestr(ln, "key=") ||\n'
        '                       strcasestr(ln, "private key") || strcasestr(ln, "api_key") ||\n'
        '                       strcasestr(ln, "token") || strcasestr(ln, "secret"))) continue;\n',
        "narrow log key filter so /dev/key_gpio is not redacted",
    )
    src = replace_exact(
        src,
        '    bprintf(b, ",\\"last_ms\\":%s,\\"sent\\":%d,\\"lost\\":%d,\\"fails_in_row\\":%d}",\n'
        '            strspn(last, "0123456789.") == strlen(last) && last[0] ? last : "null", sent, lost, fails);\n'
        '    bprintf(b, ",\\"net_log\\":");\n'
        '    tail_json(b, "/tmp/net.log", 15);\n',
        '    {\n'
        '        char *ep = NULL;\n'
        '        double lms = last[0] ? strtod(last, &ep) : -1.0;\n'
        '        if (last[0] && ep && *ep == \'\\0\' && isfinite(lms) && lms >= 0.0)\n'
        '            bprintf(b, ",\\"last_ms\\":%.3f,\\"sent\\":%d,\\"lost\\":%d,\\"fails_in_row\\":%d}", lms, sent, lost, fails);\n'
        '        else\n'
        '            bprintf(b, ",\\"last_ms\\":null,\\"sent\\":%d,\\"lost\\":%d,\\"fails_in_row\\":%d}", sent, lost, fails);\n'
        '    }\n'
        '    bprintf(b, ",\\"net_log\\":");\n'
        '    tail_json(b, "/var/log/netmgr/current", 15);\n',
        "debug_json valid last_ms number + /var/log/netmgr/current",
    )
    src = replace_exact(
        src,
        '            access("/usr/bin/vf-capture", X_OK) == 0 ? "true" : "false",\n',
        '            access("/usr/sbin/t23-capture", X_OK) == 0 ? "true" : "false",\n',
        "adopt_info_json t23-capture check",
    )

    # 2c3. HTTP security hardening: reject Transfer-Encoding / duplicate or negative Content-Length,
    #      disallow Origin: null, and allow verified HMAC X-CCTV-Internal on local fusslink endpoints under managed=1
    src = replace_exact(
        src,
        '    if (!strcasecmp(origin, "null")) return is_api;      /* (some browsers, because of our no-referrer policy) */\n',
        '    (void)is_api;\n'
        '    if (!strcasecmp(origin, "null")) return 0;           /* disallow sandboxed iframe Origin: null */\n',
        "browser_allowed reject Origin null",
    )
    src = replace_exact(
        src,
        '            body = e + 4;\n'
        '            char *cl = strcasestr(req, "\\r\\nContent-Length:");\n'
        '            size_t clen = cl && cl < e ? (size_t)strtoul(cl + 17, NULL, 10) : 0;\n',
        '            body = e + 4;\n'
        '            char *te = strcasestr(req, "\\r\\nTransfer-Encoding:");\n'
        '            if (te && te < e) { http_send(fd, 400, "text/plain", NULL, "Transfer-Encoding unsupported\\n", 30); return 0; }\n'
        '            char *cl = strcasestr(req, "\\r\\nContent-Length:");\n'
        '            size_t clen = 0;\n'
        '            if (cl && cl < e) {\n'
        '                char *cl2 = strcasestr(cl + 17, "\\r\\nContent-Length:");\n'
        '                if (cl2 && cl2 < e) { http_send(fd, 400, "text/plain", NULL, "duplicate Content-Length\\n", 25); return 0; }\n'
        '                const char *vp = cl + 17;\n'
        '                while (*vp == \' \' || *vp == \'\\t\') vp++;\n'
        '                if (!isdigit((unsigned char)*vp)) { http_send(fd, 400, "text/plain", NULL, "invalid Content-Length\\n", 23); return 0; }\n'
        '                char *ce = NULL;\n'
        '                errno = 0;\n'
        '                unsigned long parsed = strtoul(vp, &ce, 10);\n'
        '                while (ce && (*ce == \' \' || *ce == \'\\t\')) ce++;\n'
        '                if (errno != 0 || !ce || (*ce != \'\\r\' && *ce != \'\\n\')) { http_send(fd, 400, "text/plain", NULL, "invalid Content-Length\\n", 23); return 0; }\n'
        '                clen = (size_t)parsed;\n'
        '            }\n',
        "handle_http strict Content-Length and reject Transfer-Encoding",
    )
    src = replace_exact(
        src,
        '    int is_ptz_api = !strcmp(path, "/api/ptz") || !strncmp(path, "/api/ptz/", 9);\n'
        '\n'
        '    /* NVR-managed mode: static splash page on / and /index.html; restrict /api/ & /onvif/ to nvr_ip\n'
        '     * (plus authenticated local cctv-fusslink PTZ via X-CCTV-Internal HMAC). */\n'
        '    if (cfg_managed && is_page) { send_adopted_splash(fd); return 0; }\n'
        '    if (cfg_managed && (is_api || is_onvif) && strcmp(peer_ip, cfg_nvr_ip) != 0 && !(is_internal && is_ptz_api)) {\n',
        '    int is_internal_api = !strcmp(path, "/api/ptz") || !strncmp(path, "/api/ptz/", 9) ||\n'
        '                          !strcmp(path, "/api/hw") || !strcmp(path, "/api/status") ||\n'
        '                          !strcmp(path, "/api/debug") || !strcmp(path, "/api/ota/status") ||\n'
        '                          !strcmp(path, "/api/snapshot.jpg") || !strcmp(path, "/api/reboot");\n'
        '\n'
        '    /* NVR-managed mode: static splash page on / and /index.html; restrict /api/ & /onvif/ to nvr_ip\n'
        '     * (plus authenticated local cctv-fusslink RPCs via X-CCTV-Internal HMAC). */\n'
        '    if (cfg_managed && is_page) { send_adopted_splash(fd); return 0; }\n'
        '    if (cfg_managed && (is_api || is_onvif) && strcmp(peer_ip, cfg_nvr_ip) != 0 && !(is_internal && is_internal_api)) {\n',
        "allow HMAC X-CCTV-Internal for local fusslink endpoints under managed=1",
    )

    src = replace_exact(
        src,
        '    wdt_fd = open("/dev/watchdog0", O_WRONLY | O_CLOEXEC);\n',
        '    wdt_fd = open(T23_DEV_WATCHDOG, O_WRONLY | O_CLOEXEC);\n'
        '    if (wdt_fd < 0 && errno == EBUSY && proc_running("watchdog")) {\n'
        '        /* Hand off /dev/watchdog cleanly from early-boot /sbin/watchdog so onvifd video-health WDT is active */\n'
        '        char *kw[] = { "/usr/bin/killall", "-TERM", "watchdog", NULL };\n'
        '        (void)t23_exec_simple(kw);\n'
        '        for (int wi = 0; wi < 10 && wdt_fd < 0; wi++) {\n'
        '            struct timespec wts = { 0, 50000000L };\n'
        '            nanosleep(&wts, NULL);\n'
        '            wdt_fd = open(T23_DEV_WATCHDOG, O_WRONLY | O_CLOEXEC);\n'
        '        }\n'
        '    }\n',
        "wdt_init open /dev/watchdog with clean BusyBox watchdog handoff",
    )
    src = replace_exact(
        src,
        '        snprintf(wdt_state, sizeof wdt_state, "not available (%s)", strerror(errno));\n'
        '        logmsg("hardware watchdog not available (%s)", strerror(errno));\n',
        '        if (errno == EBUSY && proc_running("watchdog")) {\n'
        '            snprintf(wdt_state, sizeof wdt_state, "armed (system watchdog, 60 s)");\n'
        '            logmsg("hardware watchdog active via system /sbin/watchdog daemon");\n'
        '        } else {\n'
        '            snprintf(wdt_state, sizeof wdt_state, "not available (%s)", strerror(errno));\n'
        '            logmsg("hardware watchdog not available (%s)", strerror(errno));\n'
        '        }\n',
        "wdt_init recognize BusyBox watchdog",
    )
    src = replace_exact(
        src,
        'static const char *cal_auto_block(void) {\n'
        '    if (!strcmp(cal_mode, "app") && !vf_mode()) return "the vendor app calibrates at its start (ptz_calibrate=app)";\n'
        '    if (!strcmp(cal_mode, "off"))\n'
        '        return "ptz_calibrate=off - pan/tilt have no soft limits until Calibrate Pan/Tilt (web page) or "\n'
        '               "POST /api/ptz/calibrate runs it";\n'
        '    if (access(APP_BOOTED, F_OK) != 0 && !vf_mode())\n'
        '        return "the vendor app calibrates at its start (" APP_BOOTED " is missing)";\n'
        '    return NULL;\n'
        '}',
        'static const char *cal_auto_block(void) {\n'
        '    (void)cal_mode;\n'
        '    return "TMI8150B PTZ uses /dev/key_gpio via t23-ptz";\n'
        '}',
        "disable Swann stepper auto-calibration on TMI8150B",
    )
    # 2d. Enable native Web UI Wi-Fi OTA upload for open-t23-dual VP_OTA_*.bin (up to 6.6 MiB) + close child FDs
    src = replace_exact(
        src,
        '        dup2(pfd[1], STDOUT_FILENO);\n'
        '        dup2(pfd[1], STDERR_FILENO);\n'
        '        close(pfd[0]); close(pfd[1]);\n'
        '        execv(argv[0], argv);\n',
        '        dup2(pfd[1], STDOUT_FILENO);\n'
        '        dup2(pfd[1], STDERR_FILENO);\n'
        '        close(pfd[0]); close(pfd[1]);\n'
        '        t23_close_child_fds();\n'
        '        execv(argv[0], argv);\n',
        "ota_run_capture close inherited FDs",
    )
    src = replace_exact(
        src,
        '        dup2(in_p[0], STDIN_FILENO);\n'
        '        dup2(out_p[1], STDOUT_FILENO);\n'
        '        dup2(out_p[1], STDERR_FILENO);\n'
        '        close(in_p[0]); close(in_p[1]); close(out_p[0]); close(out_p[1]);\n'
        '        char *argv[12];\n'
        '        int ai = 0;\n'
        '        argv[ai++] = (char *)bin;\n'
        '        argv[ai++] = "flash";\n'
        '        argv[ai++] = "-";\n'
        '        if (sha_r > 0) { argv[ai++] = "--sha256"; argv[ai++] = sha; }\n'
        '        if (ver_r > 0) { argv[ai++] = "--ver"; argv[ai++] = ver; }\n'
        '        if (leg_r > 0 && !strcmp(legacy, "1")) argv[ai++] = "--allow-legacy-mtd3";\n'
        '        if (dry_r > 0 && !strcmp(dryrun, "1")) argv[ai++] = "--dry-run";\n',
        '        dup2(in_p[0], STDIN_FILENO);\n'
        '        dup2(out_p[1], STDOUT_FILENO);\n'
        '        dup2(out_p[1], STDERR_FILENO);\n'
        '        close(in_p[0]); close(in_p[1]); close(out_p[0]); close(out_p[1]);\n'
        '        t23_close_child_fds();\n'
        '        char *argv[12];\n'
        '        int ai = 0;\n'
        '        argv[ai++] = (char *)bin;\n'
        '        argv[ai++] = "flash";\n'
        '        argv[ai++] = "-";\n'
        '        if (sha_r > 0) { argv[ai++] = "--sha256"; argv[ai++] = sha; }\n'
        '        if (ver_r > 0) { argv[ai++] = "--ver"; argv[ai++] = ver; }\n'
        '        (void)leg_r;\n'
        '        if (dry_r > 0 && !strcmp(dryrun, "1")) argv[ai++] = "--dry-run";\n',
        "handle_ota_upload close inherited FDs and drop obsolete legacy flag",
    )
    src = replace_exact(
        src,
        'if (tgt_r < 0 || (tgt_r > 0 && strcmp(target, "swann-se3kpt") != 0)) { json_err(fd, 400, "target platform mismatch (expected swann-se3kpt)"); return; }',
        'if (tgt_r < 0 || (tgt_r > 0 && strcmp(target, "open-t23-dual") != 0)) { json_err(fd, 400, "target platform mismatch (expected open-t23-dual)"); return; }',
        "OTA target platform open-t23-dual",
    )
    src = replace_exact(
        src,
        'if (clen < 96 || clen > 3473408) { json_err(fd, 400, "OTA image must be 96 B .. 3,473,408 B (3,392 KiB)"); return; }',
        'if (clen < 96 || clen > 6600000) { json_err(fd, 400, "OTA image must be 96 B .. 6,600,000 B"); return; }',
        "OTA max image size for VP_OTA",
    )
    src = replace_exact(
        src,
        r'\"slot_bytes\":3473408,"',
        r'\"slot_bytes\":6600000,"',
        "OTA status fallback slot_bytes",
    )
    src = replace_exact(
        src,
        r'\"platform\":\"swann-se3kpt\"',
        r'\"platform\":\"open-t23-dual\"',
        "OTA status fallback platform",
        count=2,
    )

    # 3. Replace ALL system() calls with zero-shell equivalents (strictly zero system()/popen())
    src = replace_exact(
        src,
        '    if (system("killall swann_2505ac 2>/dev/null") != 0) { /* respawned by S99camera */ }\n',
        '    /* open-t23-dual: zero vendor process to restart */\n',
        "remove swann killall",
        count=2,
    )
    src = replace_exact(
        src,
        '        if (system("killall swann_2505ac 2>/dev/null") != 0) {}\n',
        '        /* open-t23-dual: zero vendor process to restart */\n',
        "remove tz swann killall",
    )
    src = replace_exact(
        src,
        '    if (system("/usr/sbin/cctv-factory-reset") != 0 &&                  /* + scrubs stock Wi-Fi creds */\n'
        '        system("rm -rf " PERSIST " && mkdir -p " PERSIST) != 0) logmsg("erase reported an error");\n'
        '    persist_sync();\n',
        '    factory_reset_begun = 1;\n'
        '    {\n'
        '        char *fr_argv[] = { "/usr/sbin/cctv-factory-reset", NULL };\n'
        '        if (t23_exec_simple_timeout(fr_argv, 30000L) != 0) logmsg("factory reset helper returned error");\n'
        '    }\n',
        "factory_reset execv with 30s timeout and no post-erase re-save",
    )
    src = replace_exact(
        src,
        '    snprintf(cmd, sizeof cmd, "busybox route add -host %s gw %s 2>/dev/null", ip, gw);\n'
        '    if (system(cmd) == 0) logmsg("host route to time server %s via %s", ip, gw);\n',
        '    (void)cmd;\n'
        '    {\n'
        '        char *rt_argv[] = { "/sbin/route", "add", "-host", ip, "gw", gw, NULL };\n'
        '        if (t23_exec_simple(rt_argv) == 0) logmsg("host route to time server %s via %s", ip, gw);\n'
        '    }\n',
        "ntp route execv",
    )
    src = replace_exact(
        src,
        '            if (system("reboot") != 0) logmsg("reboot command failed");\n',
        '            {\n'
        '                char *rb_argv[] = { "/sbin/reboot", NULL };\n'
        '                if (t23_exec_simple(rb_argv) != 0) logmsg("reboot command failed");\n'
        '            }\n',
        "reboot execv",
    )

    # 4. Include t23_onvif_ext.h right before api_get() and wire T23 API routes (including Web UI /api/ptz & /api/qr*)
    src = replace_exact(
        src,
        'static void api_get(int fd, const char *path, const char *ip) {\n',
        '#include "t23_onvif_ext.h"\n\n'
        'static void api_get(int fd, const char *path, const char *ip) {\n'
        '    if (!strcmp(path, "/api/hwprobe")) { t23_handle_hwprobe_get(fd); return; }\n'
        '    if (!strcmp(path, "/api/hw")) { t23_handle_hw_get(fd); return; }\n'
        '    if (!strcmp(path, "/api/qr/status")) { t23_handle_qr_status_get(fd); return; }\n',
        "api_get T23 hooks",
    )
    src = replace_exact(
        src,
        'static void api_post(int fd, const char *path, const char *body, const char *ip) {\n',
        'static void api_post(int fd, const char *path, const char *body, const char *ip) {\n'
        '    if (!strcmp(path, "/api/hw")) { (void)ip; t23_handle_hw_post(fd, body); return; }\n'
        '    if (!strcmp(path, "/api/ptz/t23")) { (void)ip; t23_handle_ptz_post(fd, body); return; }\n'
        '    if (!strcmp(path, "/api/ptz")) { (void)ip; t23_handle_web_ptz_post(fd, body); return; }\n'
        '    if (!strcmp(path, "/api/ptz/calibrate")) { (void)ip; t23_handle_ptz_calibrate_post(fd, body); return; }\n'
        '    if (!strcmp(path, "/api/qr")) { (void)ip; t23_handle_qr_post(fd, body); return; }\n'
        '    if (!strcmp(path, "/api/factory-reset")) { (void)ip; t23_handle_factory_reset_post(fd, body); return; }\n',
        "api_post T23 hooks",
    )

    # Verify zero system()/popen() remain!
    if re.search(r'\b(system|popen)\s*\(', src):
        raise SystemExit("ERROR: system() or popen() still present in patched onvifd.c!")

    p.write_text(src, encoding="utf-8", newline="\n")
    print(f"[OK] adapt_onvifd_t23.py patched {p} (zero system()/popen(), TMI8150B PTZ + GC1084 720p + WDT)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
build_web_ui.py - Generate open-t23-dual zero-CDN Web UI (web/index.html, web/setup.html),
valid OpenAPI 3.0.3 schema (web/openapi.json), and offline interactive API explorer (web/docs.html).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

_WEB_DIR = Path(__file__).resolve().parent
if str(_WEB_DIR) not in sys.path:
    sys.path.insert(0, str(_WEB_DIR))
from pano360_module import PANO_CSS, PANO_JS, PANO_SVG_SYMBOLS, PANO_VIEW_HTML

REPO = _WEB_DIR.parent
DEFAULT_REF = r"C:\cctv-1-fuss-cam" if os.name == "nt" else "/mnt/c/cctv-1-fuss-cam"
REF = Path(os.environ.get("CCTV_REF", DEFAULT_REF)) / "webapp" / "on_camera"
WEB_OUT = REPO / "web"


def replace_exact(src: str, old: str, new: str, label: str, count: int = 1) -> str:
    found = src.count(old)
    if found != count:
        raise SystemExit(f"ERROR: [{label}] expected {count} match(es), found {found}")
    return src.replace(old, new)


T23_HW_CARD_HTML = """      <section>
        <h2 class="hdr">Dual-Lens &amp; Hardware (O-KAM QC6)</h2>
        <div class="group">
          <div class="cell">
            <div class="grow"><p class="title">Active Lens (PA07 MIPI Mux)</p><p class="subt" id="hw_lens_st">Lens 0 (Primary)</p></div>
            <div class="ag">
              <button class="btn sm sec" type="button" id="hw_lens0">Lens 0</button>
              <button class="btn sm sec" type="button" id="hw_lens1">Lens 1</button>
              <button class="btn sm sec" type="button" id="hw_lens2">Side-by-Side</button>
              <button class="btn sm sec" type="button" id="hw_lens3">Top / Bottom</button>
            </div>
          </div>
          <div class="cell">
            <div class="grow"><p class="title">IR-Cut Filter (TMI8150B)</p><p class="subt" id="hw_ir_st">Day</p></div>
            <div class="ag">
              <button class="btn sm sec" type="button" id="hw_day">Day</button>
              <button class="btn sm sec" type="button" id="hw_night">Night</button>
            </div>
          </div>
          <div class="cell">
            <div class="grow"><p class="title">IR &amp; White LEDs / Siren</p><p class="subt" id="hw_led_st">IR 0% · White 0%</p></div>
            <div class="ag">
              <button class="btn sm sec" type="button" id="hw_ir_tog">IR LED</button>
              <button class="btn sm sec" type="button" id="hw_wh_tog">Floodlight</button>
              <button class="btn sm danger" type="button" id="hw_siren">Siren</button>
            </div>
          </div>
          <div class="cell">
            <div class="grow"><p class="title">Front Buttons &amp; Events</p><p class="subt" id="hw_btn_st">Btn 1 (PB22): Event / 2s = Floodlight · Btn 2 (PB19): Event / 2s = Siren</p></div>
            <span class="subt" id="hw_btn_ev" style="font-variant-numeric:tabular-nums">No events yet</span>
          </div>
          <div class="cell">
            <div class="grow"><p class="title">Camera Lens QR Scanner</p><p class="subt" id="hw_qr_st">Idle — automatic in Setup Mode, or click Scan Wi-Fi QR / Read QR and hold QR 15–35 cm from lens</p></div>
            <div class="ag">
              <button class="btn sm sec" type="button" id="hw_qr_wifi">Scan Wi-Fi QR</button>
              <button class="btn sm sec" type="button" id="hw_qr_read">Read QR</button>
              <button class="btn sm sec" type="button" id="hw_qr_stop" hidden>Stop</button>
            </div>
          </div>
        </div>
        <p id="msg_hw" class="msg" role="status"></p>
      </section>

"""

T23_HW_CARD_JS = """
// ---- O-KAM QC6 Dual-Lens & Hardware (/api/hw) + Front Button Events (/api/events)
let hwState = { lens: 0, ircut: 'day', ir_led: 0, white_led: 0, siren: 0 };
let hwGen = 0, hwBusy = false, sirenT = 0, btnLastSeq = -1, btnBusy = false;
function applyHw(h) {
  if (!h || !h.ok) return;
  hwState = h;
  const lv = Number(h.lens) || 0;
  if ($('hw_lens_st')) $('hw_lens_st').textContent = lv === 3 ? 'Top / Bottom (Lens 0 Top · Lens 1 Bottom)'
    : (lv === 2 ? 'Side-by-Side (Left / Right)' : (lv === 1 ? 'Lens 1 (Fixed Bottom)' : 'Lens 0 (PTZ Top)'));
  for (let i = 0; i < 4; i++) {
    const pb = $('plens' + i);
    if (pb) pb.setAttribute('aria-pressed', lv === i ? 'true' : 'false');
  }
  if ($('vstage')) $('vstage').classList.toggle('stacked', lv === 3);
  if ($('hw_ir_st')) $('hw_ir_st').textContent = h.ircut === 'night' ? 'Night (IR Pass)' : 'Day (IR-Cut In)';
  if ($('hw_led_st')) $('hw_led_st').textContent = 'IR ' + (h.ir_led || 0) + '% · White ' + (h.white_led || 0) + '%' + (h.siren ? ' · Siren ON' : '') + (typeof h.ldr_raw === 'number' && h.ldr_raw >= 0 ? ' · LDR ' + h.ldr_raw : '');
}
async function loadHw() {
  if (authReloading || Date.now() < authBackoffUntil) return;
  const gen = ++hwGen;
  const h = await get('/api/hw');
  if (gen === hwGen && h) applyHw(h);
}
async function pollBtnEvents() {
  if (document.hidden || authReloading || Date.now() < authBackoffUntil || btnBusy) return;
  btnBusy = true;
  let ev;
  try { ev = await get('/api/events'); } finally { btnBusy = false; }
  if (!ev || !ev.buttons) return;
  const b = ev.buttons;
  if (b.last && $('hw_btn_ev')) {
    const l = b.last;
    const act = l.press === 'long' ? ('2s hold → ' + l.action) : ('short (' + l.held_ms + ' ms)');
    $('hw_btn_ev').textContent = 'Btn ' + l.button + ' ' + act + ' · #' + l.seq;
  }
  if (btnLastSeq >= 0 && b.seq > btnLastSeq && b.last) {
    const l = b.last;
    const msg = l.press === 'long'
      ? ('Front Button ' + l.button + ' (2s hold): ' + l.action + ' triggered')
      : ('Front Button ' + l.button + ' pressed (' + l.held_ms + ' ms)');
    say('msg_hw', { ok: true }, msg);
    if (l.press === 'long') {
      loadHw();
      if (l.action === 'siren') { clearTimeout(sirenT); sirenT = setTimeout(() => { sirenT = 0; loadHw(); }, 3600); }
    }
  }
  btnLastSeq = b.seq || 0;
}
async function setHw(cmd, val, label) {
  if (hwBusy) return null;
  hwBusy = true;
  const gen = ++hwGen;
  const ids = ['hw_lens0', 'hw_lens1', 'hw_lens2', 'hw_lens3', 'plens0', 'plens1', 'plens2', 'plens3', 'hw_day', 'hw_night', 'hw_ir_tog', 'hw_wh_tog', 'hw_siren'];
  ids.forEach(id => { if ($(id)) $(id).disabled = true; });
  let j;
  try { j = await post('/api/hw', { cmd, val: String(val) }); }
  finally { hwBusy = false; ids.forEach(id => { if ($(id)) $(id).disabled = false; }); }
  if (gen === hwGen && j && j.ok) applyHw(j);
  const msg = (cmd === 'siren' && j && j.ok) ? (j.siren ? 'Siren active (3s)' : 'Siren stopped') : label;
  say('msg_hw', j, msg);
  return j;
}
if ($('hw_lens0')) $('hw_lens0').onclick = () => setHw('lens', 0, 'Switched to Lens 0 (PTZ Top)');
if ($('hw_lens1')) $('hw_lens1').onclick = () => setHw('lens', 1, 'Switched to Lens 1 (Fixed Bottom)');
if ($('hw_lens2')) $('hw_lens2').onclick = () => setHw('lens', 2, 'Switched to Side-by-Side (Left / Right)');
if ($('hw_lens3')) $('hw_lens3').onclick = () => setHw('lens', 3, 'Switched to Top / Bottom (Stacked)');
if ($('plens0')) $('plens0').onclick = () => setHw('lens', 0, 'Switched to Lens 0 (PTZ Top)');
if ($('plens1')) $('plens1').onclick = () => setHw('lens', 1, 'Switched to Lens 1 (Fixed Bottom)');
if ($('plens2')) $('plens2').onclick = () => setHw('lens', 2, 'Switched to Side-by-Side (Left / Right)');
if ($('plens3')) $('plens3').onclick = () => setHw('lens', 3, 'Switched to Top / Bottom (Stacked)');
if ($('hw_day')) $('hw_day').onclick = () => setHw('ircut', 'day', 'IR-Cut set to Day');
if ($('hw_night')) $('hw_night').onclick = () => setHw('ircut', 'night', 'IR-Cut set to Night');
if ($('hw_ir_tog')) $('hw_ir_tog').onclick = () => setHw('ir_led', (hwState.ir_led || 0) > 0 ? 0 : 100, (hwState.ir_led || 0) > 0 ? 'IR LED off' : 'IR LED 100%');
if ($('hw_wh_tog')) $('hw_wh_tog').onclick = () => setHw('white_led', (hwState.white_led || 0) > 0 ? 0 : 100, (hwState.white_led || 0) > 0 ? 'Floodlight off' : 'Floodlight 100%');
if ($('hw_siren')) $('hw_siren').onclick = async () => {
  clearTimeout(sirenT); sirenT = 0;
  const on = !(hwState.siren);
  const j = await setHw('siren', on ? 'on' : 'off', on ? 'Siren active (3s)' : 'Siren stopped');
  if (j && j.ok && j.siren) sirenT = setTimeout(() => { sirenT = 0; loadHw(); }, 3600);
};
loadHw();
pollBtnEvents();
setInterval(pollBtnEvents, 2000);

// ---- Camera Lens QR Quick Setup & Reader (/api/qr/status, /api/qr)
let qrPollT = 0, qrBusy = false, qrLastTs = 0;
function safeQrText(t) {
  return String(t || '').replace(/([;:]P:)[^;]+/i, '$1••••••••');
}
function applyQr(q) {
  const stEl = $('hw_qr_st'), bW = $('hw_qr_wifi'), bR = $('hw_qr_read'), bS = $('hw_qr_stop');
  if (!stEl || !q) return;
  const scanning = !!q.scanning;
  if (bW) bW.disabled = qrBusy;
  if (bR) bR.disabled = qrBusy;
  if (bS) { bS.hidden = !scanning; bS.disabled = qrBusy; }
  const isNewDecode = !!(q.decoded && q.last_ts && q.last_ts !== qrLastTs);
  if (isNewDecode) {
    qrLastTs = q.last_ts;
    if (q.last_ssid) {
      const m = 'Wi-Fi QR decoded (“' + q.last_ssid + '”) — joining network…';
      say('msg_hw', { ok: true }, m);
      toast(m);
    } else if (q.last_text) {
      const m = 'Decoded QR: ' + safeQrText(q.last_text);
      say('msg_hw', { ok: true }, m);
      toast('QR code decoded!');
    }
  }
  if (scanning) {
    const dim = (q.width && q.height) ? (' · ' + q.width + '×' + q.height) : '';
    const mode = q.mode === 'reader' ? 'any QR code' : 'Wi-Fi QR';
    stEl.textContent = 'Scanning lens for ' + mode + ' (frame ' + (q.frames || 0) + dim + ')…';
    if (!qrPollT) qrPollT = setTimeout(() => { qrPollT = 0; loadQr(); }, 800);
    return;
  }
  clearTimeout(qrPollT); qrPollT = 0;
  if (q.decoded && q.last_ssid) {
    stEl.textContent = 'Wi-Fi QR decoded (“' + q.last_ssid + '”) — joining network…';
  } else if (q.decoded && q.last_text) {
    stEl.textContent = 'Decoded QR: ' + safeQrText(q.last_text);
  } else {
    stEl.textContent = 'Idle — automatic in Setup Mode, or click Scan Wi-Fi QR / Read QR and hold QR 15–35 cm from lens';
  }
}
async function loadQr() {
  if (document.hidden || authReloading || Date.now() < authBackoffUntil) return;
  const q = await get('/api/qr/status');
  if (q) applyQr(q);
}
async function startQrScan(action) {
  if (qrBusy) return;
  qrBusy = true;
  if ($('hw_qr_wifi')) $('hw_qr_wifi').disabled = true;
  if ($('hw_qr_read')) $('hw_qr_read').disabled = true;
  if ($('hw_qr_stop')) $('hw_qr_stop').disabled = true;
  let j;
  try { j = await post('/api/qr', { action }); }
  finally { qrBusy = false; }
  if (j && j.ok) {
    say('msg_hw', j, action === 'stop' ? 'QR scanner stopped' : (action === 'read_any' ? 'Hold any QR code 15–35 cm from the lens (180s)' : 'Hold a Wi-Fi QR code 15–35 cm from the lens (180s)'));
    clearTimeout(qrPollT); qrPollT = 0;
    setTimeout(loadQr, 350);
  } else {
    say('msg_hw', j || { error: 'QR scanner failed' });
    await loadQr();
  }
}
if ($('hw_qr_wifi')) $('hw_qr_wifi').onclick = () => startQrScan('scan_wifi');
if ($('hw_qr_read')) $('hw_qr_read').onclick = () => startQrScan('read_any');
if ($('hw_qr_stop')) $('hw_qr_stop').onclick = () => startQrScan('stop');
loadQr();
"""


def build_index_html() -> str:
    ref_index = REF / "index_v09.html"
    if not ref_index.is_file():
        raise SystemExit(f"ERROR: upstream template not found: {ref_index}")
    src = ref_index.read_text(encoding="utf-8").replace("\r\n", "\n")

    # 1. Platform branding, 16:9 GC1084 geometry, stream labels, and process names (strict exact matching)
    exact_subs: list[tuple[str, str, str, int]] = [
        ("title", "<title>cctv-sd camera</title>", "<title>open-t23-dual camera</title>", 1),
        ("stage_ratio", "aspect-ratio:4/3;max-height:480px;", "aspect-ratio:16/9;max-height:540px;", 1),
        ("h1_title", "cctv-sd camera</h1>", "open-t23-dual camera</h1>", 1),
        ("side_brand", ">cctv-sd</p>", ">open-t23-dual</p>", 1),
        ("default_name", "const name = s.name || 'cctv-sd';", "const name = s.name || 'open-t23-dual';", 1),
        ("doc_title", "document.title = name + ' · cctv-sd camera';", "document.title = name + ' · open-t23-dual';", 1),
        ("ui_ver", "const UI_VER = 'v0.10-fuss';", "const UI_VER = 'v1.0';", 1),
        ("stream_sub_hdr", "Viewing · 960 × 720", "Sub · 640 × 368", 1),
        ("stream_hd_hdr", "Detail · HD", "Main · 1280 × 720 (HD)", 1),
        ("btn_sd", "View 960×720", "Sub 640×368", 3),
        ("btn_hd", '<button id="mhd" type="button" aria-pressed="false">Detail HD</button>',
         '<button id="mhd" type="button" aria-pressed="false">Main 1280×720</button>', 1),
        ("fc_hd_opt", "Detail HD (2304×1728)", "Main HD (1280×720)", 2),
        ("connecting_sd", "'960×720'", "'640×368'", 1),
        ("ota_target", "'X-OTA-Target': 'swann-se3kpt'", "'X-OTA-Target': 'open-t23-dual'", 1),
        ("proc_both", "running (vf-capture + vf-rtspd)", "running (t23-capture + vf-rtspd)", 1),
        ("proc_up", "vf-capture up", "t23-capture up", 1),
        ("proc_stopped", "vf-capture stopped", "t23-capture stopped", 1),
    ]
    for label, old, new, cnt in exact_subs:
        src = replace_exact(src, old, new, label, count=cnt)

    # 2. Inject 360° Room Panorama CSS/SVG/button + O-KAM QC6 Dual-Lens & Hardware card + JS
    src = replace_exact(
        src,
        "</style>",
        "\n.stage.stacked{aspect-ratio:8/9;max-height:660px;max-width:600px;margin:0 auto}\n"
        "@media(max-width:600px){.stage.stacked{max-width:100%;max-height:76vh}}\n"
        ".pbar{flex-wrap:wrap;gap:8px}\n"
        ".seg-lens{width:auto;min-width:0}\n"
        ".seg-lens button{padding:0 10px;white-space:nowrap}\n"
        ".view.pano-hd{display:block!important;position:fixed!important;left:-9999px;top:0;width:320px;height:180px;opacity:0;pointer-events:none;overflow:hidden;z-index:-1}\n"
        + PANO_CSS
        + "\n</style>",
        "inject_pano_and_stacked_css",
    )
    src = replace_exact(
        src,
        '  <symbol id="i-cloud" viewBox="0 0 24 24"><path d="M6.5 18.5h11a4 4 0 0 0 .8-7.9A5.5 5.5 0 0 0 7.7 9 3.8 3.8 0 0 0 6.5 18.5z"/></symbol>\n</svg>',
        '  <symbol id="i-cloud" viewBox="0 0 24 24"><path d="M6.5 18.5h11a4 4 0 0 0 .8-7.9A5.5 5.5 0 0 0 7.7 9 3.8 3.8 0 0 0 6.5 18.5z"/></symbol>\n'
        + PANO_SVG_SYMBOLS + "\n</svg>",
        "inject_pano_svg_symbols",
    )
    src = replace_exact(
        src,
        '          <div class="seg" style="width:auto;min-width:210px" role="group" aria-label="Stream quality">\n'
        '            <button id="msd" type="button" aria-pressed="true">Sub 640×368</button>\n'
        '            <button id="mhd" type="button" aria-pressed="false">Main 1280×720</button>\n'
        '          </div>\n'
        '          <div class="ag">\n'
        '            <button class="btn sm sec" id="bsnap" type="button">Snapshot</button>\n',
        '          <div class="seg" style="width:auto;min-width:190px" role="group" aria-label="Stream quality">\n'
        '            <button id="msd" type="button" aria-pressed="true">Sub</button>\n'
        '            <button id="mhd" type="button" aria-pressed="false">Main HD</button>\n'
        '          </div>\n'
        '          <div class="seg seg-lens" role="group" aria-label="Active lens">\n'
        '            <button id="plens0" type="button" aria-pressed="true" title="Top PTZ Camera">Lens 0</button>\n'
        '            <button id="plens1" type="button" aria-pressed="false" title="Bottom Fixed Camera">Lens 1</button>\n'
        '            <button id="plens2" type="button" aria-pressed="false" title="Side-by-Side (Left / Right)">Side-by-Side</button>\n'
        '            <button id="plens3" type="button" aria-pressed="false" title="Top / Bottom (Stacked)">Top / Bottom</button>\n'
        '          </div>\n'
        '          <div class="ag">\n'
        '            <a class="btn sm sec" id="bpano" href="#pano" style="text-decoration:none">360° Room</a>\n'
        '            <button class="btn sm sec" id="bsnap" type="button">Snapshot</button>\n',
        "inject_live_lens_switcher_and_pano_btn",
    )
    src = replace_exact(
        src,
        '      <section>\n        <h2 class="hdr">Video streams &amp; Non-Vendor Endpoints</h2>',
        T23_HW_CARD_HTML + '      <section>\n        <h2 class="hdr">Video streams &amp; Local Endpoints</h2>',
        "inject_hw_card_html",
    )
    src = replace_exact(
        src,
        "route(); refresh(); loadConfig(); loadPresets(); debug();",
        PANO_JS + "\n" + T23_HW_CARD_JS + "\ncfgReady = loadConfig(); route(); refresh(); loadPresets(); debug();",
        "inject_pano_and_hw_card_js",
    )

    # 3. Prune dead Swann-only UI controls (VF/Raw Open-ISP/MIS4001, tracking/highlight, ptz_calibrate, #i-bulb, pending, SWIFI sentinel)
    src = replace_exact(
        src,
        '  <symbol id="i-bulb" viewBox="0 0 24 24"><path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/></symbol>\n',
        '',
        "remove_unused_bulb_icon",
    )
    src = replace_exact(
        src,
        '    <!-- ===================================================== VENDOR-FREE (VF) -->\n'
        '    <section class="view" id="v_vf" aria-label="Vendor-Free Controls" hidden>\n'
        '      <h1 class="large">Non-Vendor / VF Controls</h1>\n'
        '      <div class="card">\n'
        '        <span class="badge"><svg class="ic" aria-hidden="true" style="width:22px;height:22px"><use href="#i-spark"/></svg></span>\n'
        '        <div style="display:flex;flex-direction:column;gap:4px">\n'
        '          <p style="font-weight:600" id="vf_t">Checking media stack…</p>\n'
        '          <p class="subt" id="vf_sub">Live ISP/IR day-night, VENC bitrates/QP, hardware JPEG snapshots, audio gain/volume, and NPU settings (<code>vf.conf</code> / <code>capture.conf</code>).</p>\n'
        '        </div>\n'
        '      </div>\n'
        '      <section>\n'
        '        <h2 class="hdr">Zero-ISP Raw Open-ISP Mode (Port 9000)</h2>\n'
        '        <div class="group">\n'
        '          <div class="cell">\n'
        '            <div class="grow">\n'
        '              <p class="title">Raw Open-ISP Mode (port 9000)</p>\n'
        '              <p class="subt" id="rawisp_st">Off — normal H.264 / RTSP streaming active</p>\n'
        '            </div>\n'
        '            <button type="button" class="sw" id="rawisp_sw" role="switch" aria-checked="false" aria-label="Raw Open-ISP Mode (port 9000)"></button>\n'
        '          </div>\n'
        '          <div class="cell" id="rawisp_row" hidden>\n'
        '            <div class="grow">\n'
        '              <p class="title">PC Open-ISP command (10-bit GRBG Bayer)</p>\n'
        '              <p class="mono" id="rawisp_cmd"></p>\n'
        '            </div>\n'
        '            <button type="button" class="iconbtn" id="rawisp_copy" aria-label="Copy Open-ISP command"><svg class="ic" aria-hidden="true"><use href="#i-copy"/></svg></button>\n'
        '          </div>\n'
        '        </div>\n'
        '        <p class="foot">Stops normal H.264 / RTSP streaming to give <code>cam-rawcap</code> exclusive access to the MIS4001 sensor on TCP port 9000 (authenticated with a one-time session token). Turn Off to resume normal video instantly.</p>\n'
        '        <p class="msg" id="msg_rawisp" role="status"></p>\n'
        '      </section>\n'
        '      <div id="vf_body" style="display:flex;flex-direction:column;gap:16px"></div>\n'
        '      <p class="msg" id="msg_vf" role="status"></p>\n'
        '    </section>\n\n',
        PANO_VIEW_HTML + '\n\n',
        "replace_vf_section_with_pano_html",
    )
    src = replace_exact(
        src,
        "// ---- VF controls\n"
        "const VF_FIELDS = [\n"
        "  ['isp.daynight', 'Day / Night IR', 'enum', ['auto', 'day', 'night']],\n"
        "  ['isp.brightness', 'Exposure brightness (-100..100)', 'int', [-100, 100]],\n"
        "  ['isp.awb', 'White balance', 'enum', ['auto', 'daylight', 'cloudy', 'incandescent', 'fluorescent', 'hold']],\n"
        "  ['isp.mains_hz', 'Anti-flicker (Hz)', 'enum', ['50', '60']],\n"
        "  ['isp.mirror', 'Mirror image', 'bool', null],\n"
        "  ['isp.flip', 'Flip upside down', 'bool', null],\n"
        "  ['osd.label', 'Video watermark / OSD text', 'str', 32],\n"
        "  ['osd.time', 'Date / time watermark', 'bool', null],\n"
        "  ['venc.main.bitrate', 'Main bitrate (kbit/s)', 'int', [256, 8192]],\n"
        "  ['venc.view.bitrate', 'View bitrate (kbit/s)', 'int', [128, 4096]],\n"
        "  ['jpeg.fps', 'Hardware JPEG fps (0=off)', 'int', [0, 5]],\n"
        "  ['jpeg.quality', 'JPEG quality (10-99)', 'int', [10, 99]],\n"
        "  ['audio.mic', 'Microphone', 'bool', null],\n"
        "  ['audio.spk_volume', 'Speaker volume (0-100)', 'int', [0, 100]],\n"
        "  ['audio.talk', 'Accept talk-back', 'bool', null],\n"
        "  ['npu.enable', 'NPU object detection', 'bool', null],\n"
        "  ['npu.motion', 'Motion detection', 'bool', null]\n"
        "];\n"
        "// what is not set in vf.conf is shown with its default (GET /api/vf/config \"defaults\"), and only what the user\n"
        "// changed is sent: saving one setting must never write another one (npu.enable=0, audio.mic=0, ...)\n"
        "async function loadVf() {\n"
        "  const s = await get('/api/vf/status'), c = await get('/api/vf/config');\n"
        "  const isVf = s && s.mode === 'vf';\n"
        "  $('vf_t').textContent = isVf ? 'Vendor-free stack (vf) ACTIVE' : 'Vendor app mode (controls apply in vf boots)';\n"
        "  const vals = (c && c.values) || {}, defs = (c && c.defaults) || {};\n"
        "  if (!c || !c.defaults) { $('vf_body').replaceChildren(); say('msg_vf', { error: 'The settings could not be read' }); return; }\n"
        "  let h = '<div class=\"group\">';\n"
        "  const shown = {};\n"
        "  for (const [k, label, t, arg] of VF_FIELDS) {\n"
        "    if (defs[k] === undefined) continue;                     // not a setting of this firmware\n"
        "    const v = String(vals[k] !== undefined ? vals[k] : defs[k]);\n"
        "    shown[k] = v;\n"
        "    let ctrl = t === 'enum'\n"
        "      ? '<select class=\"field vfi\" data-k=\"' + k + '\" aria-label=\"' + esc(label) + '\">' + arg.map(x => '<option value=\"' + x + '\"' + (v === x ? ' selected' : '') + '>' + x + '</option>').join('') + '</select>'\n"
        "      : t === 'bool'\n"
        "      ? '<button class=\"sw vfs' + (v === '1' ? ' on' : '') + '\" type=\"button\" role=\"switch\" aria-checked=\"' + (v === '1') + '\" aria-label=\"' + esc(label) + '\" data-k=\"' + k + '\" data-v=\"' + (v === '1' ? 1 : 0) + '\"></button>'\n"
        "      : t === 'str'\n"
        "      ? '<input type=\"text\" class=\"field vfi\" data-k=\"' + k + '\" aria-label=\"' + esc(label) + '\" maxlength=\"' + arg + '\" placeholder=\"Empty = none\" value=\"' + esc(v) + '\">'\n"
        "      : '<input type=\"number\" class=\"field vfi\" data-k=\"' + k + '\" aria-label=\"' + esc(label) + '\" min=\"' + arg[0] + '\" max=\"' + arg[1] + '\" value=\"' + esc(v) + '\">';\n"
        "    h += '<div class=\"cell\"><div class=\"grow\"><p class=\"title\">' + esc(label) + '</p><p class=\"mono\">' + k + (vals[k] === undefined ? ' · default' : '') + '</p></div>' + ctrl + '</div>';\n"
        "  }\n"
        "  h += '</div><button type=\"button\" class=\"btn\" id=\"vf_save\">Save VF Settings</button>';\n"
        "  $('vf_body').innerHTML = h;\n"
        "  $('vf_body').querySelectorAll('.vfs').forEach(b => b.onclick = () => { const on = b.dataset.v != 1; b.classList.toggle('on', on); b.setAttribute('aria-checked', on ? 'true' : 'false'); b.dataset.v = on ? 1 : 0; });\n"
        "  $('vf_save').onclick = async () => {\n"
        "    const d = {};\n"
        "    $('vf_body').querySelectorAll('.vfi').forEach(e => { if ((e.type === 'text' || e.value !== '') && e.value !== shown[e.dataset.k]) d[e.dataset.k] = e.value; });\n"
        "    $('vf_body').querySelectorAll('.vfs').forEach(e => { if (String(e.dataset.v) !== shown[e.dataset.k]) d[e.dataset.k] = e.dataset.v; });\n"
        "    if (!Object.keys(d).length) { say('msg_vf', { ok: true }, 'Nothing changed'); return; }\n"
        "    const j = await post('/api/vf/config', d);\n"
        "    say('msg_vf', j, 'Saved: ' + Object.keys(d).join(', '));\n"
        "    if (j.ok) Object.assign(shown, d);\n"
        "  };\n"
        "}\n"
        "function applyRawIsp(r) {\n"
        "  const avail = !!(r && r.available), on = !!(r && r.active);\n"
        "  setSwitch('rawisp_sw', on);\n"
        "  $('rawisp_sw').disabled = !avail;\n"
        "  const locH = (typeof location !== 'undefined' && location.hostname && location.hostname !== 'localhost' && location.hostname !== '127.0.0.1') ? location.hostname : '';\n"
        "  const dbgIp = (dbg && dbg.ip && dbg.ip !== '127.0.0.1' && dbg.ip !== '0.0.0.0') ? dbg.ip : '';\n"
        "  const host = locH || dbgIp || '192.168.1.114';\n"
        "  const port = (r && r.port) || 9000;\n"
        "  $('rawisp_st').textContent = (!r && cfg && cfg.auth_enabled === false) ? 'Set a camera password first (Settings → Password)'\n"
        "    : !avail ? 'Not installed on this firmware'\n"
        "    : on ? ('ACTIVE on ' + host + ':' + port + ' (normal H.264 paused)')\n"
        "    : 'Off — normal H.264 / RTSP streaming active';\n"
        "  $('rawisp_row').hidden = !on;\n"
        "  $('rawisp_cmd').textContent = on ? ('python raw_server.py --source tcp://' + host + ':' + port + (r.token ? ' --auth-token ' + r.token : '') + ' --port 8090') : '';\n"
        "}\n"
        "async function loadRawIsp() {\n"
        "  const r = await get('/api/rawisp');\n"
        "  applyRawIsp(r);\n"
        "}\n"
        "$('rawisp_copy').onclick = () => { if ($('rawisp_cmd').textContent) copyText($('rawisp_cmd').textContent); };\n"
        "$('rawisp_sw').onclick = async () => {\n"
        "  const want = $('rawisp_sw').dataset.v != 1;\n"
        "  if (want && !await ask('Switch to Raw Open-ISP Mode (port 9000)? This pauses normal H.264 / RTSP live preview until you turn it back off.', 'Start Raw Mode', false)) return;\n"
        "  $('rawisp_sw').disabled = true;\n"
        "  say('msg_rawisp', { ok: true }, want ? 'Stopping video and starting port 9000…' : 'Stopping raw capture and resuming H.264…');\n"
        "  const j = await post('/api/rawisp', { action: want ? 'start' : 'stop' });\n"
        "  say('msg_rawisp', j, want ? 'Raw Open-ISP Mode active on port 9000' : 'Resumed normal H.264 streaming');\n"
        "  if (j && j.ok) applyRawIsp(j); else await loadRawIsp();\n"
        "};\n\n",
        "",
        "remove_vf_rawisp_js",
    )
    src = replace_exact(src, "const pending = {};\n", "", "remove_dead_pending")
    src = replace_exact(
        src,
        "  $('label').value = c.label === 'SWIFI SE3KPT' ? '' : (c.label || '');\n"
        "  $('eyebrow').textContent = c.label && c.label !== 'SWIFI SE3KPT' ? c.label : '';\n",
        "  $('label').value = c.label || '';\n"
        "  $('eyebrow').textContent = c.label || '';\n",
        "remove_swifi_label_sentinel_load",
    )
    src = replace_exact(
        src,
        "  $('side_sub').textContent = [cfg.label && cfg.label !== 'SWIFI SE3KPT' ? cfg.label : '', d.ip].filter(Boolean).join(' · ');",
        "  $('side_sub').textContent = [cfg.label || '', d.ip].filter(Boolean).join(' · ');",
        "remove_swifi_label_sentinel_side",
    )
    src = replace_exact(
        src,
        "function route() {\n"
        "  let r = (location.hash || '#live').slice(1);\n"
        "  if (!VIEWS.includes(r) && !PANELS[r]) r = 'live';\n"
        "  const panel = PANELS[r] ? r : (r === 'settings' && wide.matches ? 'camera' : '');\n"
        "  const view = panel || r === 'settings' ? 'settings' : r;\n"
        "  curView = view;\n"
        "  for (const v of VIEWS) $('v_' + v).hidden = v !== view;\n"
        "  for (const p in PANELS) $('p_' + p).hidden = wide.matches && view === 'settings' && p !== panel;\n"
        "  $('settings_title').textContent = wide.matches && panel ? PANELS[panel] : 'Settings';\n"
        "  const cur = wide.matches ? (panel || view) : view;\n"
        "  document.querySelectorAll('[data-route]').forEach(a => {\n"
        "    const on = a.dataset.route === cur; a.classList.toggle('sel', on);\n"
        "    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');\n"
        "  });\n"
        "  if (!wide.matches && panel) $('p_' + panel).scrollIntoView(); else window.scrollTo(0, 0);\n"
        "  if (view === 'settings') { loadSsh(); loadFussCam(); }\n"
        "  if (view === 'vf') { loadVf(); loadRawIsp(); }\n"
        "  if (view === 'system') loadOta();\n"
        "  syncMedia();\n"
        "}",
        "function route() {\n"
        "  const prevView = curView;\n"
        "  let r = (location.hash || '#live').slice(1);\n"
        "  if (!VIEWS.includes(r) && !PANELS[r]) r = 'live';\n"
        "  const panel = PANELS[r] ? r : (r === 'settings' && wide.matches ? 'camera' : '');\n"
        "  const view = panel || r === 'settings' ? 'settings' : r;\n"
        "  curView = view;\n"
        "  for (const v of VIEWS) $('v_' + v).hidden = v !== view;\n"
        "  for (const p in PANELS) $('p_' + p).hidden = wide.matches && view === 'settings' && p !== panel;\n"
        "  $('settings_title').textContent = wide.matches && panel ? PANELS[panel] : 'Settings';\n"
        "  const cur = wide.matches ? (panel || view) : view;\n"
        "  document.querySelectorAll('[data-route]').forEach(a => {\n"
        "    const on = a.dataset.route === cur; a.classList.toggle('sel', on);\n"
        "    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');\n"
        "  });\n"
        "  if (!wide.matches && panel) $('p_' + panel).scrollIntoView(); else window.scrollTo(0, 0);\n"
        "  if (prevView === 'live' && view !== 'live' && typeof stopPtzKeepalive === 'function') stopPtzKeepalive();\n"
        "  if (prevView === 'pano' && view !== 'pano' && typeof PANO !== 'undefined') PANO.onLeave();\n"
        "  if (view === 'pano' && typeof PANO !== 'undefined') PANO.onEnter();\n"
        "  if (view === 'settings') { (cfgReady || Promise.resolve()).then(() => { if (curView === 'settings') { loadSsh(); loadFussCam(); } }); }\n"
        "  if (view === 'system') loadOta();\n"
        "  syncMedia();\n"
        "}",
        "route_pano_and_settings_wait_cfg",
    )
    src = replace_exact(
        src,
        '      <a class="nav" href="#vf" data-route="vf"><span class="tile" style="background:#AF52DE"><svg class="ic" aria-hidden="true"><use href="#i-spark"/></svg></span>Non-Vendor / VF</a>\n',
        '      <a class="nav" href="#pano" data-route="pano"><span class="tile" style="background:#00C7BE"><svg class="ic" aria-hidden="true"><use href="#i-pano"/></svg></span>360° Room View</a>\n',
        "replace_nav_vf_with_pano_sidebar",
    )
    src = replace_exact(
        src,
        '    <a class="tab" href="#vf" data-route="vf"><svg class="ic" aria-hidden="true"><use href="#i-spark"/></svg>VF</a>\n',
        '    <a class="tab" href="#pano" data-route="pano"><svg class="ic" aria-hidden="true"><use href="#i-pano"/></svg>360°</a>\n',
        "replace_nav_vf_with_pano_tabbar",
    )
    src = replace_exact(
        src,
        "const VIEWS = ['live', 'vf', 'settings', 'system', 'debug'];",
        "const VIEWS = ['live', 'pano', 'settings', 'system', 'debug'];",
        "views_with_pano",
    )
    src = replace_exact(
        src,
        '      <section>\n'
        '        <h2 class="hdr">Smart features &amp; Detected now</h2>\n'
        '        <div class="group">\n'
        '          <div class="cell"><div class="grow"><p class="title">Auto-tracking</p><p class="subt">Turns to follow a person</p></div><button type="button" class="sw" id="tracking" role="switch" aria-checked="false" aria-label="Auto-tracking"></button></div>\n'
        '          <div class="cell"><div class="grow"><p class="title">Detection boxes</p><p class="subt">Draws a box around people in the video</p></div><button type="button" class="sw" id="highlight" role="switch" aria-checked="false" aria-label="Detection boxes"></button></div>\n'
        '          <div class="chips" id="ev" aria-live="polite" style="border-top:1px solid var(--sep)"></div>\n'
        '        </div>\n'
        '        <p class="foot">Changing tracking or boxes restarts the video for about a minute. Fall and presence come from an external sensor, when one is connected.</p>\n'
        '      </section>',
        '      <section>\n'
        '        <h2 class="hdr">Detected now &amp; ONVIF Events</h2>\n'
        '        <div class="group">\n'
        '          <div class="chips" id="ev" aria-live="polite"></div>\n'
        '        </div>\n'
        '        <p class="foot">Live ONVIF DigitalInput states (front buttons and optional external events).</p>\n'
        '      </section>',
        "hide_swann_tracking_highlight_html",
    )
    src = replace_exact(
        src,
        "  if (!pending.tracking) setSwitch('tracking', s.tracking == 1);\n"
        "  if (!pending.highlight) setSwitch('highlight', s.highlight == 1);\n",
        "",
        "remove_swann_tracking_highlight_refresh",
    )
    src = replace_exact(
        src,
        "for (const k of ['tracking', 'highlight']) $(k).onclick = async () => {\n"
        "  const want = $(k).dataset.v != 1; pending[k] = 1; setSwitch(k, want); $(k).disabled = true;\n"
        "  const j = await post('/api/config', { [k]: want ? 1 : 0 });\n"
        "  if (!j.ok) { toast(j.error || 'failed'); setSwitch(k, !want); }\n"
        "  setTimeout(() => { pending[k] = 0; $(k).disabled = false; refresh(); }, 1500);\n"
        "};\n",
        "",
        "remove_swann_tracking_highlight_clicks",
    )
    src = replace_exact(
        src,
        '          <div class="cell"><span class="tile" style="background:#3A3A3C"><svg class="ic" aria-hidden="true"><use href="#i-restart"/></svg></span><label class="lbl" for="ptz_calibrate">Boot PTZ calibration</label><select id="ptz_calibrate" class="field"><option value="auto">onvifd (auto)</option><option value="app">vendor app (app)</option><option value="off">disabled (off)</option></select></div>\n',
        '',
        "hide_ptz_calibrate_row",
    )
    src = replace_exact(
        src,
        "  $('ptz_calibrate').value = c.ptz_calibrate || 'auto';\n",
        "",
        "remove_ptz_calibrate_load",
    )
    src = replace_exact(
        src,
        '<p class="foot">Point any AI agent, MCP bridge, or Swagger client at <b>/openapi.json</b> to discover PTZ, live video/audio/talk, watermark, VF ISP, Raw Open-ISP, NVR adoption, and OTA controls automatically.</p>',
        '<p class="foot">Point any AI agent, MCP bridge, or API client at <b>/openapi.json</b> to discover PTZ, 360° optics, live video/audio/talk, dual-lens/hardware, camera-lens QR setup, watermark, NVR adoption, and VP_OTA controls automatically.</p>',
        "fix_openapi_footnote",
    )

    # 4. Watermark toggle (replaces non-existent QC6 status LED)
    src = replace_exact(
        src,
        '<div class="cell"><span class="tile" style="background:#C98A00"><svg class="ic" aria-hidden="true"><use href="#i-bulb"/></svg></span>'
        '<div class="grow"><p class="title">Status light</p><p class="subt">Off keeps the camera dark at night</p></div>'
        '<button type="button" class="sw" id="led" role="switch" aria-checked="false" aria-label="Status light"></button></div>',
        '<div class="cell"><span class="tile" style="background:#E8710A"><svg class="ic" aria-hidden="true"><use href="#i-tag"/></svg></span>'
        '<div class="grow"><p class="title">Video watermark</p><p class="subt">Show live date/time and label at bottom-left of video</p></div>'
        '<button type="button" class="sw" id="watermark" role="switch" aria-checked="true" aria-label="Video watermark"></button></div>',
        "wm_row",
    )
    src = replace_exact(
        src,
        "The label (up to 24 characters) shows at the bottom left of the video. Changing the label or the time zone restarts the video for about a minute.",
        "The watermark shows the live date/time and label (up to 24 characters) at the bottom left of the video and updates within 1 second (no restart needed).",
        "cam_foot",
    )
    src = replace_exact(
        src,
        "for (const id of ['pan_invert', 'tilt_invert', 'led']) $(id).onclick = () => setSwitch(id, $(id).dataset.v != 1);",
        "for (const id of ['pan_invert', 'tilt_invert', 'watermark']) $(id).onclick = () => setSwitch(id, $(id).dataset.v != 1);",
        "sw_bind",
    )
    src = replace_exact(
        src,
        "setSwitch('led', c.led == 1); setSwitch('mediad', c.mediad !== 0);",
        "setSwitch('watermark', c.watermark !== 0); setSwitch('mediad', c.mediad !== 0);",
        "sw_load",
    )
    src = replace_exact(
        src,
        "const d = { name: nm, tz: $('tz').value, pan_invert: $('pan_invert').dataset.v, tilt_invert: $('tilt_invert').dataset.v, led: $('led').dataset.v };\n"
        "  if ($('ptz_calibrate').value !== (cfg.ptz_calibrate || 'auto')) d.ptz_calibrate = $('ptz_calibrate').value;\n"
        "  const lb = $('label').value.trim(), cur = cfg.label === 'SWIFI SE3KPT' ? '' : (cfg.label || '');\n"
        "  if (lb !== cur) d.label = lb;\n"
        "  say('msg_cam', await post('/api/config', d), d.label !== undefined || d.tz !== cfg.tz ? 'Saved. The video restarts in a moment.' : 'Saved');",
        "const d = { name: nm, tz: $('tz').value, pan_invert: $('pan_invert').dataset.v, tilt_invert: $('tilt_invert').dataset.v, watermark: $('watermark').dataset.v };\n"
        "  const lb = $('label').value.trim(), cur = cfg.label || '';\n"
        "  if (lb !== cur) d.label = lb;\n"
        "  say('msg_cam', await post('/api/config', d), 'Saved (watermark updates live)');",
        "sw_save",
    )

    # 5. Enable Web UI Wi-Fi OTA for VP_OTA mode (mtd2+mtd3+mtd4 up to 6.6 MiB)
    src = replace_exact(
        src,
        '      <section><h2 class="hdr">A/B read-only SquashFS &amp; Wi-Fi OTA</h2><div class="group">\n'
        '        <div class="cell"><p class="lbl grow">Running slot</p><p id="ota_slot" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><p class="lbl grow">Committed slot</p><p id="ota_active" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><p class="lbl grow">Trial / rollback</p><p id="ota_try" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><label class="lbl" for="ota_file">Slot image (.sq)</label><input type="file" id="ota_file" accept=".sq,.squashfs,.bin" style="max-width:62%;font-size:13px"></div>\n'
        '        <div class="cell"><label class="lbl" for="ota_sha">SHA-256</label><input id="ota_sha" class="field" maxlength="64" placeholder="64 hex chars (required for legacy mtd3)" autocapitalize="off" spellcheck="false"></div>\n'
        '        <div class="cell" style="justify-content:flex-end;gap:8px;flex-wrap:wrap">\n'
        '          <button class="btn sm sec" id="ota_commit" type="button" hidden>Confirm Slot</button>\n'
        '          <button class="btn sm sec" id="ota_switch" type="button">Switch A↔B</button>\n'
        '          <button class="btn sm" id="ota_upload" type="button">Flash Inactive Slot</button>\n'
        '        </div>\n'
        '      </div><p class="foot">In A/B Dual-Slot mode, writes only to the inactive 3,392 KiB read-only SquashFS slot with automatic rollback. In Legacy mtd3 mode, stages up to 2,048 KiB in RAM, verifies SquashFS + mandatory SHA-256 before erasing, verifies SPI NOR read-back, and reboots automatically. Requires a camera password.</p><p class="msg" id="msg_ota" role="status"></p></section>',
        '      <section><h2 class="hdr">Firmware Update (Wi-Fi OTA)</h2><div class="group">\n'
        '        <div class="cell"><p class="lbl grow">OTA Mode</p><p id="ota_slot" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><p class="lbl grow">Firmware</p><p id="ota_active" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><p class="lbl grow">Verification</p><p id="ota_try" style="color:var(--sub)">–</p></div>\n'
        '        <div class="cell"><label class="lbl" for="ota_file">VP_OTA image (.bin)</label><input type="file" id="ota_file" accept=".bin,.sq,.squashfs" style="max-width:62%;font-size:13px"></div>\n'
        '        <div class="cell"><label class="lbl" for="ota_sha">SHA-256 (optional)</label><input id="ota_sha" class="field" maxlength="64" placeholder="64 hex chars (verified if entered)" autocapitalize="off" spellcheck="false"></div>\n'
        '        <div class="cell" style="justify-content:flex-end;gap:8px;flex-wrap:wrap">\n'
        '          <button class="btn sm sec" id="ota_commit" type="button" hidden>Confirm Slot</button>\n'
        '          <button class="btn sm sec" id="ota_switch" type="button" hidden>Switch A↔B</button>\n'
        '          <button class="btn sm" id="ota_upload" type="button">Upload &amp; Flash Firmware</button>\n'
        '        </div>\n'
        '      </div><p class="foot">Upload a <code>VP_OTA_*.bin</code> image (up to 6.6 MiB). The camera stages it in RAM, verifies CRC-32, SquashFS headers, and optional SHA-256 before erasing SPI NOR, flashes <code>mtd4 → mtd3 → mtd2</code> (leaving U-Boot, kernel, and factory MAC/calibration <code>mtd5</code> untouched), and reboots automatically. Requires a camera password.</p><p class="msg" id="msg_ota" role="status"></p></section>',
        "ota_card_html",
    )
    src = replace_exact(
        src,
        "async function loadOta() {\n"
        "  const o = await get('/api/ota/status');\n"
        "  otaSt = o;\n"
        "  if (!o) { $('ota_slot').textContent = 'Unavailable'; $('ota_upload').disabled = true; $('ota_switch').disabled = true; return; }\n"
        "  const mode = o.ota_mode || (o.ab_mode ? 'ab_slots' : 'readonly');\n"
        "  const ab = mode === 'ab_slots', leg = mode === 'legacy_mtd3';\n"
        "  const maxB = o.max_ota_bytes || (ab ? 3473408 : leg ? 2097152 : 0);\n"
        "  $('ota_slot').textContent = ab\n"
        "    ? ('A/B Dual-Slot · Slot ' + String(o.running_slot).toUpperCase() + ' (' + Math.round(maxB / 1024) + ' KiB)')\n"
        "    : leg ? ('Legacy mtd3 · RAM-staged (' + Math.round(maxB / 1024) + ' KiB)')\n"
        "    : 'Read-only (OTA unavailable)';\n"
        "  $('ota_active').textContent = ab ? ('Slot ' + String(o.active_slot || 'a').toUpperCase()) : (o.fw_version || '—');\n"
        "  $('ota_try').textContent = ab\n"
        "    ? (o.try_slot ? ('Trial Slot ' + String(o.try_slot).toUpperCase() + ' (' + o.try_left + ' boots left)') : 'Committed (stable)')\n"
        "    : (leg ? 'Single-slot (SHA-256 required, auto-reboots)' : '—');\n"
        "  $('ota_commit').hidden = !(ab && o.try_slot && o.try_slot === o.running_slot);\n"
        "  $('ota_switch').disabled = !ab;\n"
        "  $('ota_upload').disabled = !(ab || leg);\n"
        "  $('ota_upload').textContent = leg ? 'Flash Legacy mtd3' : 'Flash Inactive Slot';\n"
        "}",
        "async function loadOta() {\n"
        "  const o = await get('/api/ota/status');\n"
        "  otaSt = o;\n"
        "  if (!o) { $('ota_slot').textContent = 'Unavailable'; $('ota_upload').disabled = true; $('ota_switch').hidden = true; $('ota_switch').disabled = true; return; }\n"
        "  const mode = o.ota_mode || (o.ab_mode ? 'ab_slots' : 'readonly');\n"
        "  const vp = mode === 'vp-ota', ab = mode === 'ab_slots', leg = mode === 'legacy_mtd3';\n"
        "  const maxB = o.max_ota_bytes || (vp ? 6600000 : ab ? 3473408 : leg ? 2097152 : 0);\n"
        "  $('ota_slot').textContent = vp\n"
        "    ? ('VP_OTA · mtd2+mtd3+mtd4 (' + Math.round(maxB / 1024) + ' KiB max)')\n"
        "    : ab ? ('A/B Dual-Slot · Slot ' + String(o.running_slot).toUpperCase() + ' (' + Math.round(maxB / 1024) + ' KiB)')\n"
        "    : leg ? ('Legacy mtd3 · RAM-staged (' + Math.round(maxB / 1024) + ' KiB)')\n"
        "    : 'Read-only (OTA unavailable)';\n"
        "  $('ota_active').textContent = ab ? ('Slot ' + String(o.active_slot || 'a').toUpperCase()) : ((o.fw_version || 'open-t23-dual v1.0') + (o.fw_sha256 ? ' · ' + String(o.fw_sha256).slice(0, 12) : ''));\n"
        "  $('ota_try').textContent = vp\n"
        "    ? 'RAM-staged · CRC-32 + SquashFS + SHA-256 verified, auto-reboots'\n"
        "    : ab ? (o.try_slot ? ('Trial Slot ' + String(o.try_slot).toUpperCase() + ' (' + o.try_left + ' boots left)') : 'Committed (stable)')\n"
        "    : (leg ? 'Single-slot (SHA-256 required, auto-reboots)' : '—');\n"
        "  $('ota_commit').hidden = !(ab && o.try_slot && o.try_slot === o.running_slot);\n"
        "  $('ota_switch').hidden = !ab;\n"
        "  $('ota_switch').disabled = !ab;\n"
        "  $('ota_upload').disabled = !(vp || ab || leg);\n"
        "  $('ota_upload').textContent = vp ? 'Upload & Flash Firmware' : leg ? 'Flash Legacy mtd3' : 'Flash Inactive Slot';\n"
        "}",
        "ota_load_js",
    )
    src = replace_exact(
        src,
        "$('ota_upload').onclick = async () => {\n"
        "  const f = $('ota_file').files[0];\n"
        "  if (!f) { say('msg_ota', { error: 'Choose a .sq SquashFS slot image first' }); return; }\n"
        "  const mode = (otaSt && otaSt.ota_mode) || (otaSt && otaSt.ab_mode ? 'ab_slots' : 'readonly');\n"
        "  const leg = mode === 'legacy_mtd3';\n"
        "  const maxB = (otaSt && otaSt.max_ota_bytes) || (leg ? 2097152 : 3473408);\n"
        "  if (f.size < 96 || f.size > maxB) { say('msg_ota', { error: 'Image must fit in ' + Math.round(maxB / 1024) + ' KiB (' + maxB + ' B)' }); return; }\n"
        "  const sha = $('ota_sha').value.trim().toLowerCase();\n"
        "  if (leg && !/^[0-9a-f]{64}$/.test(sha)) { say('msg_ota', { error: 'SHA-256 (64 hex chars) is required for Legacy mtd3 OTA' }); return; }\n"
        "  if (sha && !/^[0-9a-f]{64}$/.test(sha)) { say('msg_ota', { error: 'SHA-256 must be 64 hex characters (or empty)' }); return; }\n"
        "  const prompt = leg\n"
        "    ? 'Flash ' + f.name + ' (' + Math.round(f.size / 1024) + ' KiB) to Legacy mtd3 via RAM staging? Camera verifies SHA-256 before erasing and reboots automatically. Do not unplug power.'\n"
        "    : 'Flash ' + f.name + ' (' + Math.round(f.size / 1024) + ' KiB) to the INACTIVE slot? Do not unplug power while flashing.';\n"
        "  if (!await ask(prompt, 'Flash OTA', leg)) return;\n"
        "  $('ota_upload').disabled = true;\n"
        "  say('msg_ota', { ok: true }, leg ? 'Staging, verifying & flashing mtd3…' : 'Flashing & verifying inactive slot…');\n"
        "  try {\n"
        "    const hdrs = { 'X-CCTV-Request': '1', 'Content-Type': 'application/octet-stream', 'X-OTA-Target': 'open-t23-dual' };\n"
        "    if (sha) hdrs['X-OTA-SHA256'] = sha;\n"
        "    if (leg) hdrs['X-OTA-Legacy'] = '1';\n"
        "    const r = await fetch('/api/ota/upload', { method: 'POST', headers: hdrs, body: f });\n"
        "    const j = await r.json().catch(() => ({ error: 'HTTP ' + r.status }));\n"
        "    const okMsg = j.mode === 'legacy_mtd3'\n"
        "      ? 'Verified & flashing mtd3 (' + j.bytes + ' B, SHA-256 verified). Camera is rebooting…'\n"
        "      : 'Flashed Slot ' + String(j.written_slot || '').toUpperCase() + ' (' + j.bytes + ' B, SHA-256 verified). Restart Camera to trial it.';\n"
        "    say('msg_ota', j, okMsg);\n"
        "    if (j.ok) { $('ota_file').value = ''; loadOta(); }\n"
        "  } catch (e) { say('msg_ota', { error: 'Upload failed' }); }\n"
        "  $('ota_upload').disabled = false;\n"
        "};",
        "$('ota_upload').onclick = async () => {\n"
        "  if (cfg && cfg.auth_enabled === false) { say('msg_ota', { error: 'Set a camera password first (Settings → Password) before uploading firmware' }); return; }\n"
        "  const f = $('ota_file').files[0];\n"
        "  if (!f) { say('msg_ota', { error: 'Choose a VP_OTA_*.bin firmware image first' }); return; }\n"
        "  const mode = (otaSt && otaSt.ota_mode) || (otaSt && otaSt.ab_mode ? 'ab_slots' : 'readonly');\n"
        "  const vp = mode === 'vp-ota', leg = mode === 'legacy_mtd3';\n"
        "  const maxB = (otaSt && otaSt.max_ota_bytes) || (vp ? 6600000 : leg ? 2097152 : 3473408);\n"
        "  if (f.size < 96 || f.size > maxB) { say('msg_ota', { error: 'Image must fit in ' + Math.round(maxB / 1024) + ' KiB (' + maxB + ' B)' }); return; }\n"
        "  const sha = $('ota_sha').value.trim().toLowerCase();\n"
        "  if (leg && !/^[0-9a-f]{64}$/.test(sha)) { say('msg_ota', { error: 'SHA-256 (64 hex chars) is required for Legacy mtd3 OTA' }); return; }\n"
        "  if (sha && !/^[0-9a-f]{64}$/.test(sha)) { say('msg_ota', { error: 'SHA-256 must be 64 hex characters (or empty)' }); return; }\n"
        "  const prompt = vp\n"
        "    ? 'Flash ' + f.name + ' (' + Math.round(f.size / 1024) + ' KiB) via RAM-staged VP_OTA? CRC-32, SquashFS headers, and optional SHA-256 are verified before erasing SPI NOR (mtd0/mtd1/mtd5 untouched), then the camera reboots automatically. Do not unplug power.'\n"
        "    : leg ? 'Flash ' + f.name + ' (' + Math.round(f.size / 1024) + ' KiB) to Legacy mtd3 via RAM staging? Camera verifies SHA-256 before erasing and reboots automatically. Do not unplug power.'\n"
        "    : 'Flash ' + f.name + ' (' + Math.round(f.size / 1024) + ' KiB) to the INACTIVE slot? Do not unplug power while flashing.';\n"
        "  if (!await ask(prompt, 'Flash Firmware', vp || leg)) return;\n"
        "  $('ota_upload').disabled = true;\n"
        "  let keepDisabled = false;\n"
        "  say('msg_ota', { ok: true }, vp ? 'Uploading, verifying & flashing mtd4→mtd3→mtd2…' : leg ? 'Staging, verifying & flashing mtd3…' : 'Flashing & verifying inactive slot…');\n"
        "  try {\n"
        "    const hdrs = { 'X-CCTV-Request': '1', 'Content-Type': 'application/octet-stream', 'X-OTA-Target': 'open-t23-dual' };\n"
        "    if (sha) hdrs['X-OTA-SHA256'] = sha;\n"
        "    if (leg) hdrs['X-OTA-Legacy'] = '1';\n"
        "    const r = await fetch('/api/ota/upload', { method: 'POST', headers: hdrs, body: f });\n"
        "    let j = await r.json().catch(() => null);\n"
        "    if (!j || typeof j !== 'object') j = { ok: false, error: 'HTTP ' + r.status };\n"
        "    if (!r.ok) {\n"
        "      j.ok = false;\n"
        "      if (j.error && typeof j.error === 'object') j.error = j.error.message || JSON.stringify(j.error);\n"
        "      if (!j.error) j.error = 'HTTP ' + r.status;\n"
        "    }\n"
        "    const okMsg = j.mode === 'vp-ota-execute'\n"
        "      ? 'Flashed ' + (j.version || 'firmware') + ' (' + (j.flashed || 3) + ' partitions verified). Camera is rebooting…'\n"
        "      : j.mode === 'legacy_mtd3'\n"
        "      ? 'Verified & flashing mtd3 (' + j.bytes + ' B, SHA-256 verified). Camera is rebooting…'\n"
        "      : 'Flashed Slot ' + String(j.written_slot || '').toUpperCase() + ' (' + j.bytes + ' B, SHA-256 verified). Restart Camera to trial it.';\n"
        "    say('msg_ota', j, okMsg);\n"
        "    if (j.ok) { $('ota_file').value = ''; if (vp || leg) keepDisabled = true; else loadOta(); }\n"
        "  } catch (e) { say('msg_ota', { error: 'Upload failed' }); }\n"
        "  finally { if (!keepDisabled) $('ota_upload').disabled = false; }\n"
        "};",
        "ota_upload_js",
    )

    # 6. MSE & WebAudio hardening (QuotaExceededError eviction, addSourceBuffer try/catch, detach src, vStarted watch, aCtx running guard, c.off & backoff, Safari Talk AudioContext)
    src = replace_exact(
        src,
        '<video id="lvid" width="960" height="720" autoplay muted playsinline></video>',
        '<video id="lvid" width="1280" height="720" muted playsinline></video>',
        "mse_vid_tag",
    )
    src = replace_exact(
        src,
        "let ms = null, sb = null, msQ = [], msU = '', vLast = 0, vCt = -1, vCtAt = 0, vStuck = false, vSize = '';\n",
        "let ms = null, sb = null, msQ = [], msU = '', vLast = 0, vCt = -1, vCtAt = 0, vStuck = false, vStarted = false, vInfoAt = 0, vSize = '';\n",
        "mse_vars",
    )
    src = replace_exact(
        src,
        "function vLive() { if ($('sbadge').classList.contains('off')) { $('sbadge').classList.remove('off'); $('smeta').textContent = 'LIVE · ' + vSize; } $('vov').hidden = true; }",
        "function vLive() { $('sbadge').classList.remove('off'); const txt = 'LIVE · ' + vSize; if ($('smeta').textContent !== txt) $('smeta').textContent = txt; $('vov').hidden = true; }",
        "mse_vlive_refresh",
    )
    src = replace_exact(
        src,
        "function resetMs() {                           // the player: queue, SourceBuffer, MediaSource\n"
        "  msQ = []; sb = null; vCt = -1; vStuck = false;\n"
        "  const old = ms; ms = null;\n"
        "  if (old) { try { if (old.readyState === 'open') old.endOfStream(); } catch (e) {} }\n"
        "  if (msU && typeof URL !== 'undefined') { URL.revokeObjectURL(msU); msU = ''; }\n"
        "}",
        "function resetMs() {                           // the player: queue, SourceBuffer, MediaSource\n"
        "  msQ = []; sb = null; vCt = -1; vStuck = false; vStarted = false; vInfoAt = 0;\n"
        "  const v = $('lvid');\n"
        "  if (v) { try { v.pause(); v.removeAttribute('src'); v.load(); } catch (e) {} }\n"
        "  const old = ms; ms = null;\n"
        "  if (old) { try { if (old.readyState === 'open') old.endOfStream(); } catch (e) {} }\n"
        "  if (msU && typeof URL !== 'undefined') { URL.revokeObjectURL(msU); msU = ''; }\n"
        "}",
        "mse_reset",
    )
    src = replace_exact(
        src,
        "  if (!sb || sb.updating || !msQ.length || !ms || ms.readyState !== 'open') return;\n"
        "  const v = $('lvid');\n"
        "  try {\n"
        "    if (v.buffered && v.buffered.length) {\n"
        "      const a = v.buffered.start(0), b = v.buffered.end(v.buffered.length - 1);\n"
        "      if (b - a > 12) { sb.remove(a, b - 4); return; }\n"
        "      if (!v.paused && b - v.currentTime > 0.65) v.currentTime = Math.max(0, b - 0.12);\n"
        "    }\n"
        "    sb.appendBuffer(msQ.shift());\n",
        "  if (!sb || sb.updating || !ms || ms.readyState !== 'open') return;\n"
        "  const v = $('lvid');\n"
        "  try {\n"
        "    if (v.buffered && v.buffered.length) {\n"
        "      const n = v.buffered.length, a = v.buffered.start(0), ls = v.buffered.start(n - 1), b = v.buffered.end(n - 1);\n"
        "      if (b - a > 12) { sb.remove(a, b - 4); return; }\n"
        "      if (!vStarted) {\n"
        "        if (b - ls >= 0.18) { vStarted = true; v.playbackRate = 1.0; v.currentTime = ls; v.play().catch(() => {}); vLive(); }\n"
        "      } else if (!v.paused) {\n"
        "        const lag = b - v.currentTime;\n"
        "        if (v.currentTime < ls - 0.02) { v.currentTime = ls; v.playbackRate = 1.0; }\n"
        "        else if (lag > 1.50) { v.currentTime = Math.max(ls, b - 0.25); v.playbackRate = 1.0; }\n"
        "        else if (lag > 0.65) { if (v.playbackRate !== 1.15) v.playbackRate = 1.15; }\n"
        "        else if (lag > 0.42) { if (v.playbackRate !== 1.06) v.playbackRate = 1.06; }\n"
        "        else if (lag <= 0.28) { if (v.playbackRate !== 1.0) v.playbackRate = 1.0; }\n"
        "      }\n"
        "    }\n"
        "    if (!msQ.length) return;\n"
        "    const chunk = msQ[0];\n"
        "    try {\n"
        "      sb.appendBuffer(chunk);\n"
        "      msQ.shift();\n"
        "    } catch (qe) {\n"
        "      if (qe && qe.name === 'QuotaExceededError' && v.buffered && v.buffered.length) {\n"
        "        const a = v.buffered.start(0), cut = Math.max(a + 0.5, v.currentTime - 1.0);\n"
        "        if (cut > a && cut < v.buffered.end(v.buffered.length - 1)) { sb.remove(a, cut); return; }\n"
        "      }\n"
        "      throw qe;\n"
        "    }\n",
        "mse_pump",
    )
    src = replace_exact(
        src,
        "    const mine = sb = me.addSourceBuffer(mime); mine.mode = 'segments';\n",
        "    let mine;\n"
        "    try { mine = sb = me.addSourceBuffer(mime); mine.mode = 'segments'; }\n"
        "    catch (e) { reconVid('Player codec error — restarting…'); return; }\n",
        "mse_add_source_buffer_catch",
    )
    src = replace_exact(
        src,
        "  $('lvid').play().catch(() => {});\n"
        "  vSize = m.width + '×' + m.height;\n",
        "  $('lvid').playbackRate = 1.0; $('lvid').pause(); /* playback starts in pumpSB with smooth live-edge catch-up */\n"
        "  vInfoAt = Date.now();\n"
        "  vSize = m.width + '×' + m.height;\n"
        "  if ($('vstage')) $('vstage').classList.toggle('stacked', Number(m.height) > Number(m.width));\n",
        "mse_play_defer_and_info_ts",
    )
    src = replace_exact(
        src,
        "  if (typeof MediaSource === 'undefined') { vNote('This browser cannot play the live view'); return; }\n"
        "  $('msd').setAttribute('aria-pressed', sMode === 'sd' ? 'true' : 'false');\n"
        "  $('mhd').setAttribute('aria-pressed', sMode === 'hd' ? 'true' : 'false');\n"
        "  vNote('Connecting to ' + (sMode === 'hd' ? 'HD' : '640×368') + '…');\n"
        "  const gen = vGen; vBusy = true;\n"
        "  const c = await mediaWs('/ws/video?stream=' + sMode, 'video');\n"
        "  if (gen !== vGen || !wantVid()) { if (c.ws) c.ws.close(); if (gen === vGen) vBusy = false; return; }\n"
        "  vBusy = false;\n"
        "  if (!c.ws) { reconVid(c.why); return; }",
        "  if (typeof MediaSource === 'undefined') { vNote('This browser cannot play the live view'); return; }\n"
        "  if (Date.now() < authBackoffUntil) {\n"
        "    vNote('Waiting before reconnecting…');\n"
        "    vTimer = setTimeout(() => { vTimer = 0; if (wantVid()) startVid(); }, Math.max(500, authBackoffUntil - Date.now() + 250));\n"
        "    return;\n"
        "  }\n"
        "  $('msd').setAttribute('aria-pressed', sMode === 'sd' ? 'true' : 'false');\n"
        "  $('mhd').setAttribute('aria-pressed', sMode === 'hd' ? 'true' : 'false');\n"
        "  vNote('Connecting to ' + (sMode === 'hd' ? 'HD' : '640×368') + '…');\n"
        "  const gen = vGen; vBusy = true;\n"
        "  const c = await mediaWs('/ws/video?stream=' + sMode, 'video');\n"
        "  if (gen !== vGen || !wantVid()) { if (c.ws) c.ws.close(); if (gen === vGen) vBusy = false; return; }\n"
        "  vBusy = false;\n"
        "  if (!c.ws) { if (c.off) { vNote(c.why); return; } reconVid(c.why); return; }",
        "mse_start_backoff_and_off",
    )
    src = replace_exact(
        src,
        "      msQ.push(ev.data); vLast = Date.now(); vTries = 0; if (!vStuck) vLive();",
        "      msQ.push(ev.data); vLast = Date.now(); vTries = 0; if (vStarted && !vStuck) vLive();",
        "mse_vlive_after_started",
    )
    src = replace_exact(
        src,
        "  if (!ms || gap < 0) return;\n",
        "  if (!ms || gap < 0) return;\n"
        "  if (!vStarted) { if (vInfoAt && now - vInfoAt > 5000) reconVid('Player did not start — restarting…'); return; }\n",
        "mse_vwatch_start_watchdog",
    )
    src = replace_exact(
        src,
        "  if (aCtx.state === 'suspended') aCtx.resume();\n",
        "  if (aCtx.state === 'suspended') aCtx.resume().catch(() => {});\n",
        "webaudio_resume_catch",
    )
    src = replace_exact(
        src,
        "    const b = new Uint8Array(ev.data); if (!b.length) return;\n",
        "    if (!aCtx || aCtx.state !== 'running') return;\n"
        "    const b = new Uint8Array(ev.data); if (!b.length) return;\n",
        "webaudio_drop_until_running",
    )
    src = replace_exact(
        src,
        "let sMode = 'sd', vWs = null, vGen = 0, vTimer = 0, vTries = 0, vBusy = false;\n"
        "let ms = null, sb = null, msQ = [], msU = '', vLast = 0, vCt = -1, vCtAt = 0, vStuck = false, vStarted = false, vInfoAt = 0, vSize = '';\n"
        "const wantVid = () => !document.hidden && !authReloading && curView === 'live';",
        "let sMode = 'sd', vActiveMode = '', vWs = null, vGen = 0, vTimer = 0, vTries = 0, vBusy = false;\n"
        "let ms = null, sb = null, msQ = [], msU = '', vLast = 0, vCt = -1, vCtAt = 0, vStuck = false, vStarted = false, vInfoAt = 0, vSize = '';\n"
        "const isPanoBusy = () => typeof PANO !== 'undefined' && typeof PANO.isScanning === 'function' && PANO.isScanning();\n"
        "const wantVid = () => !document.hidden && !authReloading && (curView === 'live' || (curView === 'pano' && typeof PANO !== 'undefined' && PANO.wantsHdVideo()));",
        "want_vid_and_is_pano_busy",
    )
    src = replace_exact(
        src,
        "  const ws = vWs = c.ws;\n"
        "  vLast = Date.now();\n",
        "  const ws = vWs = c.ws;\n"
        "  vActiveMode = sMode;\n"
        "  vLast = Date.now();\n",
        "start_vid_record_active_mode",
    )
    src = replace_exact(
        src,
        "function syncMedia() {\n"
        "  if (!wantVid()) { stopVid(); stopAud(true); stopTalk(); return; }\n"
        "  if (!vWs && !vTimer && !vBusy) { vTries = 0; startVid(); }\n"
        "  if (aWant && !aOn) startAud();\n"
        "}",
        "function syncMedia() {\n"
        "  const panoHd = curView === 'pano' && typeof PANO !== 'undefined' && PANO.wantsHdVideo();\n"
        "  const lvSec = $('v_live');\n"
        "  if (lvSec) {\n"
        "    lvSec.classList.toggle('pano-hd', panoHd);\n"
        "    if (panoHd) lvSec.hidden = false;\n"
        "    else if (curView !== 'live') lvSec.hidden = true;\n"
        "  }\n"
        "  if (curView !== 'live') { stopAud(true); stopTalk(); }\n"
        "  if (!wantVid()) { stopVid(); return; }\n"
        "  if (vWs && vActiveMode && vActiveMode !== sMode) { vTries = 0; startVid(); }\n"
        "  else if (!vWs && !vTimer && !vBusy) { vTries = 0; startVid(); }\n"
        "  if (curView === 'live' && aWant && !aOn) startAud();\n"
        "}",
        "sync_media_pano_hd_and_mode_switch",
    )
    src = replace_exact(
        src,
        "if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { $('mwarn').hidden = false; toast('The microphone needs https or localhost'); tLock = false; $('btlock').classList.remove('danger'); return; }\n"
        "  tWant = true; const gen = ++tGen, held = () => tWant && gen === tGen;\n",
        "if (cfg && cfg.auth_enabled === false) { toast('Set a camera password in Settings → Password to enable Talk'); $('tstat').textContent = 'Set a camera password first (Settings → Password)'; tLock = false; $('btlock').classList.remove('danger'); $('btlock').setAttribute('aria-pressed', 'false'); return; }\n"
        "  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) { $('mwarn').hidden = false; toast('The microphone needs https or localhost'); tLock = false; $('btlock').classList.remove('danger'); $('btlock').setAttribute('aria-pressed', 'false'); return; }\n"
        "  const AC0 = window.AudioContext || window.webkitAudioContext;\n"
        "  if (!AC0) { toast('Audio unavailable'); tLock = false; $('btlock').classList.remove('danger'); $('btlock').setAttribute('aria-pressed', 'false'); return; }\n"
        "  tWant = true; const gen = ++tGen, held = () => tWant && gen === tGen;\n"
        "  try { tCtx = new AC0(); if (tCtx.state === 'suspended') tCtx.resume().catch(() => {}); } catch (e) { toast('Audio unavailable'); stopTalk(); return; }\n",
        "talk_auth_hint_and_ac_gesture_unlock",
    )
    src = replace_exact(
        src,
        "    const AC = window.AudioContext || window.webkitAudioContext; tCtx = new AC();\n",
        "    const AC = window.AudioContext || window.webkitAudioContext;\n"
        "    if (!tCtx) {\n"
        "      if (!AC) { toast('Audio unavailable'); stopTalk(); return; }\n"
        "      try { tCtx = new AC(); } catch (e) { toast('Audio unavailable'); stopTalk(); return; }\n"
        "    }\n"
        "    if (tCtx.state === 'suspended') tCtx.resume().catch(() => {});\n",
        "talk_ac_ready_guard",
    )

    # 7. Serialize PTZ D-pad requests with shared ptzActive Set + pagehide/visibilitychange keepalive stop + #home toast + #calib fix + loadPresets retry
    src = replace_exact(
        src,
        "  if (calWatch && c.state && c.state !== 'running') { calWatch = false; say('msg_ptz', { ok: c.state === 'ok', msg: 'Pan and tilt calibrated', error: c.msg }); }\n",
        "  if (calWatch && c.state && c.state !== 'running') { calWatch = false; say('msg_ptz', { ok: c.state === 'ok', msg: 'Pan and tilt calibrated', error: c.msg || 'Calibration failed' }); }\n"
        "  if (!presetsLoaded && !presetsBusy) loadPresets();\n",
        "calib_err_and_presets_retry",
    )
    src = replace_exact(
        src,
        "$('calib').onclick = async () => {\n"
        "  if (!await ask('Calibrate pan and tilt? The camera turns into both end stops and back to the centre, about 15 seconds.', 'Calibrate', false)) return;\n"
        "  const j = await post('/api/ptz/calibrate', { action: 'start' }); say('msg_ptz', j, 'Calibrating…'); calWatch = !!j.ok;\n"
        "};",
        "$('calib').onclick = async () => {\n"
        "  if (!await ask('Calibrate pan and tilt? The camera turns into both end stops and back to the centre, about 15 seconds.', 'Calibrate', false)) return;\n"
        "  const j = await post('/api/ptz/calibrate', { action: 'start' });\n"
        "  const running = !!(j && j.ptz_cal && j.ptz_cal.state === 'running');\n"
        "  say('msg_ptz', j, running ? 'Calibrating…' : 'Pan and tilt calibrated');\n"
        "  calWatch = !!(j && j.ok && running);\n"
        "};",
        "calib_sync_calwatch_fix",
    )
    src = replace_exact(
        src,
        "async function refresh() {\n"
        "  if (document.hidden || authReloading || Date.now() < authBackoffUntil) return;\n",
        "async function refresh() {\n"
        "  if (document.hidden || authReloading || Date.now() < authBackoffUntil || isPanoBusy()) return;\n",
        "refresh_skip_during_pano",
    )
    src = replace_exact(
        src,
        "$('babs').onclick = async () => say('msg_ptz', await post('/api/ptz', { move: 'abs', pan: $('apan').value, tilt: $('atilt').value, speed: $('pspd').value }), 'Moving…');\n"
        "$('sethome').onclick = async () => { if (await ask('Save the current position as Home? The camera also turns there after every restart.', 'Set Home', false)) say('msg_ptz', await post('/api/ptz', { move: 'set_home' }), 'Home saved'); };",
        "$('babs').onclick = async () => { if (isPanoBusy()) { toast('360° scan in progress'); return; } say('msg_ptz', await post('/api/ptz', { move: 'abs', pan: $('apan').value, tilt: $('atilt').value, speed: $('pspd').value }), 'Moving…'); };\n"
        "$('sethome').onclick = async () => { if (isPanoBusy()) { toast('360° scan in progress'); return; } if (await ask('Save the current position as Home? The camera also turns there after every restart.', 'Set Home', false)) say('msg_ptz', await post('/api/ptz', { move: 'set_home' }), 'Home saved'); };",
        "ptz_abs_sethome_pano_guard",
    )
    src = replace_exact(
        src,
        "document.querySelectorAll('[data-m]').forEach(b => {\n"
        "  let on = false;\n"
        "  const go = e => { e.preventDefault(); if (on) return; on = true; b.classList.add('act'); post('/api/ptz', { move: b.dataset.m, speed: $('pspd').value }).then(j => { if (!j.ok && j.error) toast(j.error); }); };\n"
        "  const stop = () => { if (!on) return; on = false; b.classList.remove('act'); post('/api/ptz', { move: 'stop' }); };\n"
        "  b.addEventListener('pointerdown', e => { b.setPointerCapture && b.setPointerCapture(e.pointerId); go(e); });\n"
        "  b.addEventListener('pointerup', stop); b.addEventListener('pointercancel', stop); b.addEventListener('lostpointercapture', stop);\n"
        "  b.addEventListener('keydown', e => { if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) go(e); });\n"
        "  b.addEventListener('keyup', e => { if (e.key === ' ' || e.key === 'Enter') stop(); });\n"
        "  b.addEventListener('blur', stop);\n"
        "});\n"
        "$('home').onclick = () => post('/api/ptz', { move: 'home' });",
        "let ptzChain = Promise.resolve();\n"
        "const ptzActive = new Set();\n"
        "function sendPtz(data) {\n"
        "  ptzChain = ptzChain.then(() => post('/api/ptz', data)).catch(() => ({ error: 'camera not reachable' }));\n"
        "  return ptzChain;\n"
        "}\n"
        "function stopPtzKeepalive() {\n"
        "  if (!ptzActive.size) return;\n"
        "  ptzActive.clear();\n"
        "  document.querySelectorAll('[data-m].act').forEach(x => x.classList.remove('act'));\n"
        "  try { fetch('/api/ptz', { method: 'POST', keepalive: true, headers: { 'X-CCTV-Request': '1', 'Content-Type': 'application/x-www-form-urlencoded' }, body: 'move=stop' }).catch(() => {}); } catch (e) {}\n"
        "}\n"
        "document.querySelectorAll('[data-m]').forEach(b => {\n"
        "  const go = e => { e.preventDefault(); if (isPanoBusy()) { toast('360° scan in progress'); return; } if (ptzActive.has(b)) return; ptzActive.add(b); b.classList.add('act'); sendPtz({ move: b.dataset.m, speed: $('pspd').value }).then(j => { if (j && !j.ok && j.error) toast(j.error); }); };\n"
        "  const stop = () => { if (!ptzActive.has(b)) return; ptzActive.delete(b); b.classList.remove('act'); if (!ptzActive.size) sendPtz({ move: 'stop' }); };\n"
        "  b.addEventListener('pointerdown', e => { b.setPointerCapture && b.setPointerCapture(e.pointerId); go(e); });\n"
        "  b.addEventListener('pointerup', stop); b.addEventListener('pointercancel', stop); b.addEventListener('lostpointercapture', stop);\n"
        "  b.addEventListener('keydown', e => { if ((e.key === ' ' || e.key === 'Enter') && !e.repeat) go(e); });\n"
        "  b.addEventListener('keyup', e => { if (e.key === ' ' || e.key === 'Enter') stop(); });\n"
        "  b.addEventListener('blur', stop);\n"
        "});\n"
        "$('home').onclick = async () => { if (isPanoBusy()) { toast('360° scan in progress'); return; } say('msg_ptz', await sendPtz({ move: 'home' }), 'Moving to Home…'); };\n"
        "addEventListener('pagehide', stopPtzKeepalive);\n"
        "document.addEventListener('visibilitychange', () => { if (document.hidden) stopPtzKeepalive(); });",
        "ptz_serialize_and_keepalive",
    )
    src = replace_exact(
        src,
        "  $('pgrid').querySelectorAll('[data-pg]').forEach(b => b.onclick = async () => { const j = await post('/api/ptz/presets', { action: 'goto', token: b.dataset.pg, speed: $('pspd').value }); toast(j.ok ? 'Preset ' + b.dataset.pg : (j.error || 'failed')); });",
        "  $('pgrid').querySelectorAll('[data-pg]').forEach(b => b.onclick = async () => { if (isPanoBusy()) { toast('360° scan in progress'); return; } const j = await post('/api/ptz/presets', { action: 'goto', token: b.dataset.pg, speed: $('pspd').value }); toast(j.ok ? 'Preset ' + b.dataset.pg : (j.error || 'failed')); });",
        "preset_goto_pano_guard",
    )
    src = replace_exact(
        src,
        "async function loadPresets() {\n"
        "  const r = await get('/api/ptz/presets'); const map = {};\n"
        "  if (r && Array.isArray(r.presets)) r.presets.forEach(p => { map[String(p.token)] = p; });\n",
        "let presetsLoaded = false, presetsBusy = false;\n"
        "async function loadPresets() {\n"
        "  if (presetsBusy) return;\n"
        "  presetsBusy = true;\n"
        "  let r;\n"
        "  try { r = await get('/api/ptz/presets'); } finally { presetsBusy = false; }\n"
        "  const map = {};\n"
        "  if (r && Array.isArray(r.presets)) { presetsLoaded = true; r.presets.forEach(p => { map[String(p.token)] = p; }); }\n",
        "presets_loaded_flag",
    )

    # 8. Fix EV labels, Free RAM fallback, pollSsh deadline/reset, #scan busy disable & button type, Fuss-Cam busy & 401/429 & clear_auth ordering, import try/catch, .local flash, SSH PB26 copy, visibilitychange
    src = replace_exact(
        src,
        "let st = {}, cfg = {}, dbg = {}, calWatch = false;",
        "let st = {}, cfg = {}, dbg = {}, calWatch = false, cfgReady = null;",
        "cfg_ready_var",
    )
    src = replace_exact(
        src,
        "$('clear_auth').onclick = async () => {\n"
        "  if (!await ask('Remove the password? Anyone on this network could then control the camera. Talking and SSH are turned off.', 'Remove Password')) return;\n"
        "  sshCancelled = true; say('msg_auth', await post('/api/config', { clear_auth: 1 }), 'Password removed'); loadConfig(); loadSsh();\n"
        "};",
        "$('clear_auth').onclick = async () => {\n"
        "  if (!await ask('Remove the password? Anyone on this network could then control the camera. Talking and SSH are turned off.', 'Remove Password')) return;\n"
        "  sshCancelled = true; say('msg_auth', await post('/api/config', { clear_auth: 1 }), 'Password removed');\n"
        "  await loadConfig(); loadSsh(); loadFussCam(false);\n"
        "};",
        "clear_auth_await_config",
    )
    src = replace_exact(
        src,
        "const EV = { motion: 'Motion', person: 'Person', pet: 'Pet', vehicle: 'Vehicle', sound: 'Sound', fall: 'Fall', presence: 'Presence' };",
        "const EV = { motion: 'Motion', person: 'Person', pet: 'Pet', vehicle: 'Vehicle', sound: 'Sound', fall: 'Fall', presence: 'Presence', button1: 'Front Btn 1', button2: 'Front Btn 2' };",
        "ev_button_labels",
    )
    src = replace_exact(
        src,
        "$('up').textContent = dur(d.uptime_s); $('mem').textContent = (d.mem_avail_kb / 1024).toFixed(1) + ' MB';",
        "$('up').textContent = dur(d.uptime_s); $('mem').textContent = (((d.mem_avail_kb || d.mem_free_kb || 0) / 1024).toFixed(1)) + ' MB';",
        "mem_fallback_sys",
    )
    src = replace_exact(
        src,
        "['Memory free', (d.mem_avail_kb / 1024).toFixed(1) + ' MB'],",
        "['Memory free', (((d.mem_avail_kb || d.mem_free_kb || 0) / 1024).toFixed(1)) + ' MB'],",
        "mem_fallback_dbg",
    )
    src = replace_exact(
        src,
        "$('cam_sub').textContent = [d.ip, (st.name || cfg.name || '') + '.local'].filter(Boolean).join(' · ');",
        "$('cam_sub').textContent = [d.ip, (st.name || cfg.name) ? (st.name || cfg.name) + '.local' : ''].filter(Boolean).join(' · ');",
        "fix_local_hostname_flash",
    )
    src = replace_exact(
        src,
        '<p class="title">Press the button on the camera</p><p class="subt">One short press turns SSH on. Holding it for 10 seconds resets the camera. <b id="ssh_cd" style="font-variant-numeric:tabular-nums">2:00</b></p>',
        '<p class="title">Press the reset button (PB26) on the camera</p><p class="subt">One short press of the reset button (PB26) turns SSH on. Holding it for 10 seconds resets the camera. <b id="ssh_cd" style="font-variant-numeric:tabular-nums">2:00</b></p>',
        "ssh_confirm_pb26_copy",
    )
    src = replace_exact(
        src,
        "Turning SSH on needs one short press of the camera's button, so nobody can turn it on from the network alone.",
        "Turning SSH on needs one short press of the camera's reset button (PB26), so nobody can turn it on from the network alone.",
        "ssh_foot_pb26_copy",
    )
    src = replace_exact(
        src,
        "async function pollSsh() {\n"
        "  sshCountdown();\n"
        "  if (sshBusy) return;\n"
        "  sshBusy = 1;\n"
        "  const s = await get('/api/ssh');\n"
        "  sshBusy = 0;\n"
        "  if (s) applySsh(s);\n"
        "}",
        "async function pollSsh() {\n"
        "  sshCountdown();\n"
        "  if (Date.now() > sshDeadline + 5000 && !sshBusy) {\n"
        "    clearInterval(sshPoll); sshPoll = 0; sshWaiting = false;\n"
        "    $('ssh_confirm').hidden = true;\n"
        "    setSwitch('ssh_sw', !!(ssh && ssh.enabled));\n"
        "    $('ssh_sw').classList.remove('wait');\n"
        "    $('ssh_state').textContent = 'Confirmation timed out — SSH is off';\n"
        "    return;\n"
        "  }\n"
        "  if (sshBusy || authReloading || Date.now() < authBackoffUntil) return;\n"
        "  sshBusy = 1;\n"
        "  let s;\n"
        "  try { s = await get('/api/ssh'); } finally { sshBusy = 0; }\n"
        "  if (s) applySsh(s);\n"
        "}",
        "poll_ssh_deadline_and_reset",
    )
    src = replace_exact(
        src,
        "$('scan').onclick = async () => {\n"
        "  $('wifi_form').hidden = false;\n"
        "  $('aps').innerHTML = '<div class=\"cell\"><p class=\"subt\">Looking for networks…</p></div>';\n"
        "  let r = await get('/api/wifi/scan');\n"
        "  for (let i = 0; i < 4 && r && r.scanning; i++) {        // the camera scans in the background\n"
        "    await new Promise(ok => setTimeout(ok, 2000));\n"
        "    r = await get('/api/wifi/scan');\n"
        "  }\n"
        "  aps = (r && r.aps) || [];\n"
        "  $('aps').innerHTML = aps.map((a, i) => '<button class=\"net\" data-i=\"' + i + '\">",
        "$('scan').onclick = async () => {\n"
        "  if ($('scan').disabled) return;\n"
        "  $('scan').disabled = true;\n"
        "  $('wifi_form').hidden = false;\n"
        "  $('aps').innerHTML = '<div class=\"cell\"><p class=\"subt\">Looking for networks…</p></div>';\n"
        "  let r;\n"
        "  try {\n"
        "    r = await get('/api/wifi/scan');\n"
        "    for (let i = 0; i < 4 && r && r.scanning; i++) {        // the camera scans in the background\n"
        "      await new Promise(ok => setTimeout(ok, 2000));\n"
        "      r = await get('/api/wifi/scan');\n"
        "    }\n"
        "  } finally { $('scan').disabled = false; }\n"
        "  aps = (r && r.aps) || [];\n"
        "  $('aps').innerHTML = aps.map((a, i) => '<button type=\"button\" class=\"net\" data-i=\"' + i + '\">",
        "wifi_scan_busy_and_type",
    )
    src = replace_exact(
        src,
        "let fcState = null;\n",
        "let fcState = null, fcBusy = false;\n",
        "fusscam_busy_flag",
    )
    src = replace_exact(
        src,
        "async function loadFussCam(forceFields) {\n"
        "  let r = null;\n"
        "  try {\n"
        "    const opts = { cache: 'no-store' };\n"
        "    if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opts.signal = AbortSignal.timeout(5000);\n"
        "    const res = await fetch('/api/fusscam', opts);\n"
        "    const j = await res.json().catch(() => null);\n"
        "    if (res.ok && j) r = j;\n"
        "    else if (res.status === 403 && j && /password/i.test(j.error || '')) r = { available: false, need_password: true, error: j.error };\n"
        "    else if (res.status === 403 && j && /setup/i.test(j.error || '')) r = { available: false, setup_mode: true, error: j.error };\n"
        "  } catch (e) { r = null; }\n"
        "  applyFussCam(r, forceFields);\n"
        "}",
        "async function loadFussCam(forceFields) {\n"
        "  if (authReloading || Date.now() < authBackoffUntil) return;\n"
        "  if (cfg && cfg.auth_enabled === false) { applyFussCam({ available: false, need_password: true }, forceFields); return; }\n"
        "  let r = null;\n"
        "  try {\n"
        "    const opts = { cache: 'no-store' };\n"
        "    if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opts.signal = AbortSignal.timeout(5000);\n"
        "    const res = await fetch('/api/fusscam', opts);\n"
        "    if (res.status === 401 || res.status === 429) {\n"
        "      authFails++;\n"
        "      authBackoffUntil = Date.now() + Math.min(60000, 3000 * Math.pow(2, Math.min(authFails - 1, 4)));\n"
        "      setOnline(false, res.status === 429 ? 'Rate limited — waiting…' : 'Sign-in required');\n"
        "      return;\n"
        "    }\n"
        "    const j = await res.json().catch(() => null);\n"
        "    if (res.ok && j) { authFails = 0; authBackoffUntil = 0; r = j; }\n"
        "    else if (res.status === 403 && j && /password/i.test(j.error || '')) r = { available: false, need_password: true, error: j.error };\n"
        "    else if (res.status === 403 && j && /setup/i.test(j.error || '')) r = { available: false, setup_mode: true, error: j.error };\n"
        "  } catch (e) { r = null; }\n"
        "  applyFussCam(r, forceFields);\n"
        "}",
        "fusscam_auth_and_no_403",
    )
    src = replace_exact(
        src,
        "$('fc_pair').onclick = async () => {\n"
        "  const srv = ($('fc_server').value.trim() || 'https://fuss-cam.us').replace(/\\/+$/, '');\n"
        "  if (!/^https:\\/\\/fuss-cam\\.us$/i.test(srv)) { say('msg_fc', { error: 'Server must be https://fuss-cam.us' }); return; }\n"
        "  $('fc_pair').disabled = true;\n"
        "  if ($('fc_sw').dataset.v != 1) {\n"
        "    say('msg_fc', { ok: true }, 'Enabling cloud route…');\n"
        "    const enRes = await post('/api/fusscam', { action: 'save', enabled: 1 });\n"
        "    if (!enRes || !enRes.ok) {\n"
        "      say('msg_fc', enRes, 'Could not enable Fuss-Cam proxy');\n"
        "      $('fc_pair').disabled = false;\n"
        "      return;\n"
        "    }\n"
        "    applyFussCam(enRes, false);\n"
        "    say('msg_fc', { ok: true }, 'Waiting for network reload before registering…');\n"
        "    await new Promise(r => setTimeout(r, 4500));\n"
        "  }\n"
        "  say('msg_fc', { ok: true }, 'Registering camera with ' + srv + '…');\n"
        "  const j = await post('/api/fusscam', { action: 'pair', server: srv, label: $('fc_label').value.trim() });\n"
        "  say('msg_fc', j, j && j.pair_code ? ('Pairing code ready: ' + j.pair_code) : 'Registered');\n"
        "  if (j && j.ok) applyFussCam(j, true);\n"
        "  $('fc_pair').disabled = false;\n"
        "};",
        "$('fc_pair').onclick = async () => {\n"
        "  if (fcBusy) return;\n"
        "  const srv = ($('fc_server').value.trim() || 'https://fuss-cam.us').replace(/\\/+$/, '');\n"
        "  if (!/^https:\\/\\/fuss-cam\\.us$/i.test(srv)) { say('msg_fc', { error: 'Server must be https://fuss-cam.us' }); return; }\n"
        "  fcBusy = true; $('fc_pair').disabled = true; $('fc_sw').disabled = true; $('fc_save').disabled = true;\n"
        "  try {\n"
        "    if ($('fc_sw').dataset.v != 1) {\n"
        "      say('msg_fc', { ok: true }, 'Enabling cloud route…');\n"
        "      const enRes = await post('/api/fusscam', { action: 'save', enabled: 1 });\n"
        "      if (!enRes || !enRes.ok) {\n"
        "        say('msg_fc', enRes, 'Could not enable Fuss-Cam proxy');\n"
        "        return;\n"
        "      }\n"
        "      applyFussCam(enRes, false);\n"
        "      $('fc_pair').disabled = true; $('fc_sw').disabled = true; $('fc_save').disabled = true;\n"
        "      say('msg_fc', { ok: true }, 'Waiting for network reload before registering…');\n"
        "      await new Promise(r => setTimeout(r, 4500));\n"
        "    }\n"
        "    say('msg_fc', { ok: true }, 'Registering camera with ' + srv + '…');\n"
        "    const j = await post('/api/fusscam', { action: 'pair', server: srv, label: $('fc_label').value.trim() });\n"
        "    say('msg_fc', j, j && j.pair_code ? ('Pairing code ready: ' + j.pair_code) : 'Registered');\n"
        "    if (j && j.ok) applyFussCam(j, true);\n"
        "  } finally {\n"
        "    fcBusy = false;\n"
        "    const ok = !!(fcState && fcState.available !== false && fcState.state !== 'unavailable');\n"
        "    $('fc_pair').disabled = !ok; $('fc_sw').disabled = !ok; $('fc_save').disabled = !ok;\n"
        "  }\n"
        "};",
        "fusscam_pair_busy_guard",
    )
    src = replace_exact(
        src,
        "  const text = await f.text();\n",
        "  let text;\n"
        "  try { text = await f.text(); } catch (err) { say('msg_sys', { error: 'Could not read backup file' }); return; }\n",
        "import_file_read_catch",
    )
    src = replace_exact(
        src,
        "<p class=\"foot\">Protects this page, the API, ONVIF and the live video, sound and talk on this page; your NVR then needs it too. The camera’s video app cannot protect the RTSP streams themselves (port 554): anyone on this network can still watch, listen and play sound there.</p>",
        "<p class=\"foot\">Protects this page, the API, ONVIF, RTSP streams (port 554 via Digest auth), and the live video, sound and talk on this page; your NVR then needs it too.</p>",
        "password_rtsp_copy",
    )
    src = replace_exact(
        src,
        '<section><h2 class="hdr">Factory reset</h2><div class="card"><span class="badge"><svg class="ic" aria-hidden="true"><use href="#i-dot"/></svg></span><div style="display:flex;flex-direction:column;gap:6px;font-size:14.5px"><p style="font-weight:600">Only at the camera</p><p>Hold the reset button for 10 seconds, until the light flashes red, then let go. Every setting is erased.</p><p>The camera then opens the hotspot <b id="setup_ssid">CCTV-Setup</b>. Join it with a phone and the setup page opens.</p></div></div></section>',
        '<section><h2 class="hdr">Factory reset</h2><div class="card"><span class="badge"><svg class="ic" aria-hidden="true"><use href="#i-dot"/></svg></span><div style="display:flex;flex-direction:column;gap:8px;font-size:14.5px;flex:1"><p style="font-weight:600">Reset to factory defaults</p><p>Erases all Wi-Fi credentials, passwords, SSH keys, and saved settings (including MicroSD persisted config), then reboots into Setup Mode (<b id="setup_ssid">CCTV-Setup-T23</b>) with automatic camera-lens QR code setup enabled.</p><p class="subt">You can also hold the physical reset button (PB26) for 10 seconds at the camera.</p><div class="ag" style="margin-top:4px"><button type="button" class="btn sm danger" id="factory_reset">Factory Reset Camera…</button></div></div></div><p class="msg" id="msg_reset" role="status"></p></section>',
        "factory_reset_card_and_btn",
    )
    src = replace_exact(
        src,
        "$('reboot').onclick = async () => { if (await ask('Restart the camera? The video stops for about a minute.', 'Restart')) say('msg_sys', await post('/api/reboot'), 'Restarting…'); };",
        "$('reboot').onclick = async () => { if (await ask('Restart the camera? The video stops for about a minute.', 'Restart')) say('msg_sys', await post('/api/reboot'), 'Restarting…'); };\n"
        "if ($('factory_reset')) $('factory_reset').onclick = async () => {\n"
        "  if (!await ask('Erase ALL Wi-Fi credentials, password, SSH keys, and saved settings and reboot into Setup Mode (CCTV-Setup-T23)?', 'Factory Reset', true)) return;\n"
        "  $('factory_reset').disabled = true;\n"
        "  const j = await post('/api/factory-reset', { confirm: '1' });\n"
        "  say('msg_reset', j, 'Erasing all settings and rebooting into Setup Mode (CCTV-Setup-T23)…');\n"
        "  if (!j || !j.ok) $('factory_reset').disabled = false;\n"
        "};",
        "factory_reset_click_js",
    )
    src = replace_exact(
        src,
        "$('clear_auth').hidden = !c.auth_enabled; $('setup_ssid').textContent = c.setup_ssid || 'CCTV-Setup';",
        "$('clear_auth').hidden = !c.auth_enabled; $('setup_ssid').textContent = c.setup_ssid || 'CCTV-Setup-T23';",
        "setup_ssid_default",
    )
    src = replace_exact(
        src,
        "document.addEventListener('visibilitychange', () => { if (!document.hidden) { refresh(); debug(); } syncMedia(); });",
        "document.addEventListener('visibilitychange', () => { if (!document.hidden) { refresh(); debug(); loadHw(); if (curView === 'system') loadOta(); } syncMedia(); });",
        "visibility_load_hw_and_ota",
    )
    return src


def build_setup_html() -> str:
    ref_setup = REF / "setup_v09.html"
    if not ref_setup.is_file():
        raise SystemExit(f"ERROR: upstream setup template not found: {ref_setup}")
    src = ref_setup.read_text(encoding="utf-8").replace("\r\n", "\n")
    src = replace_exact(src, "<title>Camera setup</title>", "<title>open-t23-dual Camera Setup</title>", "setup_title")
    src = replace_exact(
        src,
        '<p class="lead">Choose the Wi-Fi network this camera should join, or show a Wi-Fi QR code to the camera lens.</p>',
        '<p class="lead">Choose the 2.4 GHz Wi-Fi network this camera should join, or hold a Wi-Fi QR code in front of the camera lens.</p>',
        "setup_lead",
    )
    src = replace_exact(
        src,
        '    <div><b>Quick lens QR setup:</b> Hold a standard <code>WIFI:T:WPA;S:…;P:…;;</code> QR code (for example from OpenWrt LuCI <code>camnet.js</code> or your phone) 15–35 cm in front of the camera lens. It connects automatically without using this form.</div>\n',
        '    <div><b>Quick lens QR setup:</b> Hold a standard <code>WIFI:T:WPA;S:…;P:…;;</code> QR code (from your phone or another camera) 15–35 cm in front of the camera lens. It joins automatically without using this form.<div id="qr_live" style="margin-top:6px;font-size:12px;opacity:.85">Camera lens QR scanner active…</div></div>\n',
        "setup_lens_qr_live_status",
    )
    src = replace_exact(
        src,
        "const UI_VER = 'v0.10';",
        "const UI_VER = 'v1.0';",
        "setup_ui_ver",
    )
    src = replace_exact(
        src,
        "load();\n</script>",
        "async function pollQrSetup() {\n"
        "  if (document.hidden || $('form_view').hidden) return;\n"
        "  try {\n"
        "    const r = await fetch('/api/qr/status', { cache: 'no-store' });\n"
        "    if (r.ok) {\n"
        "      const q = await r.json();\n"
        "      const el = $('qr_live');\n"
        "      if (el && q) {\n"
        "        if (q.decoded && q.last_ssid) el.textContent = 'Wi-Fi QR decoded (“' + q.last_ssid + '”) — connecting automatically…';\n"
        "        else if (q.scanning) el.textContent = 'Camera lens scanning for Wi-Fi QR (frame ' + (q.frames || 0) + (q.width ? (' · ' + q.width + '×' + q.height) : '') + ')…';\n"
        "      }\n"
        "    }\n"
        "  } catch (e) {}\n"
        "  setTimeout(pollQrSetup, 1500);\n"
        "}\n"
        "load();\n"
        "setTimeout(pollQrSetup, 800);\n"
        "</script>",
        "setup_poll_qr_status",
    )
    return src


def _form_body(props: dict, required: list[str] | None = None, body_required: bool = True) -> dict:
    schema: dict = {"type": "object", "properties": props}
    if required:
        schema["required"] = required
    return {
        "required": body_required,
        "content": {
            "application/x-www-form-urlencoded": {
                "schema": schema,
            }
        },
    }


def _json_resp(desc: str, schema_ref: str = "#/components/schemas/OkResp") -> dict:
    return {
        "description": desc,
        "content": {"application/json": {"schema": {"$ref": schema_ref}}},
    }


def _post_responses(
    ok_desc: str,
    ok_ref: str = "#/components/schemas/OkResp",
    extra: dict | None = None,
    with_auth: bool = True,
) -> dict:
    out: dict = {
        "200": _json_resp(ok_desc, ok_ref),
        "400": {"$ref": "#/components/responses/BadRequest"},
    }
    if with_auth:
        out["401"] = {"$ref": "#/components/responses/Unauthorized"}
    out["403"] = {"$ref": "#/components/responses/Forbidden"}
    if extra:
        out.update(extra)
    return out


def _get_responses(
    ok_desc: str,
    ok_ref: str = "#/components/schemas/GenericObj",
    extra: dict | None = None,
    with_auth: bool = True,
) -> dict:
    out: dict = {"200": _json_resp(ok_desc, ok_ref)}
    if with_auth:
        out["401"] = {"$ref": "#/components/responses/Unauthorized"}
    if extra:
        out.update(extra)
    return out


def build_openapi() -> dict:
    csrf_param = [{"$ref": "#/components/parameters/CsrfHeader"}]
    ws_proto_param = {"$ref": "#/components/parameters/WsSubprotocol"}
    r403 = {"403": {"$ref": "#/components/responses/Forbidden"}}
    r404 = {"404": {"$ref": "#/components/responses/NotFound"}}
    r409 = {"409": {"$ref": "#/components/responses/Conflict"}}
    r429 = {"429": {"$ref": "#/components/responses/TooManyRequests"}}
    r500 = {"500": {"$ref": "#/components/responses/InternalError"}}
    r503 = {"503": {"$ref": "#/components/responses/ServiceUnavailable"}}
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "open-t23-dual Camera API (O-KAM QC6 Ingenic T23N Dual-Lens)",
            "version": "1.0.0",
            "license": {"name": "GPL-2.0-or-later / MIT"},
            "description": (
                "100% open-source, LAN-first HTTP (:80) and HTTPS (:443) REST + ONVIF + RTSP (:554) + WebSocket API "
                "for the O-KAM QC6 dual-GC1084 Ingenic T23N camera.\n\n"
                "Rules:\n"
                "1. Every POST /api/* endpoint requires header `X-CCTV-Request: 1`.\n"
                "2. Open on LAN after factory reset; once `admin_pass` is configured, HTTP Digest or Basic auth is enforced "
                "(and RTSP :554 enforces HTTP Digest).\n"
                "3. Live browser/AI WebSockets use single-use HMAC tokens from `GET /api/media/token` passed via "
                "`Sec-WebSocket-Protocol: cctv1, <token>`."
            ),
        },
        "servers": [{"url": "/", "description": "This camera (HTTP :80 or HTTPS :443)"}],
        "tags": [
            {"name": "Status & Diagnostics", "description": "Telemetry, hardware probe, events, and Root CA"},
            {"name": "Dual-Lens & Hardware", "description": "PA07 MIPI mux (0/1/Side-by-Side), IR-cut, LEDs, siren"},
            {"name": "PTZ & Presets", "description": "TMI8150B I2C pan/tilt, home, calibration, and presets 1..8"},
            {"name": "Live Media & Snapshot", "description": "JPEG snapshot, media tokens, and fMP4/PCMU WebSockets"},
            {"name": "Settings & Network", "description": "Configuration, watermark, Wi-Fi, time, backup, SSH, setup"},
            {"name": "Firmware OTA", "description": "RAM-staged VP_OTA status and SPI NOR upload"},
            {"name": "NVR & Cloud", "description": "Optional NVR fleet adoption and opt-in Fuss-Cam proxy"},
        ],
        "security": [{"DigestAuth": []}, {"BasicAuth": []}],
        "components": {
            "securitySchemes": {
                "DigestAuth": {"type": "http", "scheme": "digest"},
                "BasicAuth": {"type": "http", "scheme": "basic"},
            },
            "parameters": {
                "CsrfHeader": {
                    "name": "X-CCTV-Request",
                    "in": "header",
                    "required": True,
                    "description": "Anti-CSRF header required on all POST /api/* endpoints",
                    "schema": {"type": "string", "enum": ["1"]},
                },
                "WsSubprotocol": {
                    "name": "Sec-WebSocket-Protocol",
                    "in": "header",
                    "required": True,
                    "description": "Single-use 60 s HMAC token from GET /api/media/token: `cctv1, <token>`",
                    "schema": {"type": "string", "example": "cctv1, <token>"},
                },
            },
            "schemas": {
                "GenericObj": {"type": "object", "additionalProperties": True},
                "OkResp": {
                    "type": "object",
                    "properties": {
                        "ok": {"type": "boolean"},
                        "msg": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
                "ErrResp": {
                    "type": "object",
                    "properties": {
                        "ok": {"type": "boolean", "example": False},
                        "error": {"type": "string"},
                    },
                },
                "HwState": {
                    "type": "object",
                    "properties": {
                        "ok": {"type": "boolean"},
                        "lens": {"type": "integer", "enum": [0, 1, 2]},
                        "lens_mode": {"type": "string", "enum": ["lens0", "lens1", "dual"]},
                        "mipi_switch_gpio": {"type": "integer", "example": 7},
                        "ircut": {"type": "string", "enum": ["day", "night"]},
                        "ir_led": {"type": "integer", "minimum": 0, "maximum": 100},
                        "white_led": {"type": "integer", "minimum": 0, "maximum": 100},
                        "siren": {"type": "integer", "enum": [0, 1]},
                        "spk_pa": {"type": "integer", "enum": [0, 1]},
                        "ldr_raw": {"type": "integer"},
                    },
                    "additionalProperties": True,
                },
                "OtaStatus": {
                    "type": "object",
                    "properties": {
                        "ok": {"type": "boolean"},
                        "platform": {"type": "string", "example": "open-t23-dual"},
                        "ota_mode": {"type": "string", "example": "vp-ota"},
                        "ab_mode": {"type": "boolean", "example": False},
                        "running_slot": {"type": "string", "example": "mtd2"},
                        "active_slot": {"type": "string", "example": "mtd2"},
                        "inactive_slot": {"type": "string", "example": ""},
                        "try_slot": {"type": "string", "example": ""},
                        "try_left": {"type": "integer", "example": 0},
                        "slot_bytes": {"type": "integer", "example": 6600000},
                        "max_ota_bytes": {"type": "integer", "example": 6600000},
                        "fw_version": {"type": "string"},
                        "fw_sha256": {"type": "string"},
                    },
                    "additionalProperties": True,
                },
            },
            "responses": {
                "BadRequest": _json_resp("Invalid parameters", "#/components/schemas/ErrResp"),
                "Unauthorized": _json_resp("Authentication required", "#/components/schemas/ErrResp"),
                "Forbidden": _json_resp("Missing X-CCTV-Request header, setup mode, or password required", "#/components/schemas/ErrResp"),
                "NotFound": _json_resp("Resource not found or endpoint inactive in current mode", "#/components/schemas/ErrResp"),
                "Conflict": _json_resp("Conflicting state (e.g., already adopted, busy, or full)", "#/components/schemas/ErrResp"),
                "TooManyRequests": _json_resp("Cooldown or rate limit active", "#/components/schemas/ErrResp"),
                "InternalError": _json_resp("Hardware or system command failed", "#/components/schemas/ErrResp"),
                "ServiceUnavailable": _json_resp("Service or capture ring temporarily unavailable", "#/components/schemas/ErrResp"),
            },
        },
        "paths": {
            "/api/status": {
                "get": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "Camera status, RTSP URLs, PTZ position, and active ONVIF events",
                    "responses": _get_responses("Status JSON"),
                }
            },
            "/api/debug": {
                "get": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "System health, memory, watchdog, Wi-Fi RSSI, privacy audit, and rotated logs",
                    "responses": _get_responses("Diagnostics JSON"),
                }
            },
            "/api/hwprobe": {
                "get": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "Read-only T23N dual-GC1084, TMI8150B (/dev/key_gpio) and mtd5 PCAM CRC-32 diagnostics",
                    "responses": _get_responses("Hardware probe JSON", extra=r500),
                }
            },
            "/api/events": {
                "get": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "Active ONVIF DigitalInput states, event history, and Front Button (PB22/PB19) events",
                    "responses": _get_responses("Events and front button state"),
                }
            },
            "/api/event": {
                "post": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "Inject external ONVIF DigitalInput event (fall | presence | button1 | button2)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "type": {"type": "string", "enum": ["fall", "presence", "button1", "button2"]},
                        "state": {"type": "string", "enum": ["0", "1"]},
                        "hold": {"type": "integer", "minimum": 1, "maximum": 3600, "description": "Hold seconds (1..3600)"},
                    }, required=["type"]),
                    "responses": _post_responses("Event recorded"),
                }
            },
            "/ca.crt": {
                "get": {
                    "tags": ["Status & Diagnostics"],
                    "summary": "Download per-device ECDSA P-256 Root CA certificate (PEM)",
                    "security": [],
                    "responses": {
                        "200": {"description": "PEM Root CA certificate", "content": {"application/x-x509-ca-cert": {"schema": {"type": "string"}}}},
                        "404": {"description": "TLS CA not yet generated", "content": {"text/plain": {"schema": {"type": "string"}}}},
                    },
                }
            },
            "/api/hw": {
                "get": {
                    "tags": ["Dual-Lens & Hardware"],
                    "summary": "Read active lens (0/1/2/3), IR-cut filter, IR LED, floodlight, siren, and LDR state",
                    "responses": _get_responses("Hardware state", "#/components/schemas/HwState", extra=r500),
                },
                "post": {
                    "tags": ["Dual-Lens & Hardware"],
                    "summary": "Control dual-lens MIPI mux (single, side-by-side, or top/bottom stacked), IR-cut, IR LED, floodlight, or siren",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "cmd": {"type": "string", "enum": ["lens", "ircut", "ir_led", "white_led", "siren"]},
                        "val": {"type": "string", "description": "lens: 0|1|2|3|primary|secondary|dual|sbs|both|top_bottom|tb|stack|stacked|vertical; ircut: day|night|0|1; ir_led/white_led: 0..100|on|off|toggle; siren: on|off|toggle|0|1"},
                    }, required=["cmd", "val"]),
                    "responses": _post_responses("Updated hardware state", "#/components/schemas/HwState", extra=r500),
                },
            },
            "/api/ptz": {
                "post": {
                    "tags": ["PTZ & Presets"],
                    "summary": "Web UI / continuous (cardinal + diagonal) / absolute / relative / home PTZ control on TMI8150B",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "move": {"type": "string", "enum": ["left", "right", "up", "down", "up_left", "up_right", "down_left", "down_right", "stop", "home", "set_home", "abs", "rel"]},
                        "speed": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                        "pan": {"type": "number", "minimum": -2.0, "maximum": 2.0, "description": "Absolute pan (-1..1) or fallback relative delta (-2..2)"},
                        "tilt": {"type": "number", "minimum": -2.0, "maximum": 2.0, "description": "Absolute tilt (-1..1) or fallback relative delta (-2..2)"},
                        "dx": {"type": "number", "minimum": -2.0, "maximum": 2.0, "description": "Relative pan delta for move=rel (-2..2)"},
                        "dy": {"type": "number", "minimum": -2.0, "maximum": 2.0, "description": "Relative tilt delta for move=rel (-2..2)"},
                        "timeout_ms": {"type": "integer", "minimum": 300, "maximum": 10000, "description": "Auto-stop deadline for continuous moves (300..10000 ms)"},
                    }, required=["move"]),
                    "responses": _post_responses("PTZ command executed", extra=r500),
                }
            },
            "/api/ptz/status": {
                "get": {
                    "tags": ["PTZ & Presets"],
                    "summary": "Current normalized pan/tilt coordinates, hardware steps, live motor moving flag, optical span metadata (pan_span_deg, tilt_span_deg, tilt_zero_pitch_deg), and calibration status",
                    "responses": _get_responses("PTZ status"),
                }
            },
            "/api/ptz/t23": {
                "post": {
                    "tags": ["PTZ & Presets"],
                    "summary": "Direct TMI8150B motor commands (dir, move, goto, stop, home, set-home, calibrate, privacy, status, preset-*)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "action": {"type": "string", "enum": ["dir", "move", "goto", "stop", "home", "set-home", "calibrate", "privacy", "status", "preset-list", "preset-go", "preset-set", "preset-del"]},
                        "dir": {"type": "string", "enum": ["up", "down", "left", "right", "stop"], "description": "Required when action=dir"},
                        "speed": {"type": "integer", "minimum": 1, "maximum": 10, "description": "Optional motor speed (1..10) when action=dir"},
                        "x": {"type": "integer", "description": "Step delta (action=move) or target step (action=goto)"},
                        "y": {"type": "integer", "description": "Step delta (action=move) or target step (action=goto)"},
                        "index": {"type": "integer", "minimum": 1, "maximum": 8, "description": "Preset slot (1..8) for preset-go/preset-set/preset-del"},
                    }, required=["action"]),
                    "responses": _post_responses("Direct TMI8150B response", extra=r500),
                }
            },
            "/api/ptz/presets": {
                "get": {
                    "tags": ["PTZ & Presets"],
                    "summary": "List saved PTZ presets (slots 1..8)",
                    "responses": _get_responses("Preset list"),
                },
                "post": {
                    "tags": ["PTZ & Presets"],
                    "summary": "Save, recall, or remove a PTZ preset (slots 1..8)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "action": {"type": "string", "enum": ["set", "goto", "remove"]},
                        "token": {"type": "string", "pattern": "^[1-8]$", "description": "Preset slot 1..8 (optional on action=set; auto-assigns first free slot)"},
                        "speed": {"type": "number", "minimum": 0.1, "maximum": 1.0},
                    }, required=["action"]),
                    "responses": _post_responses("Preset updated", extra={**r404, **r409}),
                },
            },
            "/api/ptz/calibrate": {
                "post": {
                    "tags": ["PTZ & Presets"],
                    "summary": "Start or abort TMI8150B pan/tilt homing calibration (60 s cooldown)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "action": {"type": "string", "enum": ["start", "abort"]},
                    }),
                    "responses": _post_responses("Calibration status", extra={**r429, **r500}),
                }
            },
            "/api/snapshot.jpg": {
                "get": {
                    "tags": ["Live Media & Snapshot"],
                    "summary": "Hardware-encoded JPEG snapshot (640x368 single-lens or side-by-side)",
                    "responses": {
                        "200": {"description": "JPEG frame", "content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}},
                        "401": {"$ref": "#/components/responses/Unauthorized"},
                        **r503,
                    },
                }
            },
            "/api/media/token": {
                "get": {
                    "tags": ["Live Media & Snapshot"],
                    "summary": "Issue single-use 60 s HMAC WebSocket tokens for video, audio, and (password-gated) 2-way talk",
                    "responses": _get_responses("Scoped media tokens and ws_port"),
                }
            },
            "/ws/video": {
                "get": {
                    "tags": ["Live Media & Snapshot"],
                    "summary": "WebSocket fMP4 H.264 stream (port 8081 or WSS :443; Sec-WebSocket-Protocol: cctv1, <video_token>)",
                    "security": [],
                    "parameters": [
                        ws_proto_param,
                        {"name": "stream", "in": "query", "required": False, "schema": {"type": "string", "enum": ["sd", "hd"], "default": "sd"}},
                    ],
                    "responses": {
                        "101": {"description": "WebSocket upgrade — binary fMP4 segments + JSON info/status messages"},
                        "401": {"$ref": "#/components/responses/Unauthorized"},
                        **r503,
                    },
                }
            },
            "/ws/audio": {
                "get": {
                    "tags": ["Live Media & Snapshot"],
                    "summary": "WebSocket 8 kHz mono G.711 PCMU microphone stream (Sec-WebSocket-Protocol: cctv1, <audio_token>)",
                    "security": [],
                    "parameters": [ws_proto_param],
                    "responses": {
                        "101": {"description": "WebSocket upgrade — binary PCMU packets + dBFS level JSON"},
                        "401": {"$ref": "#/components/responses/Unauthorized"},
                        **r503,
                    },
                }
            },
            "/ws/talk": {
                "get": {
                    "tags": ["Live Media & Snapshot"],
                    "summary": "WebSocket 2-way speaker backchannel (160-byte 8 kHz PCMU frames; requires camera password)",
                    "security": [],
                    "parameters": [ws_proto_param],
                    "responses": {
                        "101": {"description": "WebSocket upgrade — send binary PCMU frames to speaker"},
                        "401": {"$ref": "#/components/responses/Unauthorized"},
                        **r503,
                    },
                }
            },
            "/api/config": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Read persisted camera configuration (secrets redacted)",
                    "responses": _get_responses("Configuration JSON"),
                },
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Update camera name, timezone, watermark/label, pan/tilt invert, network, password, internet, or mediad",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "name": {"type": "string"},
                        "label": {"type": "string"},
                        "watermark": {"type": "string", "enum": ["0", "1"]},
                        "tz": {"type": "string"},
                        "pan_invert": {"type": "string", "enum": ["0", "1"]},
                        "tilt_invert": {"type": "string", "enum": ["0", "1"]},
                        "mediad": {"type": "string", "enum": ["0", "1"]},
                        "internet": {"type": "string", "enum": ["0", "1"]},
                        "net_mode": {"type": "string", "enum": ["dhcp", "static"]},
                        "ip": {"type": "string"},
                        "mask": {"type": "string"},
                        "gw": {"type": "string"},
                        "dns": {"type": "string"},
                        "ntp": {"type": "string"},
                        "admin_user": {"type": "string"},
                        "admin_pass": {"type": "string"},
                        "clear_auth": {"type": "string", "enum": ["1"]},
                    }),
                    "responses": _post_responses("Configuration updated", extra=r500),
                },
            },
            "/api/wifi/scan": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Trigger or read background 2.4 GHz Wi-Fi scan results on wlan0 (AIC8800DC)",
                    "responses": _get_responses("Wi-Fi scan results"),
                }
            },
            "/api/wifi": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Switch to a new 2.4 GHz Wi-Fi network (reverts to previous network on failure)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "ssid": {"type": "string"},
                        "password": {"type": "string"},
                    }, required=["ssid"]),
                    "responses": _post_responses("Wi-Fi switch queued"),
                }
            },
            "/api/qr/status": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Camera-lens QR quick-setup & reader status (scanning state, frames decoded, mode, SSID or decoded text; Wi-Fi password is never returned)",
                    "responses": _get_responses("QR scanner status JSON"),
                }
            },
            "/api/qr": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Start or stop camera-lens QR scanner (t23-qrsetup): scan_wifi (auto-join WIFI: QR), read_any (decode arbitrary QR text), or stop",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "action": {"type": "string", "enum": ["scan_wifi", "read_any", "stop"]},
                    }, required=["action"]),
                    "responses": _post_responses("QR scanner state updated", extra={**r409, **r429, **r500}),
                }
            },
            "/api/setup/info": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Setup hotspot metadata and scanned 2.4 GHz APs (active only in AP setup mode)",
                    "security": [],
                    "responses": _get_responses("Setup info JSON", extra=r404, with_auth=False),
                }
            },
            "/api/setup": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Submit initial Wi-Fi STA credentials while in AP setup mode",
                    "security": [],
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "ssid": {"type": "string"},
                        "password": {"type": "string"},
                        "name": {"type": "string"},
                        "label": {"type": "string"},
                        "tz": {"type": "string"},
                        "admin_pass": {"type": "string"},
                        "net_mode": {"type": "string", "enum": ["dhcp", "static"]},
                        "ip": {"type": "string"},
                        "mask": {"type": "string"},
                        "gw": {"type": "string"},
                        "dns": {"type": "string"},
                        "epoch": {"type": "integer"},
                    }, required=["ssid"]),
                    "responses": _post_responses("Setup accepted", extra=r404, with_auth=False),
                }
            },
            "/api/time": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Set camera system clock from Unix epoch seconds",
                    "parameters": csrf_param,
                    "requestBody": _form_body({"epoch": {"type": "integer"}}, required=["epoch"]),
                    "responses": _post_responses("Clock updated"),
                }
            },
            "/api/ssh": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Read key-only Dropbear SSH state, host fingerprint, and authorized public keys",
                    "responses": _get_responses("SSH state JSON"),
                },
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Enable/disable SSH (physical reset button PB26 confirm required to enable) or add/remove public keys",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "enabled": {"type": "string", "enum": ["0", "1"]},
                        "add_key": {"type": "string"},
                        "remove_key": {"type": "string"},
                    }),
                    "responses": _post_responses("Updated SSH state", extra={**r404, **r500}),
                },
            },
            "/api/export": {
                "get": {
                    "tags": ["Settings & Network"],
                    "summary": "Download plain-text camera settings backup",
                    "responses": {
                        "200": {"description": "Settings backup text", "content": {"text/plain": {"schema": {"type": "string"}}}},
                        "401": {"$ref": "#/components/responses/Unauthorized"},
                    },
                }
            },
            "/api/import": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Restore camera settings backup and schedule reboot",
                    "parameters": csrf_param,
                    "requestBody": _form_body({"data": {"type": "string"}}, required=["data"]),
                    "responses": _post_responses("Settings restored; rebooting"),
                }
            },
            "/api/reboot": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Sync persisted config to SD and reboot camera",
                    "parameters": csrf_param,
                    "responses": _post_responses("Reboot scheduled"),
                }
            },
            "/api/factory-reset": {
                "post": {
                    "tags": ["Settings & Network"],
                    "summary": "Erase all user settings, Wi-Fi credentials, password, SSH keys, and SD persisted config, then reboot into Setup Mode (CCTV-Setup-T23)",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "confirm": {"type": "string", "enum": ["1"], "description": "Must be '1' to confirm destructive factory reset"},
                    }, required=["confirm"]),
                    "responses": _post_responses("Factory reset scheduled", extra=r403),
                }
            },
            "/api/ota/status": {
                "get": {
                    "tags": ["Firmware OTA"],
                    "summary": "Query VP_OTA mode, max image budget (6.6 MiB), firmware version, and build SHA-256",
                    "responses": _get_responses("OTA status", "#/components/schemas/OtaStatus", extra=r403),
                }
            },
            "/api/ota/upload": {
                "post": {
                    "tags": ["Firmware OTA"],
                    "summary": "Upload and flash VP_OTA_*.bin from RAM (requires camera password + X-OTA-Target: open-t23-dual)",
                    "parameters": [
                        {"$ref": "#/components/parameters/CsrfHeader"},
                        {"name": "X-OTA-Target", "in": "header", "required": True, "schema": {"type": "string", "enum": ["open-t23-dual"]}},
                        {"name": "X-OTA-SHA256", "in": "header", "required": False, "schema": {"type": "string", "pattern": "^[0-9a-fA-F]{64}$"}},
                        {"name": "X-OTA-DryRun", "in": "header", "required": False, "schema": {"type": "string", "enum": ["1"]}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
                    },
                    "responses": _post_responses("VP_OTA verified and flashed; rebooting", extra={**r409, **r500}),
                }
            },
            "/api/fusscam": {
                "get": {
                    "tags": ["NVR & Cloud"],
                    "summary": "Inspect optional opt-in Fuss-Cam TLS/WSS relay status (requires camera password)",
                    "responses": _get_responses("Fuss-Cam relay status", extra=r403),
                },
                "post": {
                    "tags": ["NVR & Cloud"],
                    "summary": "Configure, register/pair, or unpair optional Fuss-Cam proxy",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "action": {"type": "string", "enum": ["save", "pair", "unpair"]},
                        "enabled": {"type": "string", "enum": ["0", "1"]},
                        "stream": {"type": "string", "enum": ["sd", "hd"]},
                        "server": {"type": "string"},
                        "label": {"type": "string"},
                    }, required=["action"]),
                    "responses": _post_responses("Fuss-Cam state updated"),
                },
            },
            "/api/adopt/info": {
                "get": {
                    "tags": ["NVR & Cloud"],
                    "summary": "Unauthenticated read-only NVR discovery & adoption capability summary",
                    "security": [],
                    "responses": _get_responses("Adoption info", extra=r403, with_auth=False),
                }
            },
            "/api/adopt": {
                "post": {
                    "tags": ["NVR & Cloud"],
                    "summary": "Adopt camera into an IP-locked local NVR fleet",
                    "parameters": csrf_param,
                    "requestBody": _form_body({
                        "nvr_host": {"type": "string"},
                        "nvr_ip": {"type": "string"},
                        "admin_user": {"type": "string"},
                        "admin_pass": {"type": "string"},
                        "managed_since": {"type": "string"},
                        "name": {"type": "string"},
                        "ntp": {"type": "string"},
                        "tz": {"type": "string"},
                        "mediad": {"type": "string", "enum": ["0", "1"]},
                    }, required=["nvr_host"]),
                    "responses": _post_responses("Camera adopted", extra={**r409, **r500}),
                }
            },
            "/api/unadopt": {
                "post": {
                    "tags": ["NVR & Cloud"],
                    "summary": "Release camera from NVR-managed mode (requires HTTP Digest auth)",
                    "security": [{"DigestAuth": []}],
                    "parameters": csrf_param,
                    "requestBody": _form_body({"clear_auth": {"type": "string", "enum": ["0", "1"]}}, body_required=False),
                    "responses": _post_responses("Camera unadopted", extra=r409),
                }
            },
        },
    }


def build_docs_html() -> str:
    return """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>open-t23-dual OpenAPI 3.0.3 Docs</title>
<style>
:root{color-scheme:light dark;--bg:#F2F2F7;--card:#FFFFFF;--fill:#E9E9EE;--text:#1C1C1E;--sub:#6E6E73;--sep:rgba(60,60,67,.2);--accent:#0071E3;--get:#1E7A35;--post:#B25000;--ws:#5E5CE6;--code:#F2F2F7}
@media (prefers-color-scheme:dark){:root{--bg:#000000;--card:#1C1C1E;--fill:#2C2C2E;--text:#F5F5F7;--sub:#98989F;--sep:rgba(84,84,88,.55);--accent:#2997FF;--get:#30D158;--post:#FF9F0A;--ws:#8E8CFF;--code:#0E0E10}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:15px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",system-ui,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px 48px}
h1{margin:0 0 6px;font-size:26px}
.sub{color:var(--sub);margin:0 0 16px;white-space:pre-line}
.bar{display:flex;flex-wrap:wrap;gap:10px;margin:0 0 18px;align-items:center}
input[type=search],input.fval,select.fval{padding:8px 10px;border-radius:8px;border:1px solid var(--sep);background:var(--card);color:var(--text);font:inherit}
input[type=search]{flex:1;min-width:200px;padding:9px 12px;border-radius:10px}
.btn{display:inline-flex;align-items:center;padding:8px 14px;border-radius:10px;border:0;background:var(--accent);color:#fff;font:600 14px/1.2 inherit;cursor:pointer;text-decoration:none}
.btn.sec{background:var(--fill);color:var(--text)}
.btn:disabled{opacity:.5;cursor:default}
.tag{margin:22px 0 8px;font-size:13px;font-weight:700;text-transform:uppercase;letter-spacing:.04em;color:var(--sub)}
.ep{background:var(--card);border-radius:12px;margin-bottom:10px;overflow:hidden;border:1px solid var(--sep)}
.ep summary{display:flex;align-items:center;gap:10px;padding:11px 14px;cursor:pointer;list-style:none}
.ep summary::-webkit-details-marker{display:none}
.m{font:700 12px/1 ui-monospace,Consolas,monospace;padding:4px 8px;border-radius:6px;color:#fff;min-width:48px;text-align:center}
.m.get{background:var(--get)}.m.post{background:var(--post)}.m.ws{background:var(--ws)}
.path{font:600 14px/1.3 ui-monospace,Consolas,monospace}
.sum{color:var(--sub);font-size:13.5px;margin-left:auto;text-align:right}
.body{padding:0 14px 14px;border-top:1px solid var(--sep)}
.kv{margin:10px 0 4px;font-size:12.5px;font-weight:700;color:var(--sub);text-transform:uppercase}
pre{margin:6px 0 0;padding:10px 12px;border-radius:8px;background:var(--code);font:12px/1.45 ui-monospace,Consolas,monospace;overflow:auto;max-height:300px;white-space:pre-wrap;overflow-wrap:anywhere}
.pform{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:8px;margin-top:8px}
.pfield{display:flex;flex-direction:column;gap:3px;font-size:12.5px;color:var(--sub)}
.pfield label{font-weight:600;color:var(--text)}
.err{color:#FF6961;font-weight:600}
</style>
</head>
<body>
<main>
  <h1 id="title">open-t23-dual OpenAPI 3.0.3</h1>
  <p class="sub" id="desc">Loading /openapi.json…</p>
  <div class="bar">
    <input type="search" id="q" placeholder="Filter endpoints, methods, parameters, or descriptions…" aria-label="Filter endpoints">
    <a class="btn sec" href="/">← Camera UI</a>
    <a class="btn sec" href="/openapi.json" download="openapi.json">Download openapi.json</a>
    <button type="button" class="btn sec" id="raw_btn">Show Raw JSON</button>
  </div>
  <pre id="raw_box" hidden></pre>
  <div id="list"></div>
</main>
<script>
const $ = id => document.getElementById(id);
const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const VALID_METHODS = new Set(['get', 'post', 'put', 'patch', 'delete', 'head', 'options', 'trace']);
const NO_POST_TRY = new Set(['/api/reboot', '/api/factory-reset', '/api/import', '/api/ota/upload', '/api/unadopt', '/api/adopt', '/api/setup']);
let specData = null, trySeq = 0;

function resolveRef(ptr) {
  if (!specData || typeof ptr !== 'string' || !ptr.startsWith('#/')) return null;
  let cur = specData;
  for (const part of ptr.slice(2).split('/')) {
    const k = part.replace(/~1/g, '/').replace(/~0/g, '~');
    if (cur && Object.prototype.hasOwnProperty.call(cur, k)) cur = cur[k];
    else return null;
  }
  return cur;
}

function expandRefs(val, seen) {
  if (val == null || typeof val !== 'object') return val;
  if (Array.isArray(val)) return val.map(x => expandRefs(x, seen));
  if (typeof val.$ref === 'string' && val.$ref.startsWith('#/')) {
    const ref = val.$ref;
    if (seen.has(ref)) return { $ref: ref };
    const target = resolveRef(ref);
    if (!target) return val;
    const next = new Set(seen); next.add(ref);
    return expandRefs(target, next);
  }
  const out = {};
  for (const [k, v] of Object.entries(val)) out[k] = expandRefs(v, seen);
  return out;
}

function opHaystack(mUp, path, tag, op, params, reqBody) {
  const parts = [mUp, path, tag, op.summary || '', op.description || ''];
  if (Array.isArray(params)) for (const p of params) if (p && p.name) parts.push(p.name, p.description || '');
  const form = reqBody && reqBody.content && reqBody.content['application/x-www-form-urlencoded'];
  const props = form && form.schema && form.schema.properties;
  if (props) for (const [k, v] of Object.entries(props)) parts.push(k, (v && v.description) || '');
  return parts.join(' ').toLowerCase();
}

function render(filter) {
  const box = $('list');
  if (!specData || !specData.paths) { box.textContent = ''; return; }
  const q = (filter || '').trim().toLowerCase();
  const groups = {};
  for (const [path, ops] of Object.entries(specData.paths)) {
    if (!ops || typeof ops !== 'object') continue;
    for (const [method, op] of Object.entries(ops)) {
      const mLow = method.toLowerCase();
      if (!VALID_METHODS.has(mLow) || !op || typeof op !== 'object') continue;
      const mUp = path.startsWith('/ws/') ? 'WS' : mLow.toUpperCase();
      const tag = (op.tags && op.tags[0]) || 'General';
      const params = op.parameters ? expandRefs(op.parameters, new Set()) : null;
      const reqBody = op.requestBody ? expandRefs(op.requestBody, new Set()) : null;
      const responses = expandRefs(op.responses || {}, new Set());
      const hay = opHaystack(mUp, path, tag, op, params, reqBody);
      if (q && hay.indexOf(q) < 0) continue;
      (groups[tag] = groups[tag] || []).push({ path, method: mLow, mUp, op, params, reqBody, responses });
    }
  }
  let html = '';
  for (const [tag, items] of Object.entries(groups)) {
    html += '<h2 class="tag">' + esc(tag) + ' (' + items.length + ')</h2>';
    for (const it of items) {
      const cls = it.mUp === 'WS' ? 'ws' : it.method;
      const eid = 'try_' + (++trySeq);
      const canTryGet = it.mUp === 'GET' && !it.path.endsWith('.jpg') && it.path !== '/api/export';
      const formSchema = it.mUp === 'POST' && !NO_POST_TRY.has(it.path) &&
        it.reqBody && it.reqBody.content && it.reqBody.content['application/x-www-form-urlencoded'] &&
        it.reqBody.content['application/x-www-form-urlencoded'].schema;
      html += '<details class="ep"><summary><span class="m ' + esc(cls) + '">' + esc(it.mUp) + '</span>' +
        '<span class="path">' + esc(it.path) + '</span><span class="sum">' + esc(it.op.summary || '') + '</span></summary><div class="body">';
      if (it.op.description) {
        html += '<p class="sub" style="margin:10px 0 4px">' + esc(it.op.description) + '</p>';
      }
      if (it.params && it.params.length) {
        html += '<div class="kv">Parameters</div><pre>' + esc(JSON.stringify(it.params, null, 2)) + '</pre>';
      }
      if (it.reqBody) {
        html += '<div class="kv">Request Body</div><pre>' + esc(JSON.stringify(it.reqBody, null, 2)) + '</pre>';
      }
      html += '<div class="kv">Responses</div><pre>' + esc(JSON.stringify(it.responses, null, 2)) + '</pre>';
      if (canTryGet) {
        html += '<div style="margin-top:10px"><button type="button" class="btn sec try-get" data-path="' + esc(it.path) + '" data-out="' + esc(eid) + '">Try GET ' + esc(it.path) + '</button><pre id="' + esc(eid) + '" hidden></pre></div>';
      } else if (formSchema && formSchema.properties) {
        const reqSet = new Set(formSchema.required || []);
        const fid = 'form_' + trySeq;
        html += '<form class="try-post-form" id="' + esc(fid) + '" data-path="' + esc(it.path) + '" data-out="' + esc(eid) + '" style="margin-top:10px"><div class="pform">';
        for (const [k, prop] of Object.entries(formSchema.properties)) {
          const reqMark = reqSet.has(k) ? ' *' : '';
          html += '<div class="pfield"><label>' + esc(k + reqMark) + '</label>';
          if (prop && Array.isArray(prop.enum)) {
            html += '<select class="fval" name="' + esc(k) + '"><option value="">(omit)</option>' +
              prop.enum.map(v => '<option value="' + esc(v) + '">' + esc(v) + '</option>').join('') + '</select>';
          } else {
            html += '<input class="fval" name="' + esc(k) + '" placeholder="' + esc((prop && (prop.description || prop.type)) || '') + '">';
          }
          html += '</div>';
        }
        html += '</div><div style="margin-top:10px"><button type="submit" class="btn sec">Try POST ' + esc(it.path) + '</button></div><pre id="' + esc(eid) + '" hidden></pre></form>';
      }
      html += '</div></details>';
    }
  }
  box.innerHTML = html || '<p class="sub">No endpoints match that filter.</p>';
  box.querySelectorAll('.try-get').forEach(btn => {
    btn.onclick = async () => {
      if (btn.disabled) return;
      btn.disabled = true;
      const out = $(btn.dataset.out);
      out.hidden = false; out.textContent = 'Requesting…';
      try {
        const opts = { cache: 'no-store' };
        if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opts.signal = AbortSignal.timeout(8000);
        const r = await fetch(btn.dataset.path, opts);
        const txt = await r.text();
        let pretty = txt;
        try { pretty = JSON.stringify(JSON.parse(txt), null, 2); } catch (e) {}
        out.textContent = 'HTTP ' + r.status + '\\n' + pretty;
      } catch (e) { out.textContent = 'Error: ' + (e && e.message ? e.message : String(e)); }
      finally { btn.disabled = false; }
    };
  });
  box.querySelectorAll('.try-post-form').forEach(form => {
    form.onsubmit = async ev => {
      ev.preventDefault();
      const btn = form.querySelector('button[type=submit]');
      if (btn.disabled) return;
      btn.disabled = true;
      const out = $(form.dataset.out);
      out.hidden = false; out.textContent = 'Sending POST…';
      const body = new URLSearchParams();
      for (const el of form.querySelectorAll('.fval')) {
        if (el.value !== '') body.append(el.name, el.value);
      }
      try {
        const opts = {
          method: 'POST',
          cache: 'no-store',
          headers: { 'X-CCTV-Request': '1', 'Content-Type': 'application/x-www-form-urlencoded' },
          body,
        };
        if (typeof AbortSignal !== 'undefined' && AbortSignal.timeout) opts.signal = AbortSignal.timeout(8000);
        const r = await fetch(form.dataset.path, opts);
        const txt = await r.text();
        let pretty = txt;
        try { pretty = JSON.stringify(JSON.parse(txt), null, 2); } catch (e) {}
        out.textContent = 'HTTP ' + r.status + '\\n' + pretty;
      } catch (e) { out.textContent = 'Error: ' + (e && e.message ? e.message : String(e)); }
      finally { btn.disabled = false; }
    };
  });
}
$('q').oninput = () => render($('q').value);
$('raw_btn').onclick = () => {
  const rb = $('raw_box');
  rb.hidden = !rb.hidden;
  $('raw_btn').textContent = rb.hidden ? 'Show Raw JSON' : 'Hide Raw JSON';
};
fetch('/openapi.json', { cache: 'no-store' })
  .then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
  .then(spec => {
    specData = spec;
    $('title').textContent = (spec.info && spec.info.title) ? spec.info.title : 'open-t23-dual OpenAPI 3.0.3';
    $('desc').textContent = (spec.info && spec.info.description) ? spec.info.description : '';
    $('raw_box').textContent = JSON.stringify(spec, null, 2);
    render('');
  })
  .catch(err => {
    $('desc').className = 'err';
    $('desc').textContent = 'Failed to load /openapi.json: ' + (err && err.message ? err.message : String(err));
  });
</script>
</body>
</html>
"""


def main() -> int:
    WEB_OUT.mkdir(parents=True, exist_ok=True)
    idx = build_index_html()
    stp = build_setup_html()
    spec = build_openapi()
    docs = build_docs_html()
    (WEB_OUT / "index.html").write_text(idx, encoding="utf-8", newline="\n")
    (WEB_OUT / "setup.html").write_text(stp, encoding="utf-8", newline="\n")
    (WEB_OUT / "openapi.json").write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8", newline="\n")
    (WEB_OUT / "docs.html").write_text(docs, encoding="utf-8", newline="\n")
    assert 'id="v_pano"' in idx and 'id="pano_gl"' in idx and 'GPano:ProjectionType' in idx, "pano360 missing from index.html"
    assert 'id="hw_qr_wifi"' in idx and '/api/qr/status' in idx and '/api/qr/status' in stp, "QR scanner UI missing"
    assert 'id="plens3"' in idx and 'id="factory_reset"' in idx, "Toolbar lens switcher or Factory Reset button missing"
    assert '/api/qr' in spec["paths"] and '/api/qr/status' in spec["paths"] and '/api/factory-reset' in spec["paths"], "QR or factory-reset endpoints missing from openapi.json"
    print(f"[OK] Built web assets: index.html ({len(idx)} B), setup.html ({len(stp)} B), docs.html ({len(docs)} B), openapi.json ({len(spec['paths'])} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

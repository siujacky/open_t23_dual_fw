#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Zero-Flash-Footprint Apple HIG 360° Room Panorama Stitcher & Google Street View-Style Viewer
injected into open-t23-dual index.html at build time by build_web_ui.py.

Runs 100% client-side in the browser (0 extra RAM/CPU/flash on the T23N camera):
  - Powered by echamudi/opencv-wasm (OpenCV 4.3 WebAssembly) running in a strict-CSP zero-eval
    background Web Worker (zero UI freeze!), with automatic offline Built-In JS fallback
  - Calibrated O-KAM QC6 T23N Dual-Lens (GC1084 Lens 0 PTZ gimbal) optics (355° pan full-circle
    closure, 90° tilt span, +10° mechanical tilt=0 pitch offset, 66° rectilinear HFOV, k1=-0.08)
  - Horizon-anchored safe snake-pattern PTZ grid scanner (Quick 360° Horizon, Full Room Sphere,
    Ultra Hemisphere) + Continuous-Pan Slit-Scan (Pushbroom Strip) with vertical k1 undistortion
  - OSD timestamp top-bar masking (zero floating timestamp ghosts, zero false keypoints)
  - CLAHE + dual AKAZE & ORB feature extraction + BFMatcher Lowe ratio + RANSAC homography
  - Joint optical self-calibration (HFOV, k1, pan_span, pitch offset, roll) + SO(3) 3D bundle
    adjustment with motor-prior regularization (never drops blank-wall shots!)
  - OpenCV cv.remap bicubic monotonic radial-undistortion spherical warping
  - Median-ratio well-exposed per-channel RGB exposure & white-balance equalization
  - Dynamic-programming minimum-error anti-ghosting seam finder (no split heads / double edges)
  - 5-level OpenCV cv.pyrDown/cv.pyrUp true Laplacian pyramid multi-band blending (64 px circular wrap)
  - Silky ambient zenith/nadir dome cap fill + automatic clean rectangular Flat Panorama cropping
  - 60 FPS WebGL1 rectilinear 360° Street View sphere renderer + GPano XMP JPEG + Flat PNG + IndexedDB
"""

PANO_CSS = r"""
.pstage{position:relative;width:100%;aspect-ratio:16/10;min-height:300px;max-height:66vh;background:radial-gradient(ellipse at 50% 45%,#1a2030 0%,#0b0d13 100%);overflow:hidden;touch-action:none;user-select:none;-webkit-user-select:none;cursor:grab}
.pstage.drag{cursor:grabbing}
.pstage:focus-visible{outline:2px solid var(--accent);outline-offset:-2px}
.pstage canvas.pmain{position:absolute;inset:0;width:100%;height:100%;display:block}
.phud-tl{position:absolute;top:12px;left:12px;z-index:4;display:flex;flex-wrap:wrap;align-items:center;gap:6px;pointer-events:none}
.phud-tr{position:absolute;top:12px;right:12px;z-index:4;pointer-events:none}
.phud-pill{display:inline-flex;align-items:center;gap:6px;padding:5px 10px;border-radius:999px;background:rgba(16,18,24,.72);-webkit-backdrop-filter:saturate(180%) blur(14px);backdrop-filter:saturate(180%) blur(14px);border:1px solid rgba(255,255,255,.14);color:#F5F5F7;font-size:12px;font-weight:600;font-variant-numeric:tabular-nums;letter-spacing:-.01em}
.phud-pill.eng{color:rgba(245,245,247,.78);font-weight:500}
.phud-pill.cv{color:#30D158;border-color:rgba(48,209,88,.35)}
.pradar{width:76px;height:76px;border-radius:50%;background:rgba(16,18,24,.68);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);border:1px solid rgba(255,255,255,.16);display:block}
.preticle{position:absolute;left:50%;top:50%;width:26px;height:26px;margin:-13px 0 0 -13px;border-radius:50%;border:1.5px solid rgba(255,255,255,.45);box-shadow:0 0 0 1px rgba(0,0,0,.35);pointer-events:none;z-index:3;opacity:.75;transition:transform .16s,border-color .16s}
.preticle::after{content:'';position:absolute;left:50%;top:50%;width:4px;height:4px;margin:-2px 0 0 -2px;border-radius:50%;background:#fff}
.preticle.pulse{transform:scale(1.35);border-color:#30D158}
.phint{position:absolute;left:50%;bottom:12px;transform:translateX(-50%);z-index:4;pointer-events:none;padding:5px 12px;border-radius:999px;background:rgba(16,18,24,.66);-webkit-backdrop-filter:blur(12px);backdrop-filter:blur(12px);border:1px solid rgba(255,255,255,.12);color:rgba(245,245,247,.88);font-size:12px;white-space:nowrap;max-width:calc(100% - 24px);overflow:hidden;text-overflow:ellipsis}
.pempty{position:absolute;inset:0;z-index:5;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:12px;padding:24px;text-align:center;color:#F5F5F7;background:radial-gradient(ellipse at 50% 42%,rgba(10,132,255,.16),rgba(11,13,19,.92) 70%)}
.pempty[hidden]{display:none}
.pempty .pico{width:54px;height:54px;border-radius:16px;background:linear-gradient(135deg,#00C7BE,#0A84FF);display:grid;place-items:center;color:#fff;box-shadow:0 8px 24px rgba(0,199,190,.28)}
.pempty h3{margin:0;font-size:18px;font-weight:700;letter-spacing:-.015em}
.pempty p{margin:0;max-width:420px;font-size:13.5px;line-height:1.45;color:rgba(245,245,247,.76)}
.pprog{position:absolute;left:14px;right:14px;bottom:14px;z-index:6;padding:12px 14px;border-radius:14px;background:rgba(16,18,24,.84);-webkit-backdrop-filter:saturate(180%) blur(16px);backdrop-filter:saturate(180%) blur(16px);border:1px solid rgba(255,255,255,.16);color:#F5F5F7;display:flex;flex-direction:column;gap:8px}
.pprog[hidden]{display:none}
.pbar-track{height:6px;border-radius:999px;background:rgba(255,255,255,.18);overflow:hidden}
.pbar-fill{height:100%;width:0%;border-radius:999px;background:linear-gradient(90deg,#00C7BE,#0A84FF);transition:width .22s ease}
.pstrip{display:flex;gap:8px;overflow-x:auto;padding:10px 14px;border-top:1px solid var(--sep);-webkit-overflow-scrolling:touch}
.pstrip[hidden]{display:none}
.pthumb{flex:0 0 auto;width:96px;border-radius:9px;overflow:hidden;border:1.5px solid var(--sep);background:var(--bg);cursor:pointer;padding:0;text-align:left;color:var(--text);transition:border-color .15s,transform .12s}
.pthumb:hover{border-color:var(--accent)}
.pthumb:active{transform:scale(.97)}
.pthumb img{width:100%;height:54px;object-fit:cover;display:block;background:#0b0d13}
.pthumb span{display:block;padding:3px 5px;font-size:10.5px;font-variant-numeric:tabular-nums;color:var(--sub);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.pill.warn{background:var(--warntint);color:var(--warn)}
.pill.err{background:var(--redtint);color:var(--red)}
@media (max-width:600px){
  .pstage{aspect-ratio:4/3;min-height:280px}
  .phint{display:none}
  .pradar{width:64px;height:64px}
  #v_pano .cell{flex-wrap:wrap;row-gap:6px}
  #v_pano select.field{max-width:100%;width:100%;text-align-last:left;margin-left:40px}
}
"""

PANO_SVG_SYMBOLS = (
    '  <symbol id="i-pano" viewBox="0 0 24 24">'
    '<path d="M2.5 7.5C6 9 18 9 21.5 7.5v9C18 15 6 15 2.5 16.5z"/>'
    '<path d="M12 8.7v6.6M7.2 8.4v7.2M16.8 8.4v7.2"/>'
    '</symbol>\n'
    '  <symbol id="i-aim" viewBox="0 0 24 24">'
    '<circle cx="12" cy="12" r="7"/>'
    '<path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3"/>'
    '<circle cx="12" cy="12" r="1.5" fill="currentColor" stroke="none"/>'
    '</symbol>\n'
)

PANO_VIEW_HTML = r"""
    <!-- ======================================================== 360 ROOM VIEW -->
    <section class="view" id="v_pano" aria-label="360° Room View" hidden>
      <header style="display:flex;flex-direction:column;gap:5px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
          <span class="pill" id="pano_badge" role="status"><span class="dot"></span><span id="pano_badge_t">Ready to scan</span></span>
          <a class="btn sm sec" id="pano_back_live" href="#live" style="text-decoration:none">Back to Live</a>
        </div>
        <p style="font-size:13px;font-weight:600;letter-spacing:.04em;color:var(--sub);margin-top:4px;text-transform:uppercase">Room Panorama · OpenCV WASM 360° Street View</p>
        <h1 class="large" style="padding-top:0">360° Room View</h1>
        <p class="subt" style="font-size:14.5px">Sweeps the calibrated 330° × 86° PTZ gimbal and stitches a distortion-corrected, anti-ghosted 360° room panorama in your browser with OpenCV WASM (AKAZE/ORB + RANSAC + DP Seam Cut + 5-Level Laplacian Pyramid).</p>
      </header>

      <!-- INTERACTIVE 360 STREET VIEW STAGE -->
      <section class="player" aria-label="Interactive 360 degree panorama stage">
        <div class="pstage" id="pano_stage" tabindex="0" aria-label="Interactive 360 degree room view — drag to look around, scroll to zoom, double-click to aim camera">
          <canvas class="pmain" id="pano_gl" width="1280" height="800"></canvas>
          <canvas class="pmain" id="pano_2d" width="1280" height="800" hidden></canvas>

          <div class="phud-tl">
            <span class="phud-pill" id="pano_compass">N 0° · Tilt 0° · FOV 76°</span>
            <span class="phud-pill eng" id="pano_engine">360° Sphere</span>
            <span class="phud-pill eng" id="pano_cv_pill">OpenCV WASM</span>
          </div>
          <div class="phud-tr">
            <canvas class="pradar" id="pano_radar" width="80" height="80" aria-label="360 degree heading radar"></canvas>
          </div>
          <div class="preticle" id="pano_reticle" hidden></div>
          <div class="phint" id="pano_hint" hidden>Drag to look around · Scroll or pinch to zoom · Double-click to aim camera</div>

          <div class="pempty" id="pano_empty">
            <div class="pico"><svg class="ic" aria-hidden="true" style="width:28px;height:28px;stroke-width:1.9"><use href="#i-pano"/></svg></div>
            <h3>Capture a 360° Room Panorama</h3>
            <p>Undistorts wide-angle lens curvature, aligns features with OpenCV WASM, cuts anti-ghost seams, and blends lighting seamlessly into an interactive 360° Street View.</p>
            <button class="btn" id="pano_start_hero" type="button">Start 360° Room Scan</button>
          </div>

          <div class="pprog" id="pano_prog_ov" hidden>
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
              <div style="min-width:0">
                <p id="pano_prog_t" style="margin:0;font-size:13.5px;font-weight:600">Preparing scan…</p>
                <p id="pano_prog_sub" style="margin:2px 0 0;font-size:12px;color:rgba(245,245,247,.72);font-variant-numeric:tabular-nums"></p>
              </div>
              <button class="btn sm danger" id="pano_cancel_ov" type="button">Stop</button>
            </div>
            <div class="pbar-track"><div class="pbar-fill" id="pano_bar_fill"></div></div>
          </div>
        </div>

        <div class="pbar">
          <div class="seg" style="width:auto;min-width:220px" role="group" aria-label="Panorama view mode">
            <button id="pano_m_sphere" type="button" aria-pressed="true">360° Street View</button>
            <button id="pano_m_flat" type="button" aria-pressed="false">Flat Panorama</button>
          </div>
          <div class="ag">
            <button class="btn sm" id="pano_aim" type="button" disabled><svg class="ic" aria-hidden="true" style="width:15px;height:15px"><use href="#i-aim"/></svg>Aim Camera Here</button>
            <button class="btn sm sec" id="pano_spin" type="button" aria-pressed="false" disabled>Auto-Rotate</button>
            <button class="btn sm sec" id="pano_reset" type="button" disabled>Reset View</button>
            <button class="btn sm sec" id="pano_full" type="button">Fullscreen</button>
          </div>
        </div>
      </section>

      <!-- ROOM SCAN CONTROLS -->
      <section>
        <h2 class="hdr">Room Scan &amp; Capture</h2>
        <div class="group icons">
          <div class="cell">
            <span class="tile" style="background:#00C7BE"><svg class="ic" aria-hidden="true"><use href="#i-pano"/></svg></span>
            <div class="grow"><p class="title">Scan Pattern</p><p class="subt">Horizon-anchored snake sweep across full 330° + lens FOV (360° seamless closure)</p></div>
            <select id="pano_preset" class="field" aria-label="Scan pattern">
              <option value="slit">Slit-Scan Strip (Continuous 330° Horizon Pan · ~24 s)</option>
              <option value="quick">Quick 360° Horizon (1 row · 9 shots · ~18 s)</option>
              <option value="room" selected>Full Room Sphere (2 rows · 18 shots · ~38 s)</option>
              <option value="hemi">Ultra Hemisphere (3 rows · 25 shots · ~54 s)</option>
            </select>
          </div>
          <div class="cell" id="pano_slit_row" hidden>
            <span class="tile" style="background:#FF2D55"><svg class="ic" aria-hidden="true"><use href="#i-sliders"/></svg></span>
            <div class="grow"><p class="title">Slit Strip Width</p><p class="subt">Thin undistorted center vertical slice kept per frame during continuous pan</p></div>
            <select id="pano_slit_w" class="field" aria-label="Slit strip width">
              <option value="auto" selected>Auto (Motion-Matched · True Aspect)</option>
              <option value="4">Ultra-Thin Fixed (4 px / frame)</option>
              <option value="8">Thin Fixed (8 px / frame)</option>
              <option value="16">Medium Fixed (16 px / frame)</option>
            </select>
          </div>
          <div class="cell">
            <span class="tile" style="background:#007AFF"><svg class="ic" aria-hidden="true"><use href="#i-video"/></svg></span>
            <div class="grow"><p class="title">Capture Source</p><p class="subt">1280×720 HD stream automatically falls back to 640×368 Snapshot JPEG (auto-selects PTZ Lens 0)</p></div>
            <select id="pano_src" class="field" aria-label="Capture source">
              <option value="auto" selected>Auto 1280×720 HD (Snapshot fallback)</option>
              <option value="snap">Snapshot JPEG (640×360, universal)</option>
            </select>
          </div>
          <div class="cell">
            <span class="tile" style="background:#5856D6"><svg class="ic" aria-hidden="true"><use href="#i-swapv"/></svg></span>
            <div class="grow"><p class="title">Mount Orientation</p><p class="subt">Match desk/upright or inverted ceiling mount</p></div>
            <select id="pano_mount" class="field" aria-label="Mount orientation">
              <option value="normal" selected>Standard / Upright</option>
              <option value="ceiling">Ceiling / Inverted Mount</option>
            </select>
          </div>
          <div class="cell" style="flex-wrap:wrap;gap:8px">
            <button class="btn sm" id="pano_start" type="button">Scan Room Now</button>
            <button class="btn sm danger" id="pano_cancel" type="button" hidden>Cancel Scan</button>
            <button class="btn sm sec" id="pano_cal_btn" type="button" hidden>Calibrate PTZ First</button>
          </div>
          <div class="pstrip" id="pano_strip" hidden aria-label="Captured scan shots"></div>
        </div>
        <p class="msg" id="msg_pano" role="status"></p>
      </section>

      <!-- STITCH REFINEMENT & 360 EXPORT -->
      <section>
        <h2 class="hdr">Stitch Refinement &amp; 360° Export</h2>
        <div class="group icons">
          <div class="cell">
            <span class="tile" style="background:#30D158"><svg class="ic" aria-hidden="true"><use href="#i-chip"/></svg></span>
            <div class="grow"><p class="title">Stitching Engine</p><p class="subt">OpenCV WASM 4.3 (AKAZE/ORB + RANSAC + Laplacian Pyramid) with automatic offline fallback</p></div>
            <select id="pano_cv_engine" class="field" aria-label="Stitching engine">
              <option value="auto" selected>OpenCV WASM 4.3 (Auto)</option>
              <option value="js">Built-In JS (Offline)</option>
            </select>
          </div>
          <div class="cell" style="flex-wrap:wrap;gap:10px">
            <span class="tile" style="background:#AF52DE"><svg class="ic" aria-hidden="true"><use href="#i-sliders"/></svg></span>
            <div class="grow"><p class="title">Lens Horizontal FOV</p><p class="subt">Calibrated 64° SC2336P rectilinear FOV; auto-refined by OpenCV 360° closure</p></div>
            <div style="display:flex;align-items:center;gap:8px;min-width:170px">
              <input type="range" id="pano_hfov" min="50" max="110" step="1" value="66" aria-label="Lens horizontal FOV" style="flex:1;accent-color:var(--accent)">
              <span class="subt" id="pano_hfov_v" style="min-width:56px;text-align:right;font-variant-numeric:tabular-nums">66°</span>
            </div>
          </div>
          <div class="cell" style="flex-wrap:wrap;gap:10px">
            <span class="tile" style="background:#FF2D55"><svg class="ic" aria-hidden="true"><use href="#i-eye"/></svg></span>
            <div class="grow"><p class="title">Lens Barrel Undistortion (k1)</p><p class="subt">Straightens curved edges on GC1084 lens (-0.08 calibrated default)</p></div>
            <div style="display:flex;align-items:center;gap:8px;min-width:170px">
              <input type="range" id="pano_k1" min="-0.40" max="0.00" step="0.02" value="-0.08" aria-label="Lens barrel distortion k1" style="flex:1;accent-color:var(--accent)">
              <span class="subt" id="pano_k1_v" style="min-width:56px;text-align:right;font-variant-numeric:tabular-nums">-0.08</span>
            </div>
          </div>
          <div class="cell">
            <span class="tile" style="background:#34C759"><svg class="ic" aria-hidden="true"><use href="#i-spark"/></svg></span>
            <div class="grow"><p class="title">Feature Auto-Align &amp; Horizon Level</p><p class="subt">OpenCV AKAZE+ORB RANSAC + 3D SO(3) bundle adjustment &amp; pitch/roll straightening</p></div>
            <button type="button" class="sw on" id="pano_align" role="switch" aria-checked="true" aria-label="Visual overlap auto-align"></button>
          </div>
          <div class="cell">
            <span class="tile" style="background:#FF9500"><svg class="ic" aria-hidden="true"><use href="#i-eye"/></svg></span>
            <div class="grow"><p class="title">Exposure &amp; White-Balance Match</p><p class="subt">Median-ratio per-channel equalization removes bright-screen &amp; window color shifts</p></div>
            <button type="button" class="sw on" id="pano_expo" role="switch" aria-checked="true" aria-label="Exposure and white-balance match"></button>
          </div>
          <div class="cell">
            <span class="tile" style="background:#5E5CE6"><svg class="ic" aria-hidden="true"><use href="#i-globe"/></svg></span>
            <div class="grow"><p class="title">Anti-Ghost Seam + Multi-Band Blend</p><p class="subt">DP minimum-error seam cuts + 5-level Laplacian pyramid blending (zero double vision)</p></div>
            <button type="button" class="sw on" id="pano_multiband" role="switch" aria-checked="true" aria-label="Anti-ghost seam and multi-band blending"></button>
          </div>
          <div class="cell">
            <span class="tile" style="background:#00C7BE"><svg class="ic" aria-hidden="true"><use href="#i-pano"/></svg></span>
            <div class="grow"><p class="title">Auto-Crop Flat Borders</p><p class="subt">Crops flat panorama &amp; PNG download to a clean borderless rectangle</p></div>
            <button type="button" class="sw on" id="pano_crop" role="switch" aria-checked="true" aria-label="Auto-crop flat panorama borders"></button>
          </div>
          <div class="cell" style="flex-wrap:wrap;gap:8px">
            <button class="btn sm sec" id="pano_restitch" type="button" disabled>Re-Stitch Shots</button>
            <button class="btn sm" id="pano_dl_jpg" type="button" disabled><svg class="ic" aria-hidden="true" style="width:15px;height:15px"><use href="#i-download"/></svg>Download 360° JPEG</button>
            <button class="btn sm sec" id="pano_dl_png" type="button" disabled>Download Flat PNG</button>
            <button class="btn sm sec" id="pano_clear" type="button" disabled>Clear Saved</button>
          </div>
        </div>
        <p class="foot" id="pano_meta">No room panorama saved yet. Downloads include standard <code>GPano</code> XMP metadata so Google Photos and Street View apps open them natively as interactive 360° photos. Latest scan auto-saves in browser IndexedDB (0 bytes on camera flash).</p>
      </section>
    </section>
"""

PANO_JS = r"""
// ======================================================== 360° ROOM PANORAMA & OPENCV WASM STREET VIEW ENGINE
const PANO = (() => {
  const DEG = Math.PI / 180;
  const RAD = 180 / Math.PI;
  const IDB_NAME = 'open_t23_dual_pano_v1';
  const IDB_STORE = 'scans';
  const IDB_KEY = 'latest';
  const OPENCV_CDN = 'https://cdn.jsdelivr.net/npm/opencv-wasm@4.3.0-10/';
  const OPENCV_JS_SHA256 = 'd2a1c8bf0561aaba84e0e0d40793ef556fbe952a0c1faa7f59bf7c4d21ede3ed';
  const OPENCV_WASM_SHA256 = '55449c77cd0e1dba540697c3b3be11a8320370721f525f6295e12e99428a553f';

  const st = {
    scanning: false,
    stitching: false,
    abort: false,
    scanGen: 0,
    abortCtrl: null,
    lastSnapMs: 0,
    pollBusy: false,
    glLost: false,
    useHd: false,
    mode: 'sphere',          // 'sphere' | 'flat'
    spin: false,
    panSpanDeg: 355,         // calibrated physical O-KAM QC6 pan sweep (-1..+1 = 0..6300 steps)
    tiltSpanDeg: 90,         // calibrated physical O-KAM QC6 tilt sweep (-1..+1 = 1800..0 steps)
    tiltZeroPitchDeg: 10,    // mechanical QC6 gimbal pitch at tilt=0 (y=900 -> +10 deg; y=1100 horizon)
    hfovDeg: 66,             // calibrated GC1084 Lens 0 rectilinear HFOV
    k1: -0.08,               // calibrated GC1084 radial distortion
    mount: 'normal',
    shots: [],               // [{canvas, w, h, pan, tilt, yawDeg, pitchDeg, row, col, thumbUrl}]
    slitFrames: [],          // [{canvas, rw, h, fullW, dxAuto, meanRgb, pan}]
    slitFlowSign: 1,
    isSlit: false,
    stripCanvas: null,
    flatCropCanvas: null,    // clean auto-cropped rectangular flat canvas for grid scans
    cropLatTop: 90,
    cropLatBot: -90,
    flatZoom: 1,
    flatPanX: 0.5,
    equiCanvas: null,
    hasPano: false,
    meta: null,
    // OpenCV WASM background worker state
    cvWorker: null,
    cvState: 'idle',         // 'idle' | 'loading' | 'ready' | 'offline'
    cvPromise: null,
    cvReqId: 0,
    cvPending: new Map(),
    // Interactive Street View camera
    yaw: 0,
    pitch: 12,
    fov: 76,
    velYaw: 0,
    velPitch: 0,
    dragging: false,
    dragMoved: false,
    pointers: new Map(),
    pinchDist: 0,
    lastX: 0,
    lastY: 0,
    // Live physical PTZ position indicator
    camPan: 0,
    camTilt: 0,
    camCalibrated: true,
    camKnown: false,
    // Renderer
    gl: null,
    glProg: null,
    glTex: null,
    glUni: null,
    texDirty: false,
    dirty: true,
    rafId: 0,
    pollTimer: 0,
    inited: false,
  };

  function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : (v === v ? v : lo); }
  function wrapDeg(a) { return ((a + 180) % 360 + 360) % 360 - 180; }
  function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

  function setBadge(txt, state) {
    $('pano_badge_t').textContent = txt;
    $('pano_badge').className = 'pill' + (state === 'ok' ? ' ok' : state === 'warn' ? ' warn' : state === 'err' ? ' err' : '');
  }

  // Pure-JS FIPS 180-4 SHA-256 fallback (for non-secure HTTP LAN contexts where crypto.subtle is absent)
  const SHA256_K = new Uint32Array([
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,
    0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,
    0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,
    0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,
    0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,
    0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,
    0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2
  ]);
  async function sha256Hex(buf) {
    if (typeof crypto !== 'undefined' && crypto.subtle && typeof crypto.subtle.digest === 'function') {
      const h = new Uint8Array(await crypto.subtle.digest('SHA-256', buf));
      let s = ''; for (let i = 0; i < h.length; i++) s += h[i].toString(16).padStart(2, '0');
      return s;
    }
    const msg = new Uint8Array(buf), len = msg.length;
    const tot = ((len + 9 + 63) >> 6) << 6;
    const pad = new Uint8Array(tot);
    pad.set(msg); pad[len] = 0x80;
    const dv = new DataView(pad.buffer);
    dv.setUint32(tot - 8, Math.floor(len / 0x20000000), false);
    dv.setUint32(tot - 4, (len << 3) >>> 0, false);
    let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
    let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
    const w = new Uint32Array(64);
    for (let off = 0; off < tot; off += 64) {
      for (let i = 0; i < 16; i++) w[i] = dv.getUint32(off + i * 4, false);
      for (let i = 16; i < 64; i++) {
        const s0 = ((w[i - 15] >>> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >>> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >>> 3);
        const s1 = ((w[i - 2] >>> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >>> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >>> 10);
        w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
      }
      let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
      for (let i = 0; i < 64; i++) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const ch = (e & f) ^ ((~e) & g);
        const t1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const maj = (a & b) ^ (a & c) ^ (b & c);
        const t2 = (S0 + maj) >>> 0;
        h = g; g = f; f = e; e = (d + t1) >>> 0; d = c; c = b; b = a; a = (t1 + t2) >>> 0;
      }
      h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
      h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
    }
    return [h0, h1, h2, h3, h4, h5, h6, h7].map(x => x.toString(16).padStart(8, '0')).join('');
  }

  function updateCvPill() {
    const el = $('pano_cv_pill');
    if (!el) return;
    const pref = $('pano_cv_engine') ? $('pano_cv_engine').value : 'auto';
    if (pref === 'js') {
      el.textContent = 'Built-In JS';
      el.className = 'phud-pill eng';
    } else if (st.cvState === 'ready') {
      el.textContent = 'OpenCV WASM 4.3';
      el.className = 'phud-pill cv';
    } else if (st.cvState === 'loading') {
      el.textContent = 'Loading OpenCV…';
      el.className = 'phud-pill eng';
    } else if (st.cvState === 'offline') {
      el.textContent = 'Offline JS';
      el.className = 'phud-pill eng';
    } else {
      el.textContent = 'OpenCV WASM';
      el.className = 'phud-pill eng';
    }
  }

  function sayPano(txt, err) {
    const el = $('msg_pano');
    if (!el) return;
    el.textContent = txt || '';
    el.className = 'msg' + (err ? ' err' : txt ? ' ok' : '');
  }

  function swOn(id) { return $(id).getAttribute('aria-checked') === 'true'; }
  function toggleSw(id) {
    const el = $(id);
    const on = !swOn(id);
    el.setAttribute('aria-checked', on ? 'true' : 'false');
    el.classList.toggle('on', on);
    return on;
  }

  // ---- Strict-CSP Zero-Eval Patcher for echamudi/opencv-wasm@4.3.0-10
  function patchOpenCvCspSafe(src) {
    let s = src;
    const p1 = /function createNamedFunction\(name,\s*body\)\s*\{[\s\S]*?return new Function\([\s\S]*?\)\(body\)\s*\}/;
    const p2 = /function makeDynCaller\(dynCall\)\s*\{[\s\S]*?return new Function\("dynCall",\s*"rawFunction",\s*body\)\(dynCall,\s*rawFunction\)\s*\}/;
    const p3 = /function craftInvokerFunction\(humanName,\s*argTypes,\s*classType,\s*cppInvokerFunc,\s*cppTargetFunc\)\s*\{[\s\S]*?var invokerFunction = new_\(Function,\s*args1\)\.apply\(null,\s*args2\);\s*return invokerFunction\s*\}/;
    if (!p1.test(s) || !p2.test(s) || !p3.test(s)) throw new Error('OpenCV JS signature mismatch');
    s = s.replace(p1, 'function createNamedFunction(name, body) { return function() { "use strict"; return body.apply(this, arguments); }; }');
    s = s.replace(p2, 'function makeDynCaller(dynCall) { return function() { var a = [rawFunction]; for (var i = 0; i < arguments.length; i++) a.push(arguments[i]); return dynCall.apply(null, a); }; }');
    s = s.replace(p3,
      'function craftInvokerFunction(humanName, argTypes, classType, cppInvokerFunc, cppTargetFunc) {' +
      '  var argCount = argTypes.length;' +
      '  if (argCount < 2) throwBindingError("argTypes array size mismatch!");' +
      '  var isClass = argTypes[1] !== null && classType !== null;' +
      '  var returns = argTypes[0].name !== "void";' +
      '  var expected = argCount - 2;' +
      '  return function() {' +
      '    if (arguments.length !== expected) throwBindingError("function " + humanName + " called with " + arguments.length + " arguments, expected " + expected + " args!");' +
      '    var destructors = [];' +
      '    var wired = [cppTargetFunc];' +
      '    if (isClass) wired.push(argTypes[1].toWireType(destructors, this));' +
      '    for (var i = 0; i < expected; ++i) wired.push(argTypes[i + 2].toWireType(destructors, arguments[i]));' +
      '    var rv = cppInvokerFunc.apply(null, wired);' +
      '    var ret = returns ? argTypes[0].fromWireType(rv) : undefined;' +
      '    runDestructors(destructors);' +
      '    return ret;' +
      '  };' +
      '}'
    );
    return s;
  }

  // ---- Self-Contained OpenCV WASM Web Worker Body (Syntax-Checked at Build Time!)
  function __panoCvWorkerMain() {
    const DEG = Math.PI / 180;
    const RAD = 180 / Math.PI;
    let cvInst = null;

    function clamp(v, lo, hi) { return v < lo ? lo : v > hi ? hi : (v === v ? v : lo); }
    function wrapDeg(a) { return ((a + 180) % 360 + 360) % 360 - 180; }
    function matMul3(A, B) {
      const C = new Float64Array(9);
      for (let r = 0; r < 3; r++) {
        for (let c = 0; c < 3; c++) {
          C[r * 3 + c] = A[r * 3] * B[c] + A[r * 3 + 1] * B[3 + c] + A[r * 3 + 2] * B[6 + c];
        }
      }
      return C;
    }
    function matT3(A) {
      return new Float64Array([A[0], A[3], A[6], A[1], A[4], A[7], A[2], A[5], A[8]]);
    }
    function det3(A) {
      return A[0] * (A[4] * A[8] - A[5] * A[7])
           - A[1] * (A[3] * A[8] - A[5] * A[6])
           + A[2] * (A[3] * A[7] - A[4] * A[6]);
    }
    // Exact 3x3 Jacobi eigendecomposition of symmetric 3x3 matrix S -> { vals, vecs (columns) }
    function symEig3(S) {
      const A = new Float64Array(S);
      const V = new Float64Array([1, 0, 0, 0, 1, 0, 0, 0, 1]);
      for (let it = 0; it < 24; it++) {
        let p = 0, q = 1, maxV = Math.abs(A[1]);
        if (Math.abs(A[2]) > maxV) { p = 0; q = 2; maxV = Math.abs(A[2]); }
        if (Math.abs(A[5]) > maxV) { p = 1; q = 2; maxV = Math.abs(A[5]); }
        if (maxV < 1e-12) break;
        const app = A[p * 3 + p], aqq = A[q * 3 + q], apq = A[p * 3 + q];
        const phi = 0.5 * Math.atan2(2 * apq, aqq - app);
        const c = Math.cos(phi), s = Math.sin(phi);
        for (let i = 0; i < 3; i++) {
          const aip = A[i * 3 + p], aiq = A[i * 3 + q];
          A[i * 3 + p] = c * aip - s * aiq;
          A[i * 3 + q] = s * aip + c * aiq;
        }
        for (let i = 0; i < 3; i++) {
          const api = A[p * 3 + i], aqi = A[q * 3 + i];
          A[p * 3 + i] = c * api - s * aqi;
          A[q * 3 + i] = s * api + c * aqi;
        }
        A[p * 3 + q] = 0; A[q * 3 + p] = 0;
        for (let i = 0; i < 3; i++) {
          const vip = V[i * 3 + p], viq = V[i * 3 + q];
          V[i * 3 + p] = c * vip - s * viq;
          V[i * 3 + q] = s * vip + c * viq;
        }
      }
      return { vals: [A[0], A[4], A[8]], V };
    }
    // Kabsch optimal 3D rotation R minimizing ||uA - R uB|| (uA, uB are Nx3 Float64Arrays)
    function kabschRot(uA, uB, n) {
      const M = new Float64Array(9);
      for (let k = 0; k < n; k++) {
        const ax = uA[k * 3], ay = uA[k * 3 + 1], az = uA[k * 3 + 2];
        const bx = uB[k * 3], by = uB[k * 3 + 1], bz = uB[k * 3 + 2];
        M[0] += ax * bx; M[1] += ax * by; M[2] += ax * bz;
        M[3] += ay * bx; M[4] += ay * by; M[5] += ay * bz;
        M[6] += az * bx; M[7] += az * by; M[8] += az * bz;
      }
      // Polar decomposition via SVD of M = U Sigma V^T: compute V from eig(M^T M)
      const Mt = matT3(M);
      const MtM = matMul3(Mt, M);
      const eig = symEig3(MtM);
      // Sort eigenpairs descending
      const ord = [0, 1, 2].sort((a, b) => eig.vals[b] - eig.vals[a]);
      const V = new Float64Array(9);
      const sig = new Float64Array(3);
      for (let c = 0; c < 3; c++) {
        const oc = ord[c];
        sig[c] = Math.sqrt(Math.max(0, eig.vals[oc]));
        for (let r = 0; r < 3; r++) V[r * 3 + c] = eig.V[r * 3 + oc];
      }
      const MV = matMul3(M, V);
      const U = new Float64Array(9);
      for (let c = 0; c < 3; c++) {
        const invS = sig[c] > 1e-9 ? 1 / sig[c] : 0;
        if (invS > 0) {
          for (let r = 0; r < 3; r++) U[r * 3 + c] = MV[r * 3 + c] * invS;
        } else if (c === 2) {
          // Cross product of col 0 and col 1
          U[2] = U[3] * U[7] - U[6] * U[4];
          U[5] = U[6] * U[1] - U[0] * U[7];
          U[8] = U[0] * U[4] - U[3] * U[1];
        }
      }
      let R = matMul3(U, matT3(V));
      if (det3(R) < 0) {
        U[2] = -U[2]; U[5] = -U[5]; U[8] = -U[8];
        R = matMul3(U, matT3(V));
      }
      return R;
    }
    function rotToAxisAngle(R) {
      const tr = clamp((R[0] + R[4] + R[8] - 1) * 0.5, -1, 1);
      const ang = Math.acos(tr);
      if (ang < 1e-6) return { ang: 0, ax: [0, 1, 0], rv: [0, 0, 0] };
      const s = 2 * Math.sin(ang);
      let x, y, z;
      if (Math.abs(s) > 1e-5) {
        x = (R[7] - R[5]) / s;
        y = (R[2] - R[6]) / s;
        z = (R[3] - R[1]) / s;
      } else {
        x = Math.sqrt(Math.max(0, (R[0] + 1) * 0.5));
        y = Math.sqrt(Math.max(0, (R[4] + 1) * 0.5));
        z = Math.sqrt(Math.max(0, (R[8] + 1) * 0.5));
      }
      const ln = Math.hypot(x, y, z) || 1;
      x /= ln; y /= ln; z /= ln;
      return { ang, ax: [x, y, z], rv: [x * ang, y * ang, z * ang] };
    }
    function axisAngleToRot(rv) {
      const th = Math.hypot(rv[0], rv[1], rv[2]);
      if (th < 1e-8) return new Float64Array([1, 0, 0, 0, 1, 0, 0, 0, 1]);
      const x = rv[0] / th, y = rv[1] / th, z = rv[2] / th;
      const c = Math.cos(th), s = Math.sin(th), omc = 1 - c;
      return new Float64Array([
        c + x * x * omc,     x * y * omc - z * s, x * z * omc + y * s,
        y * x * omc + z * s, c + y * y * omc,     y * z * omc - x * s,
        z * x * omc - y * s, z * y * omc + x * s, c + z * z * omc,
      ]);
    }
    function eulerW2C(yawDeg, pitchDeg, rollDeg) {
      const y = yawDeg * DEG, p = pitchDeg * DEG, r = rollDeg * DEG;
      const cy = Math.cos(y), sy = Math.sin(y);
      const cp = Math.cos(p), sp = Math.sin(p);
      const cr = Math.cos(r), sr = Math.sin(r);
      const fx = cp * sy, fy = sp, fz = cp * cy;
      const rx0 = cy, ry0 = 0, rz0 = -sy;
      const ux0 = -sp * sy, uy0 = cp, uz0 = -sp * cy;
      const rx = cr * rx0 + sr * ux0, ry = cr * ry0 + sr * uy0, rz = cr * rz0 + sr * uz0;
      const ux = -sr * rx0 + cr * ux0, uy = -sr * ry0 + cr * uy0, uz = -sr * rz0 + cr * uz0;
      return new Float64Array([rx, ry, rz, -ux, -uy, -uz, fx, fy, fz]);
    }
    function undistortPts(pts, n, w, h, f, k1) {
      const out = new Float64Array(n * 3);
      const cx = w * 0.5, cy = h * 0.5;
      for (let i = 0; i < n; i++) {
        const x = (pts[i * 2] - cx) / f;
        const y = (pts[i * 2 + 1] - cy) / f;
        let xu = x, yu = y;
        for (let it = 0; it < 5; it++) {
          const s = 1 + k1 * (xu * xu + yu * yu);
          if (Math.abs(s) < 0.2) break;
          xu = x / s; yu = y / s;
        }
        const inv = 1 / Math.hypot(xu, yu, 1);
        out[i * 3] = xu * inv; out[i * 3 + 1] = yu * inv; out[i * 3 + 2] = inv;
      }
      return out;
    }
    function fitPairRot(ptsA, ptsB, n, w, h, f, k1) {
      const uA = undistortPts(ptsA, n, w, h, f, k1);
      const uB = undistortPts(ptsB, n, w, h, f, k1);
      const R = kabschRot(uA, uB, n);
      const errs = new Float32Array(n);
      for (let i = 0; i < n; i++) {
        const bx = uB[i * 3], by = uB[i * 3 + 1], bz = uB[i * 3 + 2];
        const px = R[0] * bx + R[1] * by + R[2] * bz;
        const py = R[3] * bx + R[4] * by + R[5] * bz;
        const pz = R[6] * bx + R[7] * by + R[8] * bz;
        const dot = clamp(uA[i * 3] * px + uA[i * 3 + 1] * py + uA[i * 3 + 2] * pz, -1, 1);
        errs[i] = Math.acos(dot) * RAD;
      }
      errs.sort();
      const aa = rotToAxisAngle(R);
      return { R, deg: aa.ang * RAD, ax: aa.ax, medErr: errs[n >> 1] };
    }
    function median(arr) {
      if (!arr.length) return 0;
      const s = arr.slice().sort((a, b) => a - b);
      return s[s.length >> 1];
    }

    function reportProg(reqId, title, sub, pct) {
      self.postMessage({ type: 'progress', reqId, title, sub, pct });
    }

    // OpenCV WASM Feature Matching (CLAHE + AKAZE + ORB + BFMatcher + RANSAC Homography)
    function extractAndMatchOpenCV(shots, opts, reqId) {
      const cv = cvInst;
      const N = shots.length;
      const feats = [];
      const clahe = new cv.CLAHE(2.5, new cv.Size(8, 8));
      const akaze = new cv.AKAZE();
      const orb = new cv.ORB(1400);
      try {
        for (let k = 0; k < N; k++) {
          const sh = shots[k];
          const rgba = cv.matFromArray(sh.h, sh.w, cv.CV_8UC4, new Uint8Array(sh.rgba));
          const gray = new cv.Mat();
          cv.cvtColor(rgba, gray, cv.COLOR_RGBA2GRAY);
          // Work at <= 640px wide for fast WASM feature detection
          const scale = sh.w > 640 ? (640 / sh.w) : 1;
          const dw = Math.round(sh.w * scale), dh = Math.round(sh.h * scale);
          const work = new cv.Mat();
          if (scale < 0.999) cv.resize(gray, work, new cv.Size(dw, dh), 0, 0, cv.INTER_AREA);
          else gray.copyTo(work);
          const enh = new cv.Mat();
          clahe.apply(work, enh);
          // Mask out bottom 8% OSD timestamp watermark bar!
          const osdCut = Math.max(16, Math.round(dh * 0.08));
          const mask = new cv.Mat(dh, dw, cv.CV_8UC1, new cv.Scalar(255));
          const roi = mask.roi(new cv.Rect(0, Math.max(0, dh - osdCut), dw, osdCut));
          roi.setTo(new cv.Scalar(0));
          roi.delete();

          const kpA = new cv.KeyPointVector(), desA = new cv.Mat();
          const kpO = new cv.KeyPointVector(), desO = new cv.Mat();
          akaze.detectAndCompute(enh, mask, kpA, desA);
          orb.detectAndCompute(enh, mask, kpO, desO);

          // Store scaled-back (full-res) Float32 keypoint coords & keep compact descriptors
          const invS = 1 / scale;
          const ptA = new Float32Array(kpA.size() * 2);
          for (let i = 0; i < kpA.size(); i++) { const p = kpA.get(i).pt; ptA[i * 2] = p.x * invS; ptA[i * 2 + 1] = p.y * invS; }
          const ptO = new Float32Array(kpO.size() * 2);
          for (let i = 0; i < kpO.size(); i++) { const p = kpO.get(i).pt; ptO[i * 2] = p.x * invS; ptO[i * 2 + 1] = p.y * invS; }
          feats.push({ ptA, desA, ptO, desO });
          kpA.delete(); kpO.delete(); mask.delete(); enh.delete(); work.delete(); gray.delete(); rgba.delete();
        }
      } catch (e) {
        for (const f of feats) { f.desA.delete(); f.desO.delete(); }
        throw e;
      } finally {
        clahe.delete(); akaze.delete(); orb.delete();
      }

      reportProg(reqId, 'Matching room overlaps (RANSAC)…', N + ' shots analyzed via OpenCV AKAZE+ORB', 30);

      const edges = [];
      const bf = new cv.BFMatcher(cv.NORM_HAMMING, false);
      try {
        for (let i = 0; i < N; i++) {
          for (let j = i + 1; j < N; j++) {
            const dY = Math.abs(wrapDeg(shots[j].yawPrior - shots[i].yawPrior));
            const dP = Math.abs(shots[j].pitchPrior - shots[i].pitchPrior);
            if (dY > 82 || dP > 52) continue;
            if (dY < 5 && dP < 5) continue;

            const mA = [], mB = [];
            for (const pairSpec of [[feats[i].ptA, feats[i].desA, feats[j].ptA, feats[j].desA],
                                    [feats[i].ptO, feats[i].desO, feats[j].ptO, feats[j].desO]]) {
              const [p1, d1, p2, d2] = pairSpec;
              if (d1.rows < 4 || d2.rows < 4 || d1.cols !== d2.cols) continue;
              const knn = new cv.DMatchVectorVector();
              bf.knnMatch(d1, d2, knn, 2);
              for (let m = 0; m < knn.size(); m++) {
                const dm = knn.get(m);
                if (dm.size() >= 2) {
                  const a = dm.get(0), b = dm.get(1);
                  if (a.distance < 0.78 * b.distance) {
                    mA.push(p1[a.queryIdx * 2], p1[a.queryIdx * 2 + 1]);
                    mB.push(p2[a.trainIdx * 2], p2[a.trainIdx * 2 + 1]);
                  }
                }
                dm.delete();
              }
              knn.delete();
            }
            const nCand = mA.length >> 1;
            if (nCand < 8) continue;

            const srcM = cv.matFromArray(nCand, 1, cv.CV_32FC2, mB);
            const dstM = cv.matFromArray(nCand, 1, cv.CV_32FC2, mA);
            const inlMask = new cv.Mat();
            let H = null;
            try {
              H = cv.findHomography(srcM, dstM, cv.RANSAC, 4.0, inlMask);
              if (H && !H.empty() && inlMask.rows === nCand) {
                const inlA = [], inlB = [];
                for (let k = 0; k < nCand; k++) {
                  if (inlMask.ucharAt(k, 0)) {
                    inlA.push(mA[k * 2], mA[k * 2 + 1]);
                    inlB.push(mB[k * 2], mB[k * 2 + 1]);
                  }
                }
                const nInl = inlA.length >> 1;
                if (nInl >= 8) {
                  edges.push({ i, j, nInl, ptsA: new Float32Array(inlA), ptsB: new Float32Array(inlB), dP });
                }
              }
            } finally {
              if (H) H.delete();
              srcM.delete(); dstM.delete(); inlMask.delete();
            }
          }
        }
      } finally {
        bf.delete();
        for (const f of feats) { f.desA.delete(); f.desO.delete(); }
      }
      return edges;
    }

    // Dynamic programming optimal anti-ghosting seam cut on an overlap rectangle (vertical or horizontal)
    function refinePairSeam(owner, EW, EH, tileA, tileB, idxA, idxB, verticalCut) {
      // Collect intersection bounds (handling circular horizontal wrap for EW)
      // Check if both tiles share overlap in owner map
      const aBox = tileA.box, bBox = tileB.box;
      const y0 = Math.max(aBox.y0, bBox.y0), y1 = Math.min(aBox.y1, bBox.y1);
      if (y1 - y0 < 10) return;

      // Test shift=0 vs shift=EW/2 so wrap-around overlap becomes contiguous!
      let shift = 0;
      const xHit = [];
      for (let u = 0; u < EW; u++) {
        if (tileA.colHas[u] && tileB.colHas[u]) xHit.push(u);
      }
      if (xHit.length < 6) return;
      if (xHit[xHit.length - 1] - xHit[0] > (EW >> 1)) shift = EW >> 1;

      let x0 = EW, x1 = -1;
      for (let k = 0; k < xHit.length; k++) {
        const sx = (xHit[k] + shift) % EW;
        if (sx < x0) x0 = sx;
        if (sx > x1) x1 = sx;
      }
      const rw = x1 - x0 + 1, rh = y1 - y0 + 1;
      if (rw < 6 || rh < 10 || rw > (EW * 0.6)) return;

      const subOv = new Uint8Array(rw * rh);
      const cost = new Float32Array(rw * rh);
      let ovCnt = 0, sideScore = 0;

      for (let ry = 0; ry < rh; ry++) {
        const v = y0 + ry;
        const rowO = v * EW;
        for (let rx = 0; rx < rw; rx++) {
          let u = (x0 + rx - shift) % EW;
          if (u < 0) u += EW;
          const oi = rowO + u;
          const own = owner[oi];
          const si = ry * rw + rx;
          if (own !== idxA && own !== idxB) { cost[si] = 260; continue; }
          const ia = tileA.lookup(u, v);
          const ib = tileB.lookup(u, v);
          if (ia < 0 || ib < 0) { cost[si] = 260; continue; }
          subOv[si] = 1;
          ovCnt++;
          const dA = tileA.dist[ia], dB = tileB.dist[ib];
          const pA = ia << 2, pB = ib << 2;
          const dr = Math.abs(tileA.rgba[pA] - tileB.rgba[pB]);
          const dg = Math.abs(tileA.rgba[pA + 1] - tileB.rgba[pB + 1]);
          const db = Math.abs(tileA.rgba[pA + 2] - tileB.rgba[pB + 2]);
          cost[si] = (dr + dg + db) * 0.3333 + 18.0 * Math.abs(dA - dB);
          if (verticalCut) {
            sideScore += (rx < (rw >> 1)) ? (dA - dB) : (dB - dA);
          } else {
            sideScore += (ry < (rh >> 1)) ? (dA - dB) : (dB - dA);
          }
        }
      }
      if (ovCnt < 120) return;

      // Light 3-tap blur on cost to favor smooth seam paths
      const cSm = new Float32Array(cost.length);
      for (let ry = 0; ry < rh; ry++) {
        const rOff = ry * rw;
        for (let rx = 0; rx < rw; rx++) {
          const l = rx > 0 ? cost[rOff + rx - 1] : cost[rOff + rx];
          const r = rx + 1 < rw ? cost[rOff + rx + 1] : cost[rOff + rx];
          cSm[rOff + rx] = (l + cost[rOff + rx] * 2 + r) * 0.25;
        }
      }

      const aIsFirst = sideScore >= 0;
      if (verticalCut) {
        const dp = new Float32Array(rw * rh);
        const back = new Int8Array(rw * rh);
        for (let rx = 0; rx < rw; rx++) dp[rx] = cSm[rx];
        for (let ry = 1; ry < rh; ry++) {
          const prev = (ry - 1) * rw, cur = ry * rw;
          for (let rx = 0; rx < rw; rx++) {
            let bestV = dp[prev + rx], bestS = 0;
            if (rx > 0 && dp[prev + rx - 1] < bestV) { bestV = dp[prev + rx - 1]; bestS = -1; }
            if (rx + 1 < rw && dp[prev + rx + 1] < bestV) { bestV = dp[prev + rx + 1]; bestS = 1; }
            dp[cur + rx] = cSm[cur + rx] + bestV;
            back[cur + rx] = bestS;
          }
        }
        let bx = 0, bv = 1e18;
        const last = (rh - 1) * rw;
        for (let rx = 0; rx < rw; rx++) if (dp[last + rx] < bv) { bv = dp[last + rx]; bx = rx; }
        const seam = new Int32Array(rh);
        seam[rh - 1] = bx;
        for (let ry = rh - 2; ry >= 0; ry--) seam[ry] = clamp(seam[ry + 1] + back[(ry + 1) * rw + seam[ry + 1]], 0, rw - 1);
        for (let ry = 0; ry < rh; ry++) {
          const v = y0 + ry, rowO = v * EW, sx = seam[ry];
          for (let rx = 0; rx < rw; rx++) {
            if (!subOv[ry * rw + rx]) continue;
            let u = (x0 + rx - shift) % EW;
            if (u < 0) u += EW;
            owner[rowO + u] = (rx <= sx) ? (aIsFirst ? idxA : idxB) : (aIsFirst ? idxB : idxA);
          }
        }
      } else {
        // Horizontal DP cut separating top row vs bottom row
        const dp = new Float32Array(rw * rh);
        const back = new Int8Array(rw * rh);
        for (let ry = 0; ry < rh; ry++) dp[ry * rw] = cSm[ry * rw];
        for (let rx = 1; rx < rw; rx++) {
          for (let ry = 0; ry < rh; ry++) {
            let bestV = dp[ry * rw + rx - 1], bestS = 0;
            if (ry > 0 && dp[(ry - 1) * rw + rx - 1] < bestV) { bestV = dp[(ry - 1) * rw + rx - 1]; bestS = -1; }
            if (ry + 1 < rh && dp[(ry + 1) * rw + rx - 1] < bestV) { bestV = dp[(ry + 1) * rw + rx - 1]; bestS = 1; }
            dp[ry * rw + rx] = cSm[ry * rw + rx] + bestV;
            back[ry * rw + rx] = bestS;
          }
        }
        let by = 0, bv = 1e18;
        for (let ry = 0; ry < rh; ry++) if (dp[ry * rw + rw - 1] < bv) { bv = dp[ry * rw + rw - 1]; by = ry; }
        const seam = new Int32Array(rw);
        seam[rw - 1] = by;
        for (let rx = rw - 2; rx >= 0; rx--) seam[rx] = clamp(seam[rx + 1] + back[seam[rx + 1] * rw + rx + 1], 0, rh - 1);
        for (let rx = 0; rx < rw; rx++) {
          let u = (x0 + rx - shift) % EW;
          if (u < 0) u += EW;
          const sy = seam[rx];
          for (let ry = 0; ry < rh; ry++) {
            if (!subOv[ry * rw + rx]) continue;
            owner[(y0 + ry) * EW + u] = (ry <= sy) ? (aIsFirst ? idxA : idxB) : (aIsFirst ? idxB : idxA);
          }
        }
      }
    }

    function stitchOpenCV(shots, opts, reqId) {
      const cv = cvInst;
      const N = shots.length;
      const iw0 = shots[0].w, ih0 = shots[0].h;
      const sgn = opts.mount === 'ceiling' ? -1 : 1;
      let hfov = opts.hfovDeg;
      let k1 = opts.k1;
      let panSpan = opts.panSpanDeg;
      let tiltSpan = opts.tiltSpanDeg;
      let basePitch = sgn * opts.tiltZeroPitchDeg;
      let baseRoll = 0;

      // Compute initial motor poses
      for (let k = 0; k < N; k++) {
        shots[k].yawPrior = sgn * shots[k].pan * (panSpan * 0.5);
        shots[k].pitchPrior = sgn * (opts.tiltZeroPitchDeg + shots[k].tilt * (tiltSpan * 0.5));
      }

      let edges = [];
      let alignedPairs = 0;
      if (opts.align && N >= 2) {
        reportProg(reqId, 'Detecting AKAZE + ORB features…', 'Running OpenCV WASM 4.3 on ' + N + ' shots', 15);
        edges = extractAndMatchOpenCV(shots, opts, reqId);
        alignedPairs = edges.length;
      }

      // Stage 2: Joint Optical Self-Calibration + 3D SO(3) Bundle Adjustment!
      reportProg(reqId, 'Solving 3D camera rotations & horizon…', alignedPairs + ' RANSAC pairs matched', 44);
      if (opts.align && edges.length >= 2) {
        const strong = edges.filter(e => e.nInl >= 12);
        const hEdges = strong.filter(e => e.dP < 12);
        if (opts.autoOptics && hEdges.length >= 2) {
          let bestCost = 1e9, bestCfg = null;
          for (let candFov = 54; candFov <= 96; candFov += 2) {
            const fTest = (iw0 * 0.5) / Math.tan(candFov * 0.5 * DEG);
            for (let candK1 = -0.36; candK1 <= 0.01; candK1 += 0.04) {
              const errs = [], spans = [];
              let wrapDeg = null;
              for (const e of hEdges) {
                const res = fitPairRot(e.ptsA, e.ptsB, e.nInl, iw0, ih0, fTest, candK1);
                errs.push(res.medErr);
                const dp = Math.abs(shots[e.j].pan - shots[e.i].pan);
                if (dp > 1.4) wrapDeg = res.deg;
                else if (dp > 0.08) spans.push((res.deg / dp) * 2.0);
              }
              if (!spans.length) continue;
              const estSpan = median(spans);
              if (estSpan < 200 || estSpan > 365) continue;
              const meanErr = errs.reduce((a, b) => a + b, 0) / errs.length;
              const cErr = wrapDeg !== null ? Math.abs(estSpan + wrapDeg - 360) : 0;
              const cost = meanErr * 10 + cErr * 0.35 + Math.abs(candFov - opts.hfovDeg) * 0.04;
              if (cost < bestCost) {
                bestCost = cost;
                bestCfg = { fov: candFov, k1: Number(candK1.toFixed(2)), span: estSpan };
              }
            }
          }
          if (bestCfg) {
            hfov = bestCfg.fov;
            k1 = bestCfg.k1;
            if (Math.abs(bestCfg.span - panSpan) < 80) panSpan = bestCfg.span;
          }
        }
      }

      const fUse = (iw0 * 0.5) / Math.tan(hfov * 0.5 * DEG);
      const relRots = [];
      const pitchEstimates = [], rollEstimates = [];
      for (const e of edges) {
        const res = fitPairRot(e.ptsA, e.ptsB, e.nInl, shots[e.i].w, shots[e.i].h, fUse, k1);
        relRots.push({ i: e.i, j: e.j, R: res.R, err: res.medErr, nInl: e.nInl, dP: e.dP });
        if (e.nInl >= 12 && e.dP < 10 && res.medErr < 1.2) {
          // Pan rotation axis in camera coordinates reveals exact true camera pitch & roll!
          let ax0 = res.ax[0], ax1 = res.ax[1], ax2 = res.ax[2];
          if (ax1 < 0) { ax0 = -ax0; ax1 = -ax1; ax2 = -ax2; }
          const measPitch = Math.atan2(-ax2, ax1) * RAD;
          const measRoll = Math.atan2(ax0, ax1) * RAD;
          // Subtract expected motor tilt offset of this row so we get tilt=0 base pitch
          const rowTiltAvg = 0.5 * (shots[e.i].tilt + shots[e.j].tilt);
          const estBaseP = measPitch - sgn * rowTiltAvg * (tiltSpan * 0.5);
          if (Math.abs(estBaseP) < 75 && Math.abs(measRoll) < 20) {
            pitchEstimates.push(estBaseP);
            rollEstimates.push(measRoll);
          }
        }
      }
      if (opts.align && pitchEstimates.length >= 2) {
        basePitch = median(pitchEstimates);
        baseRoll = clamp(median(rollEstimates), -12, 12);
      }

      // Build motor-prior 3D rotation matrices R_w2c[k]
      const Rprior = [];
      const Rlist = [];
      for (let k = 0; k < N; k++) {
        const yDeg = sgn * shots[k].pan * (panSpan * 0.5);
        const pDeg = clamp(basePitch + sgn * shots[k].tilt * (tiltSpan * 0.5), -84, 84);
        const R = eulerW2C(yDeg, pDeg, baseRoll);
        Rprior.push(R);
        Rlist.push(new Float64Array(R));
      }

      // SO(3) Lie-algebra global rotation bundle adjustment anchored to center-most shot
      if (opts.align && relRots.length > 0) {
        let anchor = 0, bestD = 1e9;
        for (let k = 0; k < N; k++) {
          const d = Math.abs(shots[k].pan) + Math.abs(shots[k].tilt + 0.5);
          if (d < bestD) { bestD = d; anchor = k; }
        }
        for (let it = 0; it < 32; it++) {
          const nextR = new Array(N);
          for (let k = 0; k < N; k++) {
            if (k === anchor) { nextR[k] = new Float64Array(Rlist[k]); continue; }
            const dRp = matMul3(Rprior[k], matT3(Rlist[k]));
            const aap = rotToAxisAngle(dRp);
            let wSum = 0.22;
            let rvx = 0.22 * aap.rv[0], rvy = 0.22 * aap.rv[1], rvz = 0.22 * aap.rv[2];
            for (const e of relRots) {
              if (e.err > 1.8 || e.nInl < 8) continue;
              const wt = Math.min(4.0, e.nInl / 10.0) / Math.max(0.25, e.err);
              let Rtgt = null;
              if (k === e.j) Rtgt = matMul3(matT3(e.R), Rlist[e.i]);
              else if (k === e.i) Rtgt = matMul3(e.R, Rlist[e.j]);
              else continue;
              const dR = matMul3(Rtgt, matT3(Rlist[k]));
              const aa = rotToAxisAngle(dR);
              rvx += wt * aa.rv[0]; rvy += wt * aa.rv[1]; rvz += wt * aa.rv[2];
              wSum += wt;
            }
            const step = axisAngleToRot([0.45 * rvx / wSum, 0.45 * rvy / wSum, 0.45 * rvz / wSum]);
            nextR[k] = matMul3(step, Rlist[k]);
          }
          for (let k = 0; k < N; k++) Rlist[k] = nextR[k];
        }
      }

      // Stage 3: Compact ROI Spherical Warping via OpenCV cv.remap (INTER_CUBIC + Monotonic Radial Undistortion!)
      const maxShotW = Math.max(...shots.map(s => s.w));
      const EW = maxShotW >= 900 ? 2560 : 2048;
      const EH = EW >> 1;
      const cosLon = new Float32Array(EW), sinLon = new Float32Array(EW);
      for (let u = 0; u < EW; u++) { const lon = ((u + 0.5) / EW - 0.5) * 2 * Math.PI; cosLon[u] = Math.cos(lon); sinLon[u] = Math.sin(lon); }
      const cosLat = new Float32Array(EH), sinLat = new Float32Array(EH);
      for (let v = 0; v < EH; v++) { const lat = (0.5 - (v + 0.5) / EH) * Math.PI; cosLat[v] = Math.cos(lat); sinLat[v] = Math.sin(lat); }

      reportProg(reqId, 'Undistorting & warping tiles (OpenCV remap)…', EW + '×' + EH + ' · HFOV ' + hfov + '° · k1 ' + k1.toFixed(2), 56);

      const tiles = [];
      const r2Max = k1 < -0.05 ? Math.min(0.90, 0.27 / (-k1)) : 1.40;
      for (let k = 0; k < N; k++) {
        const sh = shots[k], iw = sh.w, ih = sh.h;
        const R = Rlist[k];
        const f = (iw * 0.5) / Math.tan(hfov * 0.5 * DEG);
        const halfW = iw * 0.5, halfH = ih * 0.5;
        const osdCut = Math.max(16, Math.round(ih * 0.08));
        // Compute tight spherical ROI using 16 undistorted perimeter rays
        const Rt = matT3(R);
        let latMin = Math.PI * 0.5, latMax = -Math.PI * 0.5, maxLonOff = 0;
        const cenLon = Math.atan2(Rt[2], Rt[8]); // cam +Z in world = col 2 of Rt = (Rt[2], Rt[5], Rt[8])
        for (let pi = 0; pi < 16; pi++) {
          const t = pi / 16 * 4;
          let sx, sy;
          if (t < 1) { sx = -halfW + t * iw; sy = -halfH; }
          else if (t < 2) { sx = halfW; sy = -halfH + (t - 1) * ih; }
          else if (t < 3) { sx = halfW - (t - 2) * iw; sy = halfH; }
          else { sx = -halfW; sy = halfH - (t - 3) * ih; }
          let xu = sx / f, yu = sy / f;
          for (let it = 0; it < 4; it++) {
            const s = 1 + k1 * (xu * xu + yu * yu);
            if (Math.abs(s) < 0.25) break;
            xu = (sx / f) / s; yu = (sy / f) / s;
          }
          const wx = Rt[0] * xu + Rt[1] * yu + Rt[2];
          const wy = Rt[3] * xu + Rt[4] * yu + Rt[5];
          const wz = Rt[6] * xu + Rt[7] * yu + Rt[8];
          const invL = 1 / Math.hypot(wx, wy, wz);
          const lat = Math.asin(clamp(wy * invL, -1, 1));
          if (lat < latMin) latMin = lat;
          if (lat > latMax) latMax = lat;
          const lon = Math.atan2(wx, wz);
          let dL = Math.abs(lon - cenLon);
          if (dL > Math.PI) dL = 2 * Math.PI - dL;
          if (dL > maxLonOff) maxLonOff = dL;
        }
        const v0 = clamp(Math.floor((0.5 - (latMax + 0.08) / Math.PI) * EH), 0, EH - 1);
        const v1 = clamp(Math.ceil((0.5 - (latMin - 0.08) / Math.PI) * EH), 0, EH - 1);
        const fullWrap = maxLonOff > 1.35 || Math.abs(latMax) > 1.24 || Math.abs(latMin) > 1.24;
        const uHalf = fullWrap ? (EW >> 1) : Math.min((EW >> 1) - 1, Math.ceil(((maxLonOff + 0.08) / (2 * Math.PI)) * EW));
        const uCen = ((Math.round(((cenLon / (2 * Math.PI)) + 0.5) * EW) % EW) + EW) % EW;
        const uStart = fullWrap ? 0 : (((uCen - uHalf) % EW) + EW) % EW;
        const bw = fullWrap ? EW : (uHalf * 2 + 1);
        const bh = v1 - v0 + 1;

        const mapX = new Float32Array(bw * bh);
        const mapY = new Float32Array(bw * bh);
        const valid = new Uint8Array(bw * bh);
        const dist = new Float32Array(bw * bh);
        const colHas = new Uint8Array(EW);
        const effH = Math.max(1, ih - osdCut);

        for (let ry = 0; ry < bh; ry++) {
          const v = v0 + ry;
          const cl = cosLat[v], sl = sinLat[v];
          const rOff = ry * bw;
          for (let rx = 0; rx < bw; rx++) {
            let u = uStart + rx;
            if (u >= EW) u -= EW;
            const wx = cl * sinLon[u], wy = sl, wz = cl * cosLon[u];
            const cz = R[6] * wx + R[7] * wy + R[8] * wz;
            const idx = rOff + rx;
            if (cz <= 0.18) { mapX[idx] = -10; mapY[idx] = -10; continue; }
            const invCz = 1 / cz;
            const xu = (R[0] * wx + R[1] * wy + R[2] * wz) * invCz;
            const yu = (R[3] * wx + R[4] * wy + R[5] * wz) * invCz;
            const r2 = xu * xu + yu * yu;
            if (r2 >= r2Max) { mapX[idx] = -10; mapY[idx] = -10; continue; }
            const ds = 1 + k1 * r2;
            const px = halfW + f * xu * ds;
            const py = halfH + f * yu * ds;
            mapX[idx] = px; mapY[idx] = py;
            if (px >= 1.5 && px <= iw - 2.5 && py >= 1.5 && py <= effH - 1.5) {
              valid[idx] = 1;
              colHas[u] = 1;
              const nx = (px / iw - 0.5) * 2;
              const ny = (py / effH - 0.5) * 2;
              dist[idx] = Math.max(0.01, (1 - nx * nx) * (1 - ny * ny));
            }
          }
        }

        // OpenCV bicubic remap on this compact ROI!
        const srcMat = cv.matFromArray(ih, iw, cv.CV_8UC4, new Uint8Array(sh.rgba));
        const mxMat = cv.matFromArray(bh, bw, cv.CV_32FC1, mapX);
        const myMat = cv.matFromArray(bh, bw, cv.CV_32FC1, mapY);
        const dstMat = new cv.Mat();
        cv.remap(srcMat, dstMat, mxMat, myMat, cv.INTER_CUBIC, cv.BORDER_REPLICATE);
        const warpedRgba = new Uint8Array(dstMat.data); // copy out of WASM heap immediately
        srcMat.delete(); mxMat.delete(); myMat.delete(); dstMat.delete();

        const uStartLocal = uStart;
        tiles.push({
          rgba: warpedRgba, valid, dist, colHas,
          box: { x0: uStartLocal, y0: v0, y1: v1, bw, bh, fullWrap },
          lookup(u, v) {
            if (v < v0 || v > v1) return -1;
            let rx = u - uStartLocal;
            if (rx < 0) rx += EW;
            if (rx >= bw) return -1;
            const idx = (v - v0) * bw + rx;
            return valid[idx] ? idx : -1;
          },
          gain: [1, 1, 1],
        });
      }

      // Stage 4: Median-Ratio Per-Channel Exposure & White-Balance Equalization (well-exposed overlap pixels)
      if (opts.expo && N >= 2) {
        reportProg(reqId, 'Balancing exposure & white balance…', 'Removing bright screen & window color shifts', 66);
        const pairRatios = [];
        for (let i = 0; i < N; i++) {
          for (let j = i + 1; j < N; j++) {
            const tA = tiles[i], tB = tiles[j];
            const y0 = Math.max(tA.box.y0, tB.box.y0), y1 = Math.min(tA.box.y1, tB.box.y1);
            if (y1 - y0 < 8) continue;
            const rR = [], rG = [], rB = [];
            for (let v = y0; v <= y1; v += 3) {
              for (let u = 0; u < EW; u += 3) {
                if (!tA.colHas[u] || !tB.colHas[u]) continue;
                const ia = tA.lookup(u, v); if (ia < 0) continue;
                const ib = tB.lookup(u, v); if (ib < 0) continue;
                const pA = ia << 2, pB = ib << 2;
                const aR = tA.rgba[pA], aG = tA.rgba[pA + 1], aB = tA.rgba[pA + 2];
                const bR = tB.rgba[pB], bG = tB.rgba[pB + 1], bB = tB.rgba[pB + 2];
                // Exclude blown highlights (>240) and deep shadows (<12)
                if (Math.max(aR, aG, aB, bR, bG, bB) >= 240 || Math.min(aR, aG, aB, bR, bG, bB) <= 12) continue;
                rR.push((aR + 8) / (bR + 8));
                rG.push((aG + 8) / (bG + 8));
                rB.push((aB + 8) / (bB + 8));
              }
            }
            if (rR.length >= 40) {
              pairRatios.push({
                i, j,
                lr: [
                  Math.log(clamp(median(rR), 0.62, 1.62)),
                  Math.log(clamp(median(rG), 0.62, 1.62)),
                  Math.log(clamp(median(rB), 0.62, 1.62)),
                ],
              });
            }
          }
        }
        if (pairRatios.length > 0) {
          const logG = [new Float64Array(N), new Float64Array(N), new Float64Array(N)];
          for (let ch = 0; ch < 3; ch++) {
            for (let it = 0; it < 24; it++) {
              const acc = new Float64Array(N), cnt = new Float64Array(N);
              for (const pr of pairRatios) {
                acc[pr.j] += logG[ch][pr.i] + pr.lr[ch]; cnt[pr.j] += 1;
                acc[pr.i] += logG[ch][pr.j] - pr.lr[ch]; cnt[pr.i] += 1;
              }
              let sum = 0;
              for (let k = 0; k < N; k++) {
                if (cnt[k] > 0) logG[ch][k] = (acc[k] / (cnt[k] + 0.15)) * 0.95;
                sum += logG[ch][k];
              }
              const avg = sum / N;
              for (let k = 0; k < N; k++) logG[ch][k] = clamp(logG[ch][k] - avg, -0.50, 0.50);
            }
            for (let k = 0; k < N; k++) tiles[k].gain[ch] = Math.exp(logG[ch][k]);
          }
          // Apply gain to warped tile RGBA buffers in place
          for (let k = 0; k < N; k++) {
            const d = tiles[k].rgba, gR = tiles[k].gain[0], gG = tiles[k].gain[1], gB = tiles[k].gain[2];
            for (let p = 0; p < d.length; p += 4) {
              d[p]     = clamp(d[p] * gR, 0, 255);
              d[p + 1] = clamp(d[p + 1] * gG, 0, 255);
              d[p + 2] = clamp(d[p + 2] * gB, 0, 255);
            }
          }
        }
      }

      // Stage 5: Optimal Anti-Ghosting Seam Finder (Center-Distance Voronoi + DP Minimum-Error Seam Cuts!)
      reportProg(reqId, 'Cutting anti-ghosting seams…', 'Dynamic-programming minimum-error seam finder', 74);
      const owner = new Int16Array(EW * EH).fill(-1);
      const bestDist = new Float32Array(EW * EH).fill(-1);
      for (let k = 0; k < N; k++) {
        const t = tiles[k], { x0, y0, bw, bh } = t.box;
        for (let ry = 0; ry < bh; ry++) {
          const rowO = (y0 + ry) * EW, rOff = ry * bw;
          for (let rx = 0; rx < bw; rx++) {
            const idx = rOff + rx;
            if (!t.valid[idx]) continue;
            let u = x0 + rx; if (u >= EW) u -= EW;
            const oi = rowO + u;
            if (t.dist[idx] > bestDist[oi]) { bestDist[oi] = t.dist[idx]; owner[oi] = k; }
          }
        }
      }

      if (opts.multiband && N >= 2) {
        for (let i = 0; i < N; i++) {
          for (let j = i + 1; j < N; j++) {
            const tA = tiles[i], tB = tiles[j];
            if (Math.min(tA.box.y1, tB.box.y1) - Math.max(tA.box.y0, tB.box.y0) < 12) continue;
            // Check if same row -> vertical seam cut; different rows -> horizontal seam cut
            const sameRow = (shots[i].row === shots[j].row);
            const dY = Math.abs(wrapDeg(shots[j].yawPrior - shots[i].yawPrior));
            if (sameRow && dY < 85) {
              refinePairSeam(owner, EW, EH, tA, tB, i, j, true);
            } else if (!sameRow && dY < 55) {
              refinePairSeam(owner, EW, EH, tA, tB, i, j, false);
            }
          }
        }
      }

      // Stage 6: 5-Level OpenCV Laplacian Pyramid Multi-Band Blending (with 64 px circular 360° wrap!)
      const outRGBA = new Uint8ClampedArray(EW * EH * 4);
      if (opts.multiband) {
        reportProg(reqId, '5-Level OpenCV Laplacian Pyramid blend…', 'Seamless 360° circular multi-band fusion', 84);
        const LEVELS = 5;
        const PAD = 64;
        const PW = EW + PAD * 2;

        // Precompute exact pyramid level sizes matching cv.pyrDown rounding ((s + 1) >> 1)
        const lvlW = [PW], lvlH = [EH];
        for (let l = 0; l < LEVELS; l++) {
          lvlW.push((lvlW[l] + 1) >> 1);
          lvlH.push((lvlH[l] + 1) >> 1);
        }
        const accRGB = [];
        const accW = [];
        for (let l = 0; l <= LEVELS; l++) {
          accRGB.push(new Float32Array(lvlW[l] * lvlH[l] * 3));
          accW.push(new Float32Array(lvlW[l] * lvlH[l]));
        }

        // Process one tile at a time in OpenCV WASM to keep peak WASM RAM < 28 MB!
        const tileBuf = new Float32Array(PW * EH * 3);
        const maskBuf = new Float32Array(PW * EH);
        const validBuf = new Uint8Array(PW * EH);

        for (let k = 0; k < N; k++) {
          const t = tiles[k];
          let ownCnt = 0;
          validBuf.fill(0);
          maskBuf.fill(0);
          // Populate padded tile image + binary optimal-seam mask + compute mean color for border fill
          let mR = 0, mG = 0, mB = 0, vCnt = 0;
          const { x0, y0, bw, bh } = t.box;
          for (let ry = 0; ry < bh; ry++) {
            const v = y0 + ry;
            const rOff = ry * bw;
            const pRow = v * PW;
            const oRow = v * EW;
            for (let rx = 0; rx < bw; rx++) {
              const idx = rOff + rx;
              if (!t.valid[idx]) continue;
              let u = x0 + rx; if (u >= EW) u -= EW;
              const p = idx << 2;
              const r = t.rgba[p], g = t.rgba[p + 1], b = t.rgba[p + 2];
              mR += r; mG += g; mB += b; vCnt++;
              const isOwn = owner[oRow + u] === k ? 1 : 0;
              if (isOwn) ownCnt++;
              const pu = u + PAD;
              const pi = pRow + pu;
              validBuf[pi] = 1;
              maskBuf[pi] = isOwn;
              tileBuf[pi * 3] = r; tileBuf[pi * 3 + 1] = g; tileBuf[pi * 3 + 2] = b;
              // Mirror circular 64 px left/right wrap zones
              if (u >= EW - PAD) {
                const wl = pRow + (u - (EW - PAD));
                validBuf[wl] = 1; maskBuf[wl] = isOwn;
                tileBuf[wl * 3] = r; tileBuf[wl * 3 + 1] = g; tileBuf[wl * 3 + 2] = b;
              }
              if (u < PAD) {
                const wr = pRow + (PAD + EW + u);
                validBuf[wr] = 1; maskBuf[wr] = isOwn;
                tileBuf[wr * 3] = r; tileBuf[wr * 3 + 1] = g; tileBuf[wr * 3 + 2] = b;
              }
            }
          }
          if (ownCnt < 16 || vCnt < 16) continue;
          mR /= vCnt; mG /= vCnt; mB /= vCnt;

          // Smooth nearest-edge border extrapolation into invalid pixels so pyramid Gaussian blur NEVER pulls black into valid seams!
          for (let v = 0; v < EH; v++) {
            const pRow = v * PW;
            // Forward horizontal smear
            let lr = mR, lg = mG, lb = mB, seen = false;
            for (let u = 0; u < PW; u++) {
              const pi = pRow + u;
              if (validBuf[pi]) { lr = tileBuf[pi * 3]; lg = tileBuf[pi * 3 + 1]; lb = tileBuf[pi * 3 + 2]; seen = true; }
              else if (seen) { tileBuf[pi * 3] = lr; tileBuf[pi * 3 + 1] = lg; tileBuf[pi * 3 + 2] = lb; }
            }
            // Backward fill for pixels left of first valid pixel
            if (seen) {
              let rr = mR, rg = mG, rb = mB, rseen = false;
              for (let u = PW - 1; u >= 0; u--) {
                const pi = pRow + u;
                if (validBuf[pi]) { rr = tileBuf[pi * 3]; rg = tileBuf[pi * 3 + 1]; rb = tileBuf[pi * 3 + 2]; rseen = true; }
                else if (rseen) {
                  // Only overwrite if not already filled, or blend cleanly
                  tileBuf[pi * 3] = rr; tileBuf[pi * 3 + 1] = rg; tileBuf[pi * 3 + 2] = rb;
                }
              }
            } else {
              for (let u = 0; u < PW; u++) {
                const pi = pRow + u;
                tileBuf[pi * 3] = mR; tileBuf[pi * 3 + 1] = mG; tileBuf[pi * 3 + 2] = mB;
              }
            }
          }
          // Vertical edge smear above y0 and below y1
          for (let u = 0; u < PW; u++) {
            let fv = -1, lv = -1;
            for (let v = 0; v < EH; v++) { if (validBuf[v * PW + u]) { if (fv < 0) fv = v; lv = v; } }
            if (fv > 0) {
              const s = (fv * PW + u) * 3;
              for (let v = 0; v < fv; v++) { const d = (v * PW + u) * 3; tileBuf[d] = tileBuf[s]; tileBuf[d + 1] = tileBuf[s + 1]; tileBuf[d + 2] = tileBuf[s + 2]; }
            }
            if (lv >= 0 && lv < EH - 1) {
              const s = (lv * PW + u) * 3;
              for (let v = lv + 1; v < EH; v++) { const d = (v * PW + u) * 3; tileBuf[d] = tileBuf[s]; tileBuf[d + 1] = tileBuf[s + 1]; tileBuf[d + 2] = tileBuf[s + 2]; }
            }
          }

          // Build OpenCV Gaussian Pyramid of image & mask -> accumulate weighted Laplacian bands!
          const gImg = [], gMsk = [];
          try {
            gImg.push(cv.matFromArray(EH, PW, cv.CV_32FC3, tileBuf));
            gMsk.push(cv.matFromArray(EH, PW, cv.CV_32FC1, maskBuf));
            for (let l = 0; l < LEVELS; l++) {
              const dnI = new cv.Mat(), dnM = new cv.Mat();
              cv.pyrDown(gImg[l], dnI, new cv.Size(lvlW[l + 1], lvlH[l + 1]));
              cv.pyrDown(gMsk[l], dnM, new cv.Size(lvlW[l + 1], lvlH[l + 1]));
              gImg.push(dnI); gMsk.push(dnM);
            }
            for (let l = 0; l <= LEVELS; l++) {
              const aRGB = accRGB[l], aW = accW[l];
              const mD = gMsk[l].data32F;
              let bandD;
              let tmpUp = null, lapM = null;
              try {
                if (l < LEVELS) {
                  tmpUp = new cv.Mat();
                  lapM = new cv.Mat();
                  cv.pyrUp(gImg[l + 1], tmpUp, new cv.Size(lvlW[l], lvlH[l]));
                  cv.subtract(gImg[l], tmpUp, lapM);
                  bandD = lapM.data32F;
                } else {
                  bandD = gImg[l].data32F;
                }
                const len = mD.length;
                for (let i = 0; i < len; i++) {
                  const wt = mD[i];
                  if (wt <= 1e-6) continue;
                  aW[i] += wt;
                  const j = i * 3;
                  aRGB[j]     += bandD[j] * wt;
                  aRGB[j + 1] += bandD[j + 1] * wt;
                  aRGB[j + 2] += bandD[j + 2] * wt;
                }
              } finally {
                if (tmpUp) tmpUp.delete();
                if (lapM) lapM.delete();
              }
            }
          } finally {
            for (const m of gImg) m.delete();
            for (const m of gMsk) m.delete();
          }
        }

        // Normalize each pyramid level and collapse top-down via cv.pyrUp!
        const normMats = [];
        let cur = null;
        try {
          for (let l = 0; l <= LEVELS; l++) {
            const aRGB = accRGB[l], aW = accW[l], len = aW.length;
            for (let i = 0; i < len; i++) {
              const wv = aW[i];
              if (wv > 1e-6) {
                const inv = 1 / wv, j = i * 3;
                aRGB[j] *= inv; aRGB[j + 1] *= inv; aRGB[j + 2] *= inv;
              }
            }
            normMats.push(cv.matFromArray(lvlH[l], lvlW[l], cv.CV_32FC3, aRGB));
          }
          cur = normMats[LEVELS].clone();
          for (let l = LEVELS - 1; l >= 0; l--) {
            const up = new cv.Mat(), nxt = new cv.Mat();
            try {
              cv.pyrUp(cur, up, new cv.Size(lvlW[l], lvlH[l]));
              cv.add(up, normMats[l], nxt);
              cur.delete();
              cur = nxt;
            } catch (e) {
              nxt.delete();
              throw e;
            } finally {
              up.delete();
            }
          }
          const fD = cur.data32F;
          for (let v = 0; v < EH; v++) {
            for (let u = 0; u < EW; u++) {
              const si = (v * PW + u + PAD) * 3;
              const di = (v * EW + u) << 2;
              outRGBA[di]     = clamp(fD[si], 0, 255);
              outRGBA[di + 1] = clamp(fD[si + 1], 0, 255);
              outRGBA[di + 2] = clamp(fD[si + 2], 0, 255);
              outRGBA[di + 3] = 255;
            }
          }
        } finally {
          for (const m of normMats) m.delete();
          if (cur) cur.delete();
        }
      } else {
        // Fast direct owner copy (when multi-band switch is OFF)
        for (let v = 0; v < EH; v++) {
          for (let u = 0; u < EW; u++) {
            const oi = v * EW + u, k = owner[oi], di = oi << 2;
            if (k >= 0) {
              const idx = tiles[k].lookup(u, v);
              if (idx >= 0) {
                const p = idx << 2;
                outRGBA[di] = tiles[k].rgba[p]; outRGBA[di + 1] = tiles[k].rgba[p + 1];
                outRGBA[di + 2] = tiles[k].rgba[p + 2]; outRGBA[di + 3] = 255;
                continue;
              }
            }
            outRGBA[di] = 15; outRGBA[di + 1] = 18; outRGBA[di + 2] = 26; outRGBA[di + 3] = 255;
          }
        }
      }

      // Stage 7: Compute Clean Rectangular Flat Auto-Crop Bounds + Silky Ambient Zenith/Nadir Cap Fill!
      reportProg(reqId, 'Finishing 360° dome & flat crop…', 'Silky ambient zenith/nadir gradient', 94);
      let cropY0 = -1, cropY1 = -1;
      for (let v = 0; v < EH; v++) {
        let vc = 0;
        const rowO = v * EW;
        for (let u = 0; u < EW; u++) if (owner[rowO + u] >= 0) vc++;
        if (vc >= EW * 0.94) {
          if (cropY0 < 0) cropY0 = v;
          cropY1 = v;
        }
      }
      if (cropY0 < 0 || (cropY1 - cropY0) < 32) {
        cropY0 = EH; cropY1 = 0;
        for (let v = 0; v < EH; v++) {
          const rowO = v * EW;
          for (let u = 0; u < EW; u++) if (owner[rowO + u] >= 0) { if (v < cropY0) cropY0 = v; if (v > cropY1) cropY1 = v; break; }
        }
        if (cropY0 >= cropY1) { cropY0 = 0; cropY1 = EH - 1; }
      }
      // Save un-blurred raw valid flat crop before zenith/nadir ambient dome fill!
      const flatH = cropY1 - cropY0 + 1;
      const flatRGBA = new Uint8ClampedArray(EW * flatH * 4);
      flatRGBA.set(outRGBA.subarray(cropY0 * EW * 4, (cropY1 + 1) * EW * 4));

      // Fill uncovered zenith & nadir caps via OpenCV GaussianBlur + distanceTransform (zero black voids or harsh streaks!)
      const invMask = new Uint8Array(EW * EH);
      let hasInv = false;
      for (let u = 0; u < EW; u++) {
        let tv = -1, bv = -1;
        for (let v = 0; v < EH; v++) {
          const oi = v * EW + u;
          if (owner[oi] >= 0) { if (tv < 0) tv = v; bv = v; }
          else { invMask[oi] = 255; hasInv = true; }
        }
        if (tv > 0) {
          const ei = (tv * EW + u) << 2;
          for (let v = 0; v < tv; v++) {
            const di = (v * EW + u) << 2;
            outRGBA[di] = outRGBA[ei]; outRGBA[di + 1] = outRGBA[ei + 1]; outRGBA[di + 2] = outRGBA[ei + 2]; outRGBA[di + 3] = 255;
          }
        }
        if (bv >= 0 && bv < EH - 1) {
          const ei = (bv * EW + u) << 2;
          for (let v = bv + 1; v < EH; v++) {
            const di = (v * EW + u) << 2;
            outRGBA[di] = outRGBA[ei]; outRGBA[di + 1] = outRGBA[ei + 1]; outRGBA[di + 2] = outRGBA[ei + 2]; outRGBA[di + 3] = 255;
          }
        }
      }
      if (hasInv) {
        // Compute silky ambient cap blur at 1/4 resolution for instant speed + huge smooth radius!
        const sw = EW >> 2, sh = EH >> 2;
        const fullM = cv.matFromArray(EH, EW, cv.CV_8UC4, outRGBA);
        const smallM = new cv.Mat(), blurS = new cv.Mat(), blurFull = new cv.Mat();
        let padM = null, imM = null, dtM = null;
        try {
          cv.resize(fullM, smallM, new cv.Size(sw, sh), 0, 0, cv.INTER_AREA);
          // Circular wrap pad before Gaussian blur so seam across 0/EW stays invisible
          const padS = 24;
          padM = new cv.Mat(sh, sw + padS * 2, cv.CV_8UC4);
          const rL = smallM.roi(new cv.Rect(sw - padS, 0, padS, sh));
          const rR = smallM.roi(new cv.Rect(0, 0, padS, sh));
          const pL = padM.roi(new cv.Rect(0, 0, padS, sh));
          const pC = padM.roi(new cv.Rect(padS, 0, sw, sh));
          const pR = padM.roi(new cv.Rect(padS + sw, 0, padS, sh));
          rL.copyTo(pL);
          smallM.copyTo(pC);
          rR.copyTo(pR);
          rL.delete(); rR.delete(); pL.delete(); pC.delete(); pR.delete();
          cv.GaussianBlur(padM, blurS, new cv.Size(0, 0), 14, 10);
          const cropB = blurS.roi(new cv.Rect(padS, 0, sw, sh));
          cv.resize(cropB, blurFull, new cv.Size(EW, EH), 0, 0, cv.INTER_LINEAR);
          cropB.delete();

          imM = cv.matFromArray(EH, EW, cv.CV_8UC1, invMask);
          dtM = new cv.Mat();
          cv.distanceTransform(imM, dtM, cv.DIST_L2, 5);
          const dtD = dtM.data32F, bD = blurFull.data;
          const dimSpan = EH * 0.48;
          for (let oi = 0; oi < EW * EH; oi++) {
            const d = dtD[oi];
            if (d <= 0) continue;
            const a = d < 26 ? (d / 26) : 1;
            const oma = 1 - a;
            const dim = clamp(1 - (d / dimSpan) * 0.45, 0.42, 1);
            const di = oi << 2;
            outRGBA[di]     = clamp(outRGBA[di] * oma + bD[di] * dim * a, 0, 255);
            outRGBA[di + 1] = clamp(outRGBA[di + 1] * oma + bD[di + 1] * dim * a, 0, 255);
            outRGBA[di + 2] = clamp(outRGBA[di + 2] * oma + bD[di + 2] * dim * a, 0, 255);
          }
        } finally {
          if (dtM) dtM.delete();
          if (imM) imM.delete();
          if (padM) padM.delete();
          blurFull.delete(); blurS.delete(); smallM.delete(); fullM.delete();
        }
      }

      const cropLatTop = (0.5 - cropY0 / EH) * 180;
      const cropLatBot = (0.5 - (cropY1 + 1) / EH) * 180;
      return {
        w: EW, h: EH, rgba: outRGBA.buffer,
        flatW: EW, flatH, flatRgba: flatRGBA.buffer,
        cropLatTop, cropLatBot,
        alignedPairs, hfovDeg: Math.round(hfov), k1: Number(k1.toFixed(2)),
        panSpanDeg: Number(panSpan.toFixed(1)),
        basePitchDeg: Number(basePitch.toFixed(1)),
        engine: 'opencv-wasm',
      };
    }

    // ---- OpenCV WASM Slit-Scan (Pushbroom Strip) Engine:
    //  1. Prebuilt cylindrical + radial-k1 + pitch-tilt-corrected cv.remap LUT (built ONCE!)
    //  2. cv.Laplacian + cv.meanStdDev sharpness filter (drops motion-blurred frames)
    //  3. cv.matchTemplate + cv.minMaxLoc (exact sub-pixel strip shift) + ORB + BFMatcher + RANSAC (ignores moving people)
    //  4. cv.mean overlap exposure & white-balance matching
    //  5. cv.addWeighted crisp 6 px (4-8 px) seam blend (no hard edges, no wide cross-fade ghosting)
    //  6. Exact 360-degree loop-closure detection & trim (removes duplicated lamps / wrong total width)
    function stitchSlitOpenCV(frames, opts, reqId) {
      const cv = cvInst;
      const N = frames.length;
      if (N < 2) throw new Error('Need at least 2 slit frames');
      const rawH = frames[0].h, fullW = frames[0].fullW, rw = frames[0].rw;
      const osdCut = Math.max(12, Math.round(rawH * 0.08));
      const sh = rawH - osdCut;
      const hfov = opts.hfovDeg || 66;
      const k1 = typeof opts.k1 === 'number' ? opts.k1 : -0.08;
      const pitchDeg = typeof opts.pitchDeg === 'number' ? opts.pitchDeg : 0;
      const modeW = opts.slitW || 'auto';
      const fixedW = modeW === 'auto' ? 0 : Math.max(2, Number(modeW) || 8);
      const fPx = (fullW * 0.5) / Math.tan(hfov * 0.5 * DEG);
      const r2Max = k1 < -0.05 ? Math.min(0.90, 0.27 / (-k1)) : 1.40;

      reportProg(reqId, 'Unwarping slit strips (OpenCV remap)…', N + ' ribbons · k1=' + k1.toFixed(2) + ' · pitch=' + pitchDeg.toFixed(1) + '°', 18);

      // 1. Build cylindrical + radial-k1 + upward-tilt-corrected lookup map (mapX, mapY) ONCE!
      const mapXArr = new Float32Array(rw * sh);
      const mapYArr = new Float32Array(rw * sh);
      const pRad = clamp(pitchDeg, -60, 60) * DEG;
      const cp = Math.cos(pRad), sp = Math.sin(pRad);
      const halfRw = rw * 0.5, halfH = rawH * 0.5;
      for (let y = 0; y < sh; y++) {
        const outY = y - halfH;
        // World ray on upright vertical cylinder (Y=down, pitchDeg positive upward):
        const lat = Math.atan(outY / fPx) - pRad;
        const cl = Math.cos(lat), sl = Math.sin(lat);
        for (let x = 0; x < rw; x++) {
          const lon = (x - halfRw) / fPx;
          // World unit ray (X=right, Y=down, Z=forward): wx=cl*sin(lon), wy=sl, wz=cl*cos(lon)
          const wx = cl * Math.sin(lon), wy = sl, wz = cl * Math.cos(lon);
          // Rotate world ray into upward-pitched camera frame (+pRad around X):
          const cx = wx;
          const cy = wy * cp + wz * sp;
          const cz = -wy * sp + wz * cp;
          const idx = y * rw + x;
          if (cz <= 0.2) { mapXArr[idx] = x; mapYArr[idx] = y; continue; }
          const xu = cx / cz, yu = cy / cz;
          const r2 = Math.min(r2Max * 0.96, xu * xu + yu * yu);
          const ds = 1 + k1 * r2;
          mapXArr[idx] = clamp(halfRw + fPx * xu * ds, 0, rw - 1);
          mapYArr[idx] = clamp(halfH + fPx * yu * ds, 0, sh - 1);
        }
      }
      const mapXMat = cv.matFromArray(sh, rw, cv.CV_32FC1, mapXArr);
      const mapYMat = cv.matFromArray(sh, rw, cv.CV_32FC1, mapYArr);

      // 2. Unwarp every ribbon + compute Laplacian sharpness score (cv.Laplacian + cv.meanStdDev)!
      const unwarped = [];
      const grays = [];
      const sharpScores = new Float32Array(N);
      let stripMat = null;
      try {
        try {
          for (let i = 0; i < N; i++) {
            const fr = frames[i];
            const srcM = cv.matFromArray(fr.h, fr.rw, cv.CV_8UC4, new Uint8Array(fr.rgba));
            let srcSized = srcM;
            if (fr.rw !== rw || fr.h !== rawH) {
              srcSized = new cv.Mat();
              cv.resize(srcM, srcSized, new cv.Size(rw, rawH), 0, 0, cv.INTER_LINEAR);
            }
            const dstM = new cv.Mat();
            cv.remap(srcSized, dstM, mapXMat, mapYMat, cv.INTER_CUBIC, cv.BORDER_REPLICATE);
            const gM = new cv.Mat();
            cv.cvtColor(dstM, gM, cv.COLOR_RGBA2GRAY);
            const lapM = new cv.Mat();
            cv.Laplacian(gM, lapM, cv.CV_64F, 3);
            const meanM = new cv.Mat(), stdM = new cv.Mat();
            cv.meanStdDev(lapM, meanM, stdM);
            const sd = stdM.doubleAt(0, 0);
            sharpScores[i] = sd * sd;
            lapM.delete(); meanM.delete(); stdM.delete();
            if (srcSized !== srcM) srcSized.delete();
            srcM.delete();
            unwarped.push(dstM);
            grays.push(gM);
          }
        } finally {
          mapXMat.delete(); mapYMat.delete();
        }

        // Drop locally motion-blurred frames (keep endpoints & avoid dropping two in a row)
        const keepIdx = [];
        let droppedBlur = 0;
        for (let i = 0; i < N; i++) {
          if (i === 0 || i === N - 1 || N < 8) { keepIdx.push(i); continue; }
          const nb = [];
          for (let d = -2; d <= 2; d++) { const j = i + d; if (j >= 0 && j < N) nb.push(sharpScores[j]); }
          const medS = median(nb);
          const prevKept = keepIdx[keepIdx.length - 1];
          if (medS > 15 && sharpScores[i] < medS * 0.52 && (i - prevKept) === 1 && frames[i].dxAuto < rw * 0.25) {
            droppedBlur++;
            continue;
          }
          keepIdx.push(i);
        }

        reportProg(reqId, 'Measuring strip motion (matchTemplate + ORB)…', keepIdx.length + ' sharp frames (' + droppedBlur + ' blurry dropped)', 44);

        const K = keepIdx.length;
        const stepDx = new Float32Array(K);
        let orbChecks = 0, signVotes = 0;
        const orbDet = opts.align ? new cv.ORB(500) : null;
        const bf = opts.align ? new cv.BFMatcher(cv.NORM_HAMMING, false) : null;
        const tmplW = Math.max(24, Math.min(56, Math.floor(rw * 0.25)));
        const tmplX = Math.floor((rw - tmplW) * 0.5);
        const yPad = Math.floor(sh * 0.12), hBand = Math.max(24, sh - yPad * 2);

        try {
          for (let k = 1; k < K; k++) {
            const prevG = grays[keepIdx[k - 1]];
            const curG = grays[keepIdx[k]];
            let dxEst = frames[keepIdx[k]].dxAuto || Math.max(4, Math.round(fullW * 0.015));
            let conf = 0;

            if (rw > tmplW + 12) {
              const tmpl = curG.roi(new cv.Rect(tmplX, yPad, tmplW, hBand));
              const srch = prevG.roi(new cv.Rect(0, yPad, rw, hBand));
              const resM = new cv.Mat();
              cv.matchTemplate(srch, tmpl, resM, cv.TM_CCOEFF_NORMED);
              const mm = cv.minMaxLoc(resM);
              conf = mm.maxVal;
              let bestX = mm.maxLoc.x;
              const atEdge = (bestX <= 1 || bestX >= resM.cols - 2);
              if (!atEdge && bestX > 0 && bestX < resM.cols - 1) {
                const sl = resM.floatAt(0, bestX - 1), sm = resM.floatAt(0, bestX), sr = resM.floatAt(0, bestX + 1);
                const den = sl - 2 * sm + sr;
                if (Math.abs(den) > 1e-6) bestX += clamp(0.5 * (sl - sr) / den, -0.5, 0.5);
              }
              const signedShift = bestX - tmplX;
              if (!atEdge && conf >= 0.85 && Math.abs(signedShift) < 0.8) {
                dxEst = 0;
              } else if (!atEdge && conf >= 0.50 && Math.abs(signedShift) >= 0.8) {
                dxEst = Math.abs(signedShift);
                signVotes += signedShift >= 0 ? 1 : -1;
              } else {
                conf = 0;
              }
              tmpl.delete(); srch.delete(); resM.delete();
            }

            if (opts.align && conf < 0.72 && orbDet && bf) {
              const kp1 = new cv.KeyPointVector(), d1 = new cv.Mat();
              const kp2 = new cv.KeyPointVector(), d2 = new cv.Mat();
              const emptyM = new cv.Mat();
              try {
                orbDet.detectAndCompute(prevG, emptyM, kp1, d1);
                orbDet.detectAndCompute(curG, emptyM, kp2, d2);
                if (d1.rows >= 8 && d2.rows >= 8) {
                  const knn = new cv.DMatchVectorVector();
                  bf.knnMatch(d1, d2, knn, 2);
                  const mA = [], mB = [];
                  for (let m = 0; m < knn.size(); m++) {
                    const dm = knn.get(m);
                    if (dm.size() >= 2) {
                      const a = dm.get(0), b = dm.get(1);
                      if (a.distance < 0.78 * b.distance) {
                        const p1 = kp1.get(a.queryIdx).pt, p2 = kp2.get(a.trainIdx).pt;
                        mA.push(p1.x, p1.y); mB.push(p2.x, p2.y);
                      }
                    }
                    dm.delete();
                  }
                  knn.delete();
                  const nc = mA.length >> 1;
                  if (nc >= 8) {
                    const sM = cv.matFromArray(nc, 1, cv.CV_32FC2, mB);
                    const tM = cv.matFromArray(nc, 1, cv.CV_32FC2, mA);
                    const inlM = new cv.Mat();
                    let H = null;
                    try {
                      H = cv.findHomography(sM, tM, cv.RANSAC, 3.0, inlM);
                      if (H && !H.empty()) {
                        const dxs = [];
                        for (let i = 0; i < nc; i++) if (inlM.ucharAt(i, 0)) dxs.push(mA[i * 2] - mB[i * 2]);
                        if (dxs.length >= 6) {
                          const medDx = median(dxs);
                          if (Math.abs(medDx) >= 0.8 && Math.abs(medDx) < rw * 0.75) {
                            dxEst = Math.abs(medDx);
                            signVotes += medDx >= 0 ? 1 : -1;
                            orbChecks++;
                          }
                        }
                      }
                    } finally {
                      if (H) H.delete();
                      sM.delete(); tM.delete(); inlM.delete();
                    }
                  }
                }
              } finally {
                kp1.delete(); d1.delete(); kp2.delete(); d2.delete(); emptyM.delete();
              }
            }
            stepDx[k] = dxEst;
          }
          stepDx[0] = K > 1 ? stepDx[1] : Math.max(4, Math.round(fullW * 0.015));
        } finally {
          if (orbDet) orbDet.delete();
          if (bf) bf.delete();
        }

        const flowSign = signVotes !== 0 ? (signVotes < 0 ? -1 : 1) : (opts.flowSign < 0 ? -1 : 1);
        const orderedIdx = flowSign >= 0 ? keepIdx : keepIdx.slice().reverse();
        const orderedDx = flowSign >= 0 ? Array.from(stepDx) : Array.from(stepDx).reverse();
        const maxStrip = Math.max(4, Math.min(rw - 12, Math.round(fullW * 0.16)));
        const rawWidths = orderedDx.map((dx, idx) => {
          if (dx === 0 && idx > 0) return 0;
          return fixedW > 0 ? Math.min(fixedW, Math.max(2, rw - 10)) : clamp(Math.round(dx), 2, maxStrip);
        });
        let totalW = 0; for (const w of rawWidths) totalW += w;
        const capScale = totalW > 6144 ? (6144 / totalW) : 1;
        const widths = rawWidths.map(w => w === 0 ? 0 : Math.max(2, Math.round(w * capScale)));
        const outW = Math.max(16, widths.reduce((a, b) => a + b, 0));

        reportProg(reqId, 'Matching strip exposure & blending joins…', 'cv.mean gain balance + 6 px cv.addWeighted', 68);
        const gains = orderedIdx.map(() => [1, 1, 1]);
        if (opts.expo && K >= 3) {
          const logG = [new Float64Array(K), new Float64Array(K), new Float64Array(K)];
          const pairLr = [];
          for (let k = 1; k < K; k++) {
            const prevM = unwarped[orderedIdx[k - 1]];
            const curM = unwarped[orderedIdx[k]];
            const sw = widths[k];
            const ovW = Math.min(12, Math.max(4, sw));
            const cX0 = clamp(Math.floor((rw - sw) * 0.5) - ovW, 0, rw - ovW);
            const pX0 = clamp(Math.floor((rw + widths[k - 1]) * 0.5) - ovW, 0, rw - ovW);
            const rPrev = prevM.roi(new cv.Rect(pX0, yPad, ovW, hBand));
            const rCur = curM.roi(new cv.Rect(cX0, yPad, ovW, hBand));
            const mP = cv.mean(rPrev), mC = cv.mean(rCur);
            rPrev.delete(); rCur.delete();
            pairLr.push([
              Math.log(clamp((mP[0] + 8) / (mC[0] + 8), 0.72, 1.38)),
              Math.log(clamp((mP[1] + 8) / (mC[1] + 8), 0.72, 1.38)),
              Math.log(clamp((mP[2] + 8) / (mC[2] + 8), 0.72, 1.38)),
            ]);
          }
          for (let ch = 0; ch < 3; ch++) {
            let cur = 0, sum = 0;
            for (let k = 1; k < K; k++) {
              cur = clamp(cur * 0.96 + pairLr[k - 1][ch], -0.42, 0.42);
              logG[ch][k] = cur; sum += cur;
            }
            const avg = sum / K;
            for (let k = 0; k < K; k++) gains[k][ch] = Math.exp(clamp(logG[ch][k] - avg, -0.42, 0.42));
          }
        }

        stripMat = new cv.Mat(sh, Math.max(16, outW), cv.CV_8UC4, new cv.Scalar(15, 18, 26, 255));
        let curX = 0;
        for (let k = 0; k < K; k++) {
          const sw = widths[k];
          if (sw <= 0) continue;
          const srcM = unwarped[orderedIdx[k]];
          const gR = gains[k][0], gG = gains[k][1], gB = gains[k][2];
          const feath = (opts.multiband && k > 0) ? Math.min(6, sw, curX, Math.max(0, (rw - sw) >> 1)) : 0;
          const srcStart = Math.max(0, Math.floor((rw - sw) * 0.5));

          const copyW = feath + sw;
          const copyX0 = Math.max(0, srcStart - feath);
          const effCopyW = Math.min(copyW, rw - copyX0);
          const roiSrc = srcM.roi(new cv.Rect(copyX0, 0, effCopyW, sh));
          const scaled = roiSrc.clone();
          roiSrc.delete();
          try {
            if (Math.abs(gR - 1) > 0.005 || Math.abs(gG - 1) > 0.005 || Math.abs(gB - 1) > 0.005) {
              const d = scaled.data;
              for (let p = 0; p < d.length; p += 4) {
                d[p]     = clamp(d[p] * gR, 0, 255);
                d[p + 1] = clamp(d[p + 1] * gG, 0, 255);
                d[p + 2] = clamp(d[p + 2] * gB, 0, 255);
              }
            }
            if (feath > 0 && effCopyW > feath) {
              for (let ox = 0; ox < feath; ox++) {
                const alpha = (ox + 1) / (feath + 1);
                const dstCol = stripMat.roi(new cv.Rect(curX - feath + ox, 0, 1, sh));
                const srcCol = scaled.roi(new cv.Rect(ox, 0, 1, sh));
                cv.addWeighted(dstCol, 1 - alpha, srcCol, alpha, 0, dstCol);
                dstCol.delete(); srcCol.delete();
              }
            }
            const mainW = Math.min(sw, stripMat.cols - curX, effCopyW - feath);
            if (mainW > 0) {
              const srcMain = scaled.roi(new cv.Rect(feath, 0, mainW, sh));
              const dstMain = stripMat.roi(new cv.Rect(curX, 0, mainW, sh));
              srcMain.copyTo(dstMain);
              srcMain.delete(); dstMain.delete();
            }
          } finally {
            scaled.delete();
          }
          curX += sw;
        }

        // 6. Exact 360-Degree Loop Closure Detection & Trim via cv.matchTemplate + cv.minMaxLoc!
        let finalW = Math.max(16, curX);
        let closed360 = false;
        const min360Px = Math.round(fullW * 2.6);
        if (opts.align && finalW >= min360Px) {
          reportProg(reqId, 'Checking exact 360° loop closure…', 'Removing duplicated end overlap', 86);
          const stripGray = new cv.Mat();
          const sRoi = stripMat.roi(new cv.Rect(0, 0, finalW, sh));
          try {
            cv.cvtColor(sRoi, stripGray, cv.COLOR_RGBA2GRAY);
          } finally {
            sRoi.delete();
          }
          const patchW = clamp(Math.round(finalW * 0.06), 48, 128);
          const srchStart = Math.floor(finalW * 0.62);
          const srchW = finalW - srchStart;
          try {
            if (srchW > patchW + 16) {
              const headT = stripGray.roi(new cv.Rect(0, yPad, patchW, hBand));
              const hMean = new cv.Mat(), hStd = new cv.Mat();
              cv.meanStdDev(headT, hMean, hStd);
              const hasTex = hStd.doubleAt(0, 0) >= 14.0;
              hMean.delete(); hStd.delete();
              if (hasTex) {
                const tailS = stripGray.roi(new cv.Rect(srchStart, yPad, srchW, hBand));
                const res360 = new cv.Mat();
                try {
                  cv.matchTemplate(tailS, headT, res360, cv.TM_CCOEFF_NORMED);
                  const mm = cv.minMaxLoc(res360);
                  if (mm.maxVal >= 0.72) {
                    const cutX = srchStart + mm.maxLoc.x;
                    if (cutX >= Math.floor(finalW * 0.64) && cutX < finalW - 4) {
                      const wBl = Math.min(6, finalW - cutX, cutX);
                      for (let ox = 0; ox < wBl; ox++) {
                        const a = (ox + 1) / (wBl + 1);
                        const cHead = stripMat.roi(new cv.Rect(ox, 0, 1, sh));
                        const cTail = stripMat.roi(new cv.Rect(cutX + ox, 0, 1, sh));
                        cv.addWeighted(cTail, 1 - a, cHead, a, 0, cHead);
                        cHead.delete(); cTail.delete();
                      }
                      finalW = cutX;
                      closed360 = true;
                    }
                  }
                } finally {
                  tailS.delete(); res360.delete();
                }
              }
              headT.delete();
            }
          } finally {
            stripGray.delete();
          }
        }

        const finalRoi = stripMat.roi(new cv.Rect(0, 0, finalW, sh));
        const finalCopy = finalRoi.clone();
        const stripRgba = new Uint8ClampedArray(finalCopy.data);
        finalRoi.delete(); finalCopy.delete();

        return {
          stripW: finalW, stripH: sh, stripRgba: stripRgba.buffer,
          frames: K, droppedBlur, orbChecks, closed360,
          avgStripW: (finalW / K).toFixed(1),
          effectiveSpanDeg: closed360 ? 360 : (opts.panSpanDeg || 355),
          engine: 'OpenCV WASM 4.3',
        };
      } finally {
        for (const m of unwarped) m.delete();
        for (const g of grays) g.delete();
        if (stripMat) stripMat.delete();
      }
    }

    self.onmessage = async (ev) => {
      const msg = ev.data;
      if (msg.type === 'init') {
        try {
          const jsUrl = URL.createObjectURL(new Blob([msg.jsText], { type: 'application/javascript' }));
          try { importScripts(jsUrl); } finally { URL.revokeObjectURL(jsUrl); }
          const readyP = new Promise((res, rej) => {
            Module.wasmBinary = msg.wasmBuf;
            Module.onRuntimeInitialized = () => res();
            Module.onAbort = (e) => rej(new Error('OpenCV WASM abort: ' + e));
          });
          cvInst = (typeof self.cv === 'function') ? self.cv() : self.cv;
          await readyP;
          self.postMessage({ type: 'init_done', ok: true });
        } catch (e) {
          self.postMessage({ type: 'init_done', ok: false, err: String(e && e.message || e) });
        }
      } else if (msg.type === 'stitch') {
        try {
          const res = stitchOpenCV(msg.shots, msg.opts, msg.reqId);
          self.postMessage({ type: 'stitch_done', reqId: msg.reqId, ok: true, res }, [res.rgba, res.flatRgba]);
        } catch (e) {
          self.postMessage({ type: 'stitch_done', reqId: msg.reqId, ok: false, err: String(e && e.stack || e) });
        }
      } else if (msg.type === 'slit_stitch') {
        try {
          const res = stitchSlitOpenCV(msg.frames, msg.opts, msg.reqId);
          self.postMessage({ type: 'stitch_done', reqId: msg.reqId, ok: true, res }, [res.stripRgba]);
        } catch (e) {
          self.postMessage({ type: 'stitch_done', reqId: msg.reqId, ok: false, err: String(e && e.stack || e) });
        }
      }
    };
  }

  function resetCvWorker(reason) {
    const err = new Error(reason || 'OpenCV worker crashed');
    for (const [, cb] of st.cvPending) {
      try { cb.rej(err); } catch (_) {}
    }
    st.cvPending.clear();
    if (st.cvWorker) {
      try { st.cvWorker.terminate(); } catch (_) {}
      st.cvWorker = null;
    }
    st.cvPromise = null;
    st.cvState = 'offline';
    updateCvPill();
  }

  async function ensureOpenCvWorker() {
    if ($('pano_cv_engine') && $('pano_cv_engine').value === 'js') return null;
    if (st.cvState === 'ready' && st.cvWorker) return st.cvWorker;
    if (st.cvState === 'offline') return null;
    if (st.cvPromise) return st.cvPromise;

    st.cvState = 'loading';
    updateCvPill();
    st.cvPromise = (async () => {
      const ctrl = new AbortController();
      const timer = setTimeout(() => ctrl.abort(), 14000);
      let worker = null;
      try {
        const [rawJsBuf, wasmBuf] = await Promise.all([
          fetch(OPENCV_CDN + 'opencv.js', { signal: ctrl.signal, cache: 'force-cache' }).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.arrayBuffer(); }),
          fetch(OPENCV_CDN + 'opencv.wasm', { signal: ctrl.signal, cache: 'force-cache' }).then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.arrayBuffer(); }),
        ]);
        clearTimeout(timer);
        const [jsHash, wasmHash] = await Promise.all([sha256Hex(rawJsBuf), sha256Hex(wasmBuf)]);
        if (jsHash !== OPENCV_JS_SHA256 || wasmHash !== OPENCV_WASM_SHA256) {
          throw new Error('OpenCV WASM SRI SHA-256 verification failed');
        }
        const rawJs = new TextDecoder('utf-8').decode(rawJsBuf);
        const jsText = patchOpenCvCspSafe(rawJs);
        const wUrl = URL.createObjectURL(new Blob(['(' + __panoCvWorkerMain.toString() + ')()'], { type: 'application/javascript' }));
        try { worker = new Worker(wUrl); } finally { URL.revokeObjectURL(wUrl); }

        await new Promise((res, rej) => {
          const handleMsg = (ev) => {
            const m = ev.data;
            if (m && m.type === 'init_done') {
              worker.removeEventListener('message', handleMsg);
              worker.removeEventListener('error', handleErr);
              if (m.ok) res(); else rej(new Error(m.err || 'OpenCV init failed'));
            }
          };
          const handleErr = (e) => {
            worker.removeEventListener('message', handleMsg);
            worker.removeEventListener('error', handleErr);
            rej(new Error(e && e.message || 'Worker error'));
          };
          worker.addEventListener('message', handleMsg);
          worker.addEventListener('error', handleErr);
          worker.postMessage({ type: 'init', jsText, wasmBuf }, [wasmBuf]);
        });

        worker.addEventListener('message', (ev) => {
          const m = ev.data;
          if (!m) return;
          if (m.type === 'progress') {
            if ($('pano_prog_ov') && !$('pano_prog_ov').hidden) {
              $('pano_prog_t').textContent = m.title || 'Stitching with OpenCV WASM…';
              if (m.sub) $('pano_prog_sub').textContent = m.sub;
              if (typeof m.pct === 'number') $('pano_bar_fill').style.width = clamp(m.pct, 5, 99) + '%';
            }
          } else if (m.type === 'stitch_done') {
            const cb = st.cvPending.get(m.reqId);
            if (cb) {
              st.cvPending.delete(m.reqId);
              if (m.ok) cb.res(m.res); else cb.rej(new Error(m.err || 'OpenCV stitch failed'));
            }
          }
        });
        worker.addEventListener('error', (ev) => {
          if (st.cvWorker === worker) resetCvWorker((ev && ev.message) || 'OpenCV worker crashed');
        });
        worker.addEventListener('messageerror', () => {
          if (st.cvWorker === worker) resetCvWorker('OpenCV worker message error');
        });

        st.cvWorker = worker;
        st.cvState = 'ready';
        updateCvPill();
        return worker;
      } catch (e) {
        clearTimeout(timer);
        if (worker) { try { worker.terminate(); } catch (_) {} }
        st.cvState = 'offline';
        st.cvPromise = null;
        updateCvPill();
        return null;
      }
    })();
    return st.cvPromise;
  }

  async function stitchWithOpenCvWorker(shots, opts) {
    const worker = await ensureOpenCvWorker();
    if (!worker) return null;
    const reqId = ++st.cvReqId;
    const payloadShots = [];
    const transfers = [];
    for (const s of shots) {
      const ctx = s.canvas.getContext('2d', { willReadFrequently: true });
      const buf = ctx.getImageData(0, 0, s.w, s.h).data.buffer;
      payloadShots.push({ w: s.w, h: s.h, pan: s.pan, tilt: s.tilt, row: s.row, col: s.col, rgba: buf });
      transfers.push(buf);
    }
    const res = await new Promise((resFn, rejFn) => {
      const tmr = setTimeout(() => {
        if (st.cvPending.delete(reqId)) resetCvWorker('OpenCV stitch timeout (90 s)');
        rejFn(new Error('OpenCV stitch timeout'));
      }, 90000);
      st.cvPending.set(reqId, {
        res: (v) => { clearTimeout(tmr); resFn(v); },
        rej: (e) => { clearTimeout(tmr); rejFn(e); },
      });
      worker.postMessage({ type: 'stitch', reqId, shots: payloadShots, opts }, transfers);
    });
    const outC = document.createElement('canvas'); outC.width = res.w; outC.height = res.h;
    outC.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(res.rgba), res.w, res.h), 0, 0);
    const flatC = document.createElement('canvas'); flatC.width = res.flatW; flatC.height = res.flatH;
    flatC.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(res.flatRgba), res.flatW, res.flatH), 0, 0);
    return {
      canvas: outC, flatCropCanvas: flatC,
      w: res.w, h: res.h, flatW: res.flatW, flatH: res.flatH,
      cropLatTop: res.cropLatTop, cropLatBot: res.cropLatBot,
      alignedPairs: res.alignedPairs, hfovDeg: res.hfovDeg, k1: res.k1,
      panSpanDeg: res.panSpanDeg, basePitchDeg: res.basePitchDeg,
      engine: 'OpenCV WASM 4.3',
    };
  }

  async function stitchSlitWithOpenCvWorker(frames, opts) {
    const worker = await ensureOpenCvWorker();
    if (!worker) return null;
    const reqId = ++st.cvReqId;
    const payload = [];
    const transfers = [];
    for (const f of frames) {
      const buf = f.canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, f.rw, f.h).data.buffer;
      payload.push({ rw: f.rw, h: f.h, fullW: f.fullW, dxAuto: f.dxAuto, pan: f.pan, rgba: buf });
      transfers.push(buf);
    }
    const res = await new Promise((resFn, rejFn) => {
      const tmr = setTimeout(() => {
        if (st.cvPending.delete(reqId)) resetCvWorker('OpenCV slit-scan timeout (90 s)');
        rejFn(new Error('OpenCV slit-scan timeout'));
      }, 90000);
      st.cvPending.set(reqId, {
        res: (v) => { clearTimeout(tmr); resFn(v); },
        rej: (e) => { clearTimeout(tmr); rejFn(e); },
      });
      worker.postMessage({ type: 'slit_stitch', reqId, frames: payload, opts }, transfers);
    });
    const stripC = document.createElement('canvas'); stripC.width = res.stripW; stripC.height = res.stripH;
    stripC.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(res.stripRgba), res.stripW, res.stripH), 0, 0);
    const equiC = slitStripToEqui(stripC, frames[0].fullW, opts.hfovDeg || st.hfovDeg, res.effectiveSpanDeg || opts.panSpanDeg);
    return {
      canvas: equiC, stripCanvas: stripC,
      w: equiC.width, h: equiC.height, stripW: stripC.width, stripH: stripC.height,
      frames: res.frames, avgStripW: res.avgStripW,
      droppedBlur: res.droppedBlur, orbChecks: res.orbChecks, closed360: res.closed360,
      engine: 'OpenCV WASM 4.3',
    };
  }

  // ---- IndexedDB Persistence (0 bytes on camera flash)
  function idbOpen() {
    return new Promise((res, rej) => {
      if (typeof indexedDB === 'undefined') return rej(new Error('no idb'));
      const req = indexedDB.open(IDB_NAME, 1);
      req.onupgradeneeded = () => { if (!req.result.objectStoreNames.contains(IDB_STORE)) req.result.createObjectStore(IDB_STORE); };
      req.onsuccess = () => res(req.result);
      req.onerror = () => rej(req.error);
    });
  }

  async function idbSave(blob, meta, stripBlob, flatBlob) {
    try {
      const db = await idbOpen();
      await new Promise((res, rej) => {
        const tx = db.transaction(IDB_STORE, 'readwrite');
        tx.objectStore(IDB_STORE).put({ blob, meta, stripBlob: stripBlob || null, flatBlob: flatBlob || null }, IDB_KEY);
        tx.oncomplete = res;
        tx.onerror = () => rej(tx.error);
      });
      db.close();
    } catch (_) {}
  }

  async function idbLoad() {
    try {
      const db = await idbOpen();
      const rec = await new Promise((res, rej) => {
        const tx = db.transaction(IDB_STORE, 'readonly');
        const g = tx.objectStore(IDB_STORE).get(IDB_KEY);
        g.onsuccess = () => res(g.result || null);
        g.onerror = () => rej(g.error);
      });
      db.close();
      return rec;
    } catch (_) { return null; }
  }

  async function idbClear() {
    try {
      const db = await idbOpen();
      await new Promise((res, rej) => {
        const tx = db.transaction(IDB_STORE, 'readwrite');
        tx.objectStore(IDB_STORE).delete(IDB_KEY);
        tx.oncomplete = res;
        tx.onerror = () => rej(tx.error);
      });
      db.close();
    } catch (_) {}
  }

  // ---- GPano XMP APP1 JPEG Injector (Google Photos / Street View 360° native support)
  function injectGPanoXmp(jpegBytes, w, h) {
    if (jpegBytes.length < 4 || jpegBytes[0] !== 0xFF || jpegBytes[1] !== 0xD8) return jpegBytes;
    const xmpStr =
      'http://ns.adobe.com/xap/1.0/\0' +
      '<?xpacket begin="\uFEFF" id="W5M0MpCehiHzreSzNTczkc9d"?>' +
      '<x:xmpmeta xmlns:x="adobe:ns:meta/">' +
      '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">' +
      '<rdf:Description rdf:about="" xmlns:GPano="http://ns.google.com/photos/1.0/panorama/" ' +
      'GPano:UsePanoramaViewer="True" ' +
      'GPano:ProjectionType="equirectangular" ' +
      'GPano:FullPanoWidthPixels="' + w + '" ' +
      'GPano:FullPanoHeightPixels="' + h + '" ' +
      'GPano:CroppedAreaImageWidthPixels="' + w + '" ' +
      'GPano:CroppedAreaImageHeightPixels="' + h + '" ' +
      'GPano:CroppedAreaLeftPixels="0" ' +
      'GPano:CroppedAreaTopPixels="0" ' +
      'GPano:CaptureSoftware="open-t23-dual OpenCV WASM 360"/>' +
      '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>';
    const xmpBytes = new TextEncoder().encode(xmpStr);
    const segLen = xmpBytes.length + 2;
    const out = new Uint8Array(2 + 2 + segLen + (jpegBytes.length - 2));
    out[0] = 0xFF; out[1] = 0xD8;
    out[2] = 0xFF; out[3] = 0xE1;
    out[4] = (segLen >> 8) & 0xFF;
    out[5] = segLen & 0xFF;
    out.set(xmpBytes, 6);
    out.set(jpegBytes.subarray(2), 6 + xmpBytes.length);
    return out;
  }

  function canvasToBlob(c, mime, q) {
    return new Promise((res, rej) => {
      c.toBlob(b => b ? res(b) : rej(new Error('toBlob failed')), mime, q);
    });
  }

  // ---- WebGL1 60 FPS Equirectangular Street View Shader
  function initWebGL() {
    const c = $('pano_gl');
    const gl = c.getContext('webgl', { antialias: true, preserveDrawingBuffer: true, powerPreference: 'high-performance' })
            || c.getContext('experimental-webgl', { antialias: true, preserveDrawingBuffer: true });
    if (!gl) return false;

    const vsSrc =
      'attribute vec2 a_pos; varying vec2 v_uv;' +
      'void main(){ v_uv = a_pos * 0.5 + 0.5; gl_Position = vec4(a_pos, 0.0, 1.0); }';
    const fsSrc =
      'precision highp float;' +
      'uniform sampler2D u_tex;' +
      'uniform float u_yaw, u_pitch, u_tanHalf, u_aspect, u_invW;' +
      'uniform float u_camYaw, u_camPitch, u_hasCam;' +
      'varying vec2 v_uv;' +
      'const float PI = 3.14159265359;' +
      'void main(){' +
      '  vec2 ndc = v_uv * 2.0 - 1.0;' +
      '  vec3 r = normalize(vec3(ndc.x * u_aspect * u_tanHalf, ndc.y * u_tanHalf, 1.0));' +
      '  float cp = cos(u_pitch), sp = sin(u_pitch);' +
      '  vec3 rp = vec3(r.x, r.y * cp + r.z * sp, -r.y * sp + r.z * cp);' +
      '  float cy = cos(u_yaw), sy = sin(u_yaw);' +
      '  vec3 d = vec3(rp.x * cy + rp.z * sy, rp.y, -rp.x * sy + rp.z * cy);' +
      '  float lon = atan(d.x, d.z);' +
      '  float lat = asin(clamp(d.y, -1.0, 1.0));' +
      '  float u = fract(lon / (2.0 * PI) + 0.5);' +
      '  float v = clamp(0.5 - lat / PI, 0.001, 0.999);' +
      '  float halfPx = 0.5 * u_invW;' +
      '  vec4 col;' +
      '  if (u_invW > 0.0 && (u > 1.0 - halfPx || u < halfPx)) {' +
      '    float t = (u > 1.0 - halfPx) ? ((u - (1.0 - halfPx)) / u_invW) : (0.5 + u / u_invW);' +
      '    vec4 c0 = texture2D(u_tex, vec2(1.0 - halfPx, v));' +
      '    vec4 c1 = texture2D(u_tex, vec2(halfPx, v));' +
      '    col = mix(c0, c1, clamp(t, 0.0, 1.0));' +
      '  } else {' +
      '    col = texture2D(u_tex, vec2(u, v));' +
      '  }' +
      '  if (u_hasCam > 0.5) {' +
      '    vec3 camD = vec3(cos(u_camPitch)*sin(u_camYaw), sin(u_camPitch), cos(u_camPitch)*cos(u_camYaw));' +
      '    float ang = acos(clamp(dot(d, camD), -1.0, 1.0));' +
      '    float ring = smoothstep(0.022, 0.017, abs(ang - 0.036));' +
      '    float dotC = smoothstep(0.012, 0.007, ang);' +
      '    vec3 marker = vec3(0.0, 0.88, 0.86);' +
      '    col.rgb = mix(col.rgb, marker, clamp(ring * 0.85 + dotC * 0.95, 0.0, 1.0));' +
      '  }' +
      '  gl_FragColor = vec4(col.rgb, 1.0);' +
      '}';

    function compile(type, src) {
      const sh = gl.createShader(type);
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS)) { gl.deleteShader(sh); return null; }
      return sh;
    }
    const vs = compile(gl.VERTEX_SHADER, vsSrc);
    const fs = compile(gl.FRAGMENT_SHADER, fsSrc);
    if (!vs || !fs) { if (vs) gl.deleteShader(vs); if (fs) gl.deleteShader(fs); return false; }
    const prog = gl.createProgram();
    gl.attachShader(prog, vs); gl.attachShader(prog, fs);
    gl.linkProgram(prog);
    gl.deleteShader(vs); gl.deleteShader(fs);
    if (!gl.getProgramParameter(prog, gl.LINK_STATUS)) { gl.deleteProgram(prog); return false; }

    const buf = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buf);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1,-1, 1,-1, -1,1, -1,1, 1,-1, 1,1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(prog, 'a_pos');
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);

    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

    st.gl = gl; st.glProg = prog; st.glTex = tex;
    st.glUni = {
      tex: gl.getUniformLocation(prog, 'u_tex'),
      yaw: gl.getUniformLocation(prog, 'u_yaw'),
      pitch: gl.getUniformLocation(prog, 'u_pitch'),
      tanHalf: gl.getUniformLocation(prog, 'u_tanHalf'),
      aspect: gl.getUniformLocation(prog, 'u_aspect'),
      invW: gl.getUniformLocation(prog, 'u_invW'),
      camYaw: gl.getUniformLocation(prog, 'u_camYaw'),
      camPitch: gl.getUniformLocation(prog, 'u_camPitch'),
      hasCam: gl.getUniformLocation(prog, 'u_hasCam'),
    };
    return true;
  }

  function uploadTexture() {
    if (!st.gl || !st.equiCanvas) return;
    const gl = st.gl;
    gl.bindTexture(gl.TEXTURE_2D, st.glTex);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, st.equiCanvas);
    st.texDirty = false;
  }

  function syncCanvasSize(c) {
    const stage = $('pano_stage');
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(320, Math.round(stage.clientWidth * dpr));
    const h = Math.max(200, Math.round(stage.clientHeight * dpr));
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; return true; }
    return false;
  }

  function camAnglesDeg() {
    const sgn = st.mount === 'ceiling' ? -1 : 1;
    return {
      yaw: sgn * st.camPan * (st.panSpanDeg * 0.5),
      pitch: clamp(sgn * (st.tiltZeroPitchDeg + st.camTilt * (st.tiltSpanDeg * 0.5)), -84, 84),
    };
  }

  // ---- Canvas2D Spherical Fallback Renderer
  let _s2dSrc = null, _s2dW = 0, _s2dH = 0;
  function refresh2dSrc() {
    if (!st.equiCanvas) { _s2dSrc = null; return; }
    const ctx = st.equiCanvas.getContext('2d', { willReadFrequently: true });
    _s2dW = st.equiCanvas.width; _s2dH = st.equiCanvas.height;
    _s2dSrc = ctx.getImageData(0, 0, _s2dW, _s2dH).data;
  }

  function renderSphere2D() {
    const c = $('pano_2d');
    const stage = $('pano_stage');
    const w = Math.min(720, Math.max(320, Math.round(stage.clientWidth || 640)));
    const h = Math.min(450, Math.max(200, Math.round(stage.clientHeight || 400)));
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    const ctx = c.getContext('2d');
    if (!_s2dSrc) refresh2dSrc();
    if (!_s2dSrc) return;
    const img = ctx.createImageData(w, h);
    const dst = img.data, src = _s2dSrc, sw = _s2dW, sh = _s2dH;
    const aspect = w / h, tanH = Math.tan(st.fov * 0.5 * DEG);
    const cy = Math.cos(st.yaw * DEG), sy = Math.sin(st.yaw * DEG);
    const cp = Math.cos(st.pitch * DEG), sp = Math.sin(st.pitch * DEG);
    const inv2Pi = 1 / (2 * Math.PI), invPi = 1 / Math.PI;
    for (let y = 0; y < h; y++) {
      const ny = (1 - 2 * (y + 0.5) / h) * tanH;
      for (let x = 0; x < w; x++) {
        const nx = (2 * (x + 0.5) / w - 1) * aspect * tanH;
        const invL = 1 / Math.hypot(nx, ny, 1);
        const rx = nx * invL, ry = ny * invL, rz = invL;
        const rpy = ry * cp + rz * sp, rpz = -ry * sp + rz * cp;
        const dx = rx * cy + rpz * sy, dy = rpy, dz = -rx * sy + rpz * cy;
        const lon = Math.atan2(dx, dz), lat = Math.asin(clamp(dy, -1, 1));
        let u = ((lon * inv2Pi + 0.5) * sw) % sw; if (u < 0) u += sw;
        const v = clamp((0.5 - lat * invPi) * (sh - 1), 0, sh - 1);
        const si = (((v | 0) * sw) + (u | 0)) << 2;
        const di = (y * w + x) << 2;
        dst[di] = src[si]; dst[di + 1] = src[si + 1]; dst[di + 2] = src[si + 2]; dst[di + 3] = 255;
      }
    }
    ctx.putImageData(img, 0, 0);
  }

  function activeFlatCanvas() {
    if (st.isSlit && st.stripCanvas) return st.stripCanvas;
    if (swOn('pano_crop') && st.flatCropCanvas) return st.flatCropCanvas;
    return st.equiCanvas;
  }

  // ---- Flat Room Panorama Renderer (supports Slit-Scan Strips, Auto-Cropped Flat, and Full 2:1 Equirectangular)
  function renderFlat() {
    const c = $('pano_2d');
    syncCanvasSize(c);
    const ctx = c.getContext('2d');
    ctx.fillStyle = '#0b0d13';
    ctx.fillRect(0, 0, c.width, c.height);
    const srcC = activeFlatCanvas();
    if (!srcC) return;
    const sw = srcC.width, sh = srcC.height;
    const wideStrip = (sw / Math.max(1, sh)) > 2.3;
    const fitScale = Math.min(c.width / sw, c.height / sh);
    const zoom = wideStrip ? clamp(st.flatZoom, 1, Math.max(1.5, (c.height / sh) / Math.max(1e-4, fitScale) * 1.4)) : 1;
    const scale = fitScale * zoom;
    const dw = Math.round(sw * scale), dh = Math.round(sh * scale);
    let ox, oy;
    if (dw <= c.width) {
      ox = Math.round((c.width - dw) * 0.5);
    } else {
      ox = -Math.round(clamp(st.flatPanX, 0, 1) * (dw - c.width));
    }
    oy = Math.round((c.height - dh) * 0.5);
    ctx.drawImage(srcC, ox, oy, dw, dh);
    if (st.camKnown) {
      const ca = camAnglesDeg();
      let mx, my;
      if (st.isSlit && st.stripCanvas) {
        const u = clamp((wrapDeg(ca.yaw) / Math.max(30, st.panSpanDeg)) + 0.5, 0, 1);
        mx = ox + u * dw; my = oy + dh * 0.5;
        ctx.strokeStyle = 'rgba(0,224,220,0.85)'; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(mx, oy); ctx.lineTo(mx, oy + dh); ctx.stroke();
      } else {
        mx = ox + ((wrapDeg(ca.yaw) / 360) + 0.5) * dw;
        const isCropped = !!(swOn('pano_crop') && st.flatCropCanvas && srcC === st.flatCropCanvas);
        const topLat = isCropped ? st.cropLatTop : 90;
        const botLat = isCropped ? st.cropLatBot : -90;
        const vNorm = (topLat - ca.pitch) / Math.max(1, topLat - botLat);
        my = oy + clamp(vNorm, 0.04, 0.96) * dh;
      }
      ctx.strokeStyle = '#00E0DC'; ctx.lineWidth = 2.5;
      ctx.beginPath(); ctx.arc(mx, my, 10, 0, Math.PI * 2); ctx.stroke();
      ctx.fillStyle = '#00E0DC';
      ctx.beginPath(); ctx.arc(mx, my, 3.5, 0, Math.PI * 2); ctx.fill();
    }
    if (dw > c.width + 2) {
      const barW = Math.max(36, Math.round((c.width / dw) * (c.width - 32)));
      const barX = 16 + Math.round(clamp(st.flatPanX, 0, 1) * (c.width - 32 - barW));
      const barY = c.height - 10;
      ctx.fillStyle = 'rgba(255,255,255,0.18)'; ctx.fillRect(16, barY, c.width - 32, 4);
      ctx.fillStyle = 'rgba(0,199,190,0.88)'; ctx.fillRect(barX, barY, barW, 4);
    }
    c._flatRect = {
      ox, oy, dw, dh, isSlit: !!(st.isSlit && st.stripCanvas), wideStrip,
      isCropped: !!(!st.isSlit && swOn('pano_crop') && st.flatCropCanvas && srcC === st.flatCropCanvas),
    };
  }

  // ---- Compass Heading & Mini-Radar HUD
  function dirLabel(deg) {
    const d = ((deg % 360) + 360) % 360;
    const names = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
    return names[Math.round(d / 45) % 8] + ' ' + Math.round(d) + '°';
  }

  function renderHud() {
    const yawDisp = ((st.yaw % 360) + 360) % 360;
    $('pano_compass').textContent = dirLabel(yawDisp) + ' · Tilt ' + (st.pitch >= 0 ? '+' : '') + Math.round(st.pitch) + '° · FOV ' + Math.round(st.fov) + '°';
    const rc = $('pano_radar');
    const ctx = rc.getContext('2d');
    const w = rc.width, h = rc.height, cx = w * 0.5, cy = h * 0.5, r = w * 0.42;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = 'rgba(255,255,255,0.22)'; ctx.lineWidth = 1.5;
    ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.stroke();
    const halfSpan = Math.min(Math.PI, (st.panSpanDeg * 0.5 + st.hfovDeg * 0.5) * DEG);
    ctx.strokeStyle = 'rgba(0,199,190,0.5)'; ctx.lineWidth = 3;
    ctx.beginPath(); ctx.arc(cx, cy, r - 3, -Math.PI * 0.5 - halfSpan, -Math.PI * 0.5 + halfSpan); ctx.stroke();
    const vAng = (st.yaw - 90) * DEG, fovHalf = (st.fov * 0.65) * DEG;
    ctx.fillStyle = 'rgba(255,255,255,0.28)';
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.arc(cx, cy, r - 2, vAng - fovHalf, vAng + fovHalf); ctx.closePath(); ctx.fill();
    ctx.strokeStyle = '#FFFFFF'; ctx.lineWidth = 1.6;
    ctx.beginPath(); ctx.moveTo(cx, cy); ctx.lineTo(cx + Math.cos(vAng) * (r - 2), cy + Math.sin(vAng) * (r - 2)); ctx.stroke();
    if (st.camKnown) {
      const ca = camAnglesDeg(), cAng = (ca.yaw - 90) * DEG;
      ctx.fillStyle = '#00E0DC';
      ctx.beginPath(); ctx.arc(cx + Math.cos(cAng) * (r - 8), cy + Math.sin(cAng) * (r - 8), 3.8, 0, Math.PI * 2); ctx.fill();
    }
    ctx.fillStyle = '#fff';
    ctx.beginPath(); ctx.arc(cx, cy, 2.2, 0, Math.PI * 2); ctx.fill();
  }

  function renderFrame() {
    if (!st.hasPano || (!st.equiCanvas && !st.stripCanvas)) { renderHud(); return; }
    const useGl = st.mode === 'sphere' && !!st.gl && !!st.equiCanvas;
    $('pano_gl').hidden = !useGl;
    $('pano_2d').hidden = useGl;
    $('pano_reticle').hidden = st.mode !== 'sphere';
    $('pano_engine').textContent = st.mode === 'flat' ? (st.isSlit ? 'Slit-Scan Strip' : 'Flat Panorama') : (useGl ? 'WebGL 360°' : 'Canvas 360°');

    if (st.mode === 'flat' || !st.equiCanvas) {
      renderFlat();
    } else if (useGl) {
      const c = $('pano_gl');
      syncCanvasSize(c);
      if (st.texDirty) uploadTexture();
      const gl = st.gl;
      gl.viewport(0, 0, c.width, c.height);
      gl.useProgram(st.glProg);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, st.glTex);
      gl.uniform1i(st.glUni.tex, 0);
      gl.uniform1f(st.glUni.yaw, st.yaw * DEG);
      gl.uniform1f(st.glUni.pitch, st.pitch * DEG);
      gl.uniform1f(st.glUni.tanHalf, Math.tan(st.fov * 0.5 * DEG));
      gl.uniform1f(st.glUni.aspect, c.width / c.height);
      gl.uniform1f(st.glUni.invW, st.equiCanvas && st.equiCanvas.width ? (1.0 / st.equiCanvas.width) : 0.0);
      const ca = camAnglesDeg();
      gl.uniform1f(st.glUni.camYaw, ca.yaw * DEG);
      gl.uniform1f(st.glUni.camPitch, ca.pitch * DEG);
      gl.uniform1f(st.glUni.hasCam, st.camKnown ? 1.0 : 0.0);
      gl.drawArrays(gl.TRIANGLES, 0, 6);
    } else {
      renderSphere2D();
    }
    renderHud();
    st.dirty = false;
  }

  function tickLoop() {
    st.rafId = 0;
    if (curView !== 'pano') return;
    if (st.hasPano && st.mode === 'sphere') {
      if (st.spin && !st.dragging) { st.yaw = wrapDeg(st.yaw + 0.16); st.dirty = true; }
      if (!st.dragging && (Math.abs(st.velYaw) > 0.01 || Math.abs(st.velPitch) > 0.01)) {
        st.yaw = wrapDeg(st.yaw + st.velYaw);
        st.pitch = clamp(st.pitch + st.velPitch, -82, 82);
        st.velYaw *= 0.90; st.velPitch *= 0.90;
        if (Math.abs(st.velYaw) < 0.01) st.velYaw = 0;
        if (Math.abs(st.velPitch) < 0.01) st.velPitch = 0;
        st.dirty = true;
      }
    }
    if (st.dirty) renderFrame();
    if (st.spin || st.dragging || Math.abs(st.velYaw) > 0.01 || Math.abs(st.velPitch) > 0.01) {
      st.rafId = requestAnimationFrame(tickLoop);
    }
  }

  function wake() {
    st.dirty = true;
    if (!st.rafId && curView === 'pano') st.rafId = requestAnimationFrame(tickLoop);
  }

  // ---- Screen-to-World Raycast for Double-Click Teleport ("Aim Camera Here")
  function screenToAngles(clientX, clientY) {
    const stage = $('pano_stage');
    const r = stage.getBoundingClientRect();
    const nx = (clientX - r.left) / Math.max(1, r.width);
    const ny = (clientY - r.top) / Math.max(1, r.height);
    if (st.mode === 'flat') {
      const c = $('pano_2d');
      const fr = c._flatRect;
      if (fr && c.width && c.height) {
        const px = nx * c.width, py = ny * c.height;
        const u = clamp((px - fr.ox) / Math.max(1, fr.dw), 0, 1);
        const v = clamp((py - fr.oy) / Math.max(1, fr.dh), 0, 1);
        if (fr.isSlit) {
          const vfov = 2 * Math.atan(Math.tan(st.hfovDeg * 0.5 * DEG) * (9 / 16)) * RAD;
          return { yaw: (u - 0.5) * st.panSpanDeg, pitch: (0.5 - v) * vfov };
        }
        if (fr.isCropped) {
          return { yaw: (u - 0.5) * 360, pitch: st.cropLatTop - v * (st.cropLatTop - st.cropLatBot) };
        }
        return { yaw: (u - 0.5) * 360, pitch: (0.5 - v) * 180 };
      }
      return { yaw: (nx - 0.5) * 360, pitch: (0.5 - ny) * 180 };
    }
    const aspect = r.width / Math.max(1, r.height);
    const tanH = Math.tan(st.fov * 0.5 * DEG);
    const sx = (nx * 2 - 1) * aspect * tanH;
    const sy = (1 - ny * 2) * tanH;
    const invL = 1 / Math.hypot(sx, sy, 1);
    const rx = sx * invL, ry = sy * invL, rz = invL;
    const cp = Math.cos(st.pitch * DEG), sp = Math.sin(st.pitch * DEG);
    const rpy = ry * cp + rz * sp, rpz = -ry * sp + rz * cp;
    const cy = Math.cos(st.yaw * DEG), syw = Math.sin(st.yaw * DEG);
    const dx = rx * cy + rpz * syw, dy = rpy, dz = -rx * syw + rpz * cy;
    return { yaw: Math.atan2(dx, dz) * RAD, pitch: Math.asin(clamp(dy, -1, 1)) * RAD };
  }

  async function aimCameraTo(yawDeg, pitchDeg) {
    if (st.scanning) { toast('Finish or stop the room scan first'); return; }
    const sgn = st.mount === 'ceiling' ? -1 : 1;
    const pNorm = clamp((sgn * wrapDeg(yawDeg)) / (st.panSpanDeg * 0.5), -1, 1);
    const tNorm = clamp((sgn * pitchDeg - st.tiltZeroPitchDeg) / (st.tiltSpanDeg * 0.5), -1, 1);
    const ret = $('pano_reticle');
    ret.classList.add('pulse');
    setTimeout(() => ret.classList.remove('pulse'), 320);
    const r = await post('/api/ptz', { move: 'abs', pan: pNorm.toFixed(3), tilt: tNorm.toFixed(3), speed: '0.8' });
    if (r.ok) {
      st.camPan = pNorm; st.camTilt = tNorm; st.camKnown = true;
      toast('Aiming camera → Pan ' + Math.round(yawDeg) + '°, Tilt ' + Math.round(pitchDeg) + '°');
      sayPano('Camera moving to Pan ' + Math.round(yawDeg) + '°, Tilt ' + Math.round(pitchDeg) + '° (normalized ' + pNorm.toFixed(2) + ', ' + tNorm.toFixed(2) + ')');
      wake();
    } else {
      sayPano(r.error || 'Could not move camera', true);
    }
  }

  // ---- Built-In Offline Pure-JS Stitcher (Fast Live Preview + High-Quality Offline Fallback)
  function boxBlurSeparable(srcRGBA, w, h, rad) {
    const tmp = new Float32Array(w * h * 3);
    const out = new Float32Array(w * h * 3);
    const win = rad * 2 + 1;
    for (let y = 0; y < h; y++) {
      let rS = 0, gS = 0, bS = 0;
      const row = y * w;
      for (let k = -rad; k <= rad; k++) {
        const i = (row + clamp(k, 0, w - 1)) << 2;
        rS += srcRGBA[i]; gS += srcRGBA[i + 1]; bS += srcRGBA[i + 2];
      }
      for (let x = 0; x < w; x++) {
        const ti = (row + x) * 3;
        tmp[ti] = rS / win; tmp[ti + 1] = gS / win; tmp[ti + 2] = bS / win;
        const ia = (row + clamp(x + rad + 1, 0, w - 1)) << 2;
        const is = (row + clamp(x - rad, 0, w - 1)) << 2;
        rS += srcRGBA[ia] - srcRGBA[is]; gS += srcRGBA[ia + 1] - srcRGBA[is + 1]; bS += srcRGBA[ia + 2] - srcRGBA[is + 2];
      }
    }
    for (let x = 0; x < w; x++) {
      let rS = 0, gS = 0, bS = 0;
      for (let k = -rad; k <= rad; k++) {
        const ti = (clamp(k, 0, h - 1) * w + x) * 3;
        rS += tmp[ti]; gS += tmp[ti + 1]; bS += tmp[ti + 2];
      }
      for (let y = 0; y < h; y++) {
        const oi = (y * w + x) * 3;
        out[oi] = rS / win; out[oi + 1] = gS / win; out[oi + 2] = bS / win;
        const ia = (clamp(y + rad + 1, 0, h - 1) * w + x) * 3;
        const is = (clamp(y - rad, 0, h - 1) * w + x) * 3;
        rS += tmp[ia] - tmp[is]; gS += tmp[ia + 1] - tmp[is + 1]; bS += tmp[ia + 2] - tmp[is + 2];
      }
    }
    return out;
  }

  function makeBasis(yawDeg, pitchDeg) {
    const y = yawDeg * DEG, p = pitchDeg * DEG;
    const cy = Math.cos(y), sy = Math.sin(y), cp = Math.cos(p), sp = Math.sin(p);
    return {
      fx: cp * sy, fy: sp, fz: cp * cy,
      rx: cy,      ry: 0,  rz: -sy,
      ux: -sp * sy, uy: cp, uz: -sp * cy,
    };
  }

  function sampleLuma(gray, w, h, px, py, osdCut) {
    if (px < 1 || py < 1 || px >= w - 2 || py >= h - osdCut - 1) return -1;
    const x0 = px | 0, y0 = py | 0, fx = px - x0, fy = py - y0;
    const i00 = y0 * w + x0;
    const top = gray[i00] + (gray[i00 + 1] - gray[i00]) * fx;
    const bot = gray[i00 + w] + (gray[i00 + w + 1] - gray[i00 + w]) * fx;
    return top + (bot - top) * fy;
  }

  function buildThumbLuma(shot) {
    const tw = 160, th = Math.max(64, Math.round(160 * shot.h / Math.max(1, shot.w)));
    const tc = document.createElement('canvas'); tc.width = tw; tc.height = th;
    const tctx = tc.getContext('2d', { willReadFrequently: true });
    tctx.drawImage(shot.canvas, 0, 0, tw, th);
    const d = tctx.getImageData(0, 0, tw, th).data;
    const g = new Float32Array(tw * th);
    const rgb = new Uint8ClampedArray(d);
    for (let i = 0, j = 0; i < g.length; i++, j += 4) g[i] = 0.299 * d[j] + 0.587 * d[j + 1] + 0.114 * d[j + 2];
    return { tw, th, g, rgb, osdCut: Math.max(6, Math.round(th * 0.08)) };
  }

  function matchPairSpherical(sa, sb, yawA, pitchA, yawB, pitchB, hfovDeg, k1) {
    const fA = (sa.tw * 0.5) / Math.tan(hfovDeg * 0.5 * DEG);
    const fB = (sb.tw * 0.5) / Math.tan(hfovDeg * 0.5 * DEG);
    const r2Max = k1 < -0.05 ? Math.min(0.90, 0.27 / (-k1)) : 1.40;
    const bA = makeBasis(yawA, pitchA);
    const midY = wrapDeg(yawA + wrapDeg(yawB - yawA) * 0.5);
    const midP = (pitchA + pitchB) * 0.5;
    const halfW = 14, halfH = 12;
    const rays = [], valsA = [];
    for (let gy = -5; gy <= 5; gy++) {
      const lat = clamp(midP + (gy / 5) * halfH, -80, 80) * DEG;
      const cl = Math.cos(lat), sl = Math.sin(lat);
      for (let gx = -6; gx <= 6; gx++) {
        const lon = wrapDeg(midY + (gx / 6) * halfW) * DEG;
        const dx = cl * Math.sin(lon), dy = sl, dz = cl * Math.cos(lon);
        const cz = dx * bA.fx + dy * bA.fy + dz * bA.fz;
        if (cz <= 0.18) continue;
        const xu = (dx * bA.rx + dy * bA.ry + dz * bA.rz) / cz;
        const yu = -(dx * bA.ux + dy * bA.uy + dz * bA.uz) / cz;
        const r2 = xu * xu + yu * yu;
        if (r2 >= r2Max) continue;
        const ds = 1 + k1 * r2;
        const px = sa.tw * 0.5 + fA * xu * ds;
        const py = sa.th * 0.5 + fA * yu * ds;
        const vA = sampleLuma(sa.g, sa.tw, sa.th, px, py, sa.osdCut);
        if (vA >= 0) { rays.push(dx, dy, dz); valsA.push(vA); }
      }
    }
    if (valsA.length < 24) return { ok: false, dy: 0, dp: 0, score: 0, ratio: [1, 1, 1] };

    function evalShift(dY, dP) {
      const bB = makeBasis(yawB + dY, pitchB + dP);
      let n = 0, sA = 0, sB = 0;
      const tmpA = [], tmpB = [];
      for (let k = 0, r = 0; k < valsA.length; k++, r += 3) {
        const dx = rays[r], dy = rays[r + 1], dz = rays[r + 2];
        const cz = dx * bB.fx + dy * bB.fy + dz * bB.fz;
        if (cz <= 0.18) continue;
        const xu = (dx * bB.rx + dy * bB.ry + dz * bB.rz) / cz;
        const yu = -(dx * bB.ux + dy * bB.uy + dz * bB.uz) / cz;
        const r2 = xu * xu + yu * yu;
        if (r2 >= r2Max) continue;
        const ds = 1 + k1 * r2;
        const px = sb.tw * 0.5 + fB * xu * ds;
        const py = sb.th * 0.5 + fB * yu * ds;
        const vB = sampleLuma(sb.g, sb.tw, sb.th, px, py, sb.osdCut);
        if (vB >= 0) { const vA = valsA[k]; tmpA.push(vA); tmpB.push(vB); sA += vA; sB += vB; n++; }
      }
      if (n < 20) return -1;
      const mA = sA / n, mB = sB / n;
      let num = 0, dA = 0, dB = 0;
      for (let i = 0; i < n; i++) { const a = tmpA[i] - mA, b = tmpB[i] - mB; num += a * b; dA += a * a; dB += b * b; }
      if (dA < 100 || dB < 100) return -1;
      return num / Math.sqrt(dA * dB);
    }

    let bestS = -1, bestY = 0, bestP = 0;
    for (let dp = -3; dp <= 3; dp += 0.75) {
      for (let dy = -6; dy <= 6; dy += 0.75) {
        const sc = evalShift(dy, dp);
        if (sc > bestS) { bestS = sc; bestY = dy; bestP = dp; }
      }
    }
    if (bestS > 0.35) {
      const cy0 = bestY, cp0 = bestP;
      for (let dp = cp0 - 0.6; dp <= cp0 + 0.61; dp += 0.2) {
        for (let dy = cy0 - 0.6; dy <= cy0 + 0.61; dy += 0.2) {
          const sc = evalShift(dy, dp);
          if (sc > bestS) { bestS = sc; bestY = dy; bestP = dp; }
        }
      }
    }
    const bB = makeBasis(yawB + (bestS >= 0.45 ? bestY : 0), pitchB + (bestS >= 0.45 ? bestP : 0));
    let rA = 0, gA = 0, blA = 0, rB = 0, gB = 0, blB = 0, cnt = 0;
    for (let k = 0, r = 0; k < valsA.length; k++, r += 3) {
      const dx = rays[r], dy = rays[r + 1], dz = rays[r + 2];
      const czA = dx * bA.fx + dy * bA.fy + dz * bA.fz;
      const czB = dx * bB.fx + dy * bB.fy + dz * bB.fz;
      if (czA <= 0.18 || czB <= 0.18) continue;
      const xuA = (dx * bA.rx + dy * bA.ry + dz * bA.rz) / czA, yuA = -(dx * bA.ux + dy * bA.uy + dz * bA.uz) / czA;
      const xuB = (dx * bB.rx + dy * bB.ry + dz * bB.rz) / czB, yuB = -(dx * bB.ux + dy * bB.uy + dz * bB.uz) / czB;
      const r2A = xuA * xuA + yuA * yuA, r2B = xuB * xuB + yuB * yuB;
      if (r2A >= r2Max || r2B >= r2Max) continue;
      const pxA = (sa.tw * 0.5 + fA * xuA * (1 + k1 * r2A)) | 0;
      const pyA = (sa.th * 0.5 + fA * yuA * (1 + k1 * r2A)) | 0;
      const pxB = (sb.tw * 0.5 + fB * xuB * (1 + k1 * r2B)) | 0;
      const pyB = (sb.th * 0.5 + fB * yuB * (1 + k1 * r2B)) | 0;
      if (pxA < 1 || pyA < 1 || pxA >= sa.tw - 1 || pyA >= sa.th - sa.osdCut) continue;
      if (pxB < 1 || pyB < 1 || pxB >= sb.tw - 1 || pyB >= sb.th - sb.osdCut) continue;
      const iA = (pyA * sa.tw + pxA) << 2, iB = (pyB * sb.tw + pxB) << 2;
      if (Math.max(sa.rgb[iA], sa.rgb[iA + 1], sa.rgb[iA + 2], sb.rgb[iB], sb.rgb[iB + 1], sb.rgb[iB + 2]) >= 242) continue;
      rA += sa.rgb[iA]; gA += sa.rgb[iA + 1]; blA += sa.rgb[iA + 2];
      rB += sb.rgb[iB]; gB += sb.rgb[iB + 1]; blB += sb.rgb[iB + 2];
      cnt++;
    }
    const ratio = cnt >= 14 ? [
      clamp((rA + 8) / (rB + 8), 0.65, 1.52),
      clamp((gA + 8) / (gB + 8), 0.65, 1.52),
      clamp((blA + 8) / (blB + 8), 0.65, 1.52),
    ] : [1, 1, 1];
    return { ok: bestS >= 0.45, dy: bestY, dp: bestP, score: bestS, ratio };
  }

  function stitchShotsJS(shots, opts) {
    const N = shots.length;
    if (!N) return null;
    const preview = !!opts.preview;
    const doAlign = !preview && !!opts.align && N >= 2;
    const doExpo = !!opts.expo && N >= 2;
    const doMulti = !preview && !!opts.multiband;
    const sgn = opts.mount === 'ceiling' ? -1 : 1;
    let hfov = opts.hfovDeg;
    const k1 = typeof opts.k1 === 'number' ? opts.k1 : st.k1;
    const r2Max = k1 < -0.05 ? Math.min(0.90, 0.27 / (-k1)) : 1.40;

    const poses = shots.map(s => ({
      yaw: sgn * s.pan * (st.panSpanDeg * 0.5),
      pitch: clamp(sgn * (st.tiltZeroPitchDeg + s.tilt * (st.tiltSpanDeg * 0.5)), -84, 84),
      gain: [1, 1, 1],
    }));
    let alignedPairs = 0;

    if (doAlign || doExpo) {
      const thumbs = shots.map(buildThumbLuma);
      const evalAllPairs = (curFov) => {
        const list = [];
        let okN = 0;
        for (let i = 0; i < N; i++) {
          for (let j = i + 1; j < N; j++) {
            const rawDY = wrapDeg(poses[j].yaw - poses[i].yaw);
            const dY = Math.abs(rawDY), dP = Math.abs(poses[j].pitch - poses[i].pitch);
            if (dY < curFov * 0.85 && dP < curFov * 0.55 && (dY > 8 || dP > 8)) {
              const m = matchPairSpherical(thumbs[i], thumbs[j], poses[i].yaw, poses[i].pitch, poses[j].yaw, poses[j].pitch, curFov, k1);
              list.push({ i, j, m, rawDY, dY, dP });
              if (m.ok) okN++;
            }
          }
        }
        return { edges: list, okN };
      };
      let { edges, okN } = evalAllPairs(hfov);
      if (doAlign && opts.autoFov && okN >= 2) {
        const ratios = [];
        for (const e of edges) {
          if (e.m.ok && e.m.score >= 0.55 && e.dP < 6 && e.dY >= 20) {
            const signedShift = (e.rawDY >= 0 ? 1 : -1) * e.m.dy;
            const r = (e.dY + signedShift) / e.dY;
            if (r > 0.72 && r < 1.35) ratios.push(r);
          }
        }
        if (ratios.length >= 2) {
          ratios.sort((a, b) => a - b);
          const estFov = Math.round(clamp(hfov * ratios[ratios.length >> 1], 52, 108));
          if (Math.abs(estFov - hfov) >= 2) { hfov = estFov; ({ edges, okN } = evalAllPairs(hfov)); }
        }
      }
      alignedPairs = okN;
      if (doAlign && alignedPairs > 0) {
        let anchor = 0, bestDist = 1e9;
        for (let i = 0; i < N; i++) {
          const d = Math.abs(poses[i].yaw) + Math.abs(poses[i].pitch);
          if (d < bestDist) { bestDist = d; anchor = i; }
        }
        const offY = new Float64Array(N), offP = new Float64Array(N);
        for (let it = 0; it < 16; it++) {
          const accY = new Float64Array(N), accP = new Float64Array(N), deg = new Float64Array(N);
          for (const e of edges) {
            if (!e.m.ok) continue;
            const w = Math.max(0.2, e.m.score);
            const errY = (offY[e.j] - offY[e.i]) - e.m.dy;
            const errP = (offP[e.j] - offP[e.i]) - e.m.dp;
            accY[e.i] += w * errY; accY[e.j] -= w * errY;
            accP[e.i] += w * errP; accP[e.j] -= w * errP;
            deg[e.i] += w; deg[e.j] += w;
          }
          for (let i = 0; i < N; i++) {
            if (i === anchor || deg[i] === 0) continue;
            offY[i] = clamp(offY[i] + 0.35 * (accY[i] / (deg[i] + 0.3)), -7, 7);
            offP[i] = clamp(offP[i] + 0.35 * (accP[i] / (deg[i] + 0.3)), -5, 5);
          }
        }
        for (let i = 0; i < N; i++) { poses[i].yaw = wrapDeg(poses[i].yaw + offY[i]); poses[i].pitch = clamp(poses[i].pitch + offP[i], -85, 85); }
      }
      if (doExpo && edges.length > 0) {
        const logG = [new Float64Array(N), new Float64Array(N), new Float64Array(N)];
        for (let ch = 0; ch < 3; ch++) {
          for (let it = 0; it < 16; it++) {
            const acc = new Float64Array(N), cnt = new Float64Array(N);
            for (const e of edges) {
              const lr = Math.log(e.m.ratio[ch]);
              acc[e.j] += logG[ch][e.i] + lr; cnt[e.j] += 1;
              acc[e.i] += logG[ch][e.j] - lr; cnt[e.i] += 1;
            }
            let sum = 0;
            for (let i = 0; i < N; i++) { if (cnt[i] > 0) logG[ch][i] = (acc[i] / (cnt[i] + 0.2)) * 0.94; sum += logG[ch][i]; }
            const avg = sum / N;
            for (let i = 0; i < N; i++) logG[ch][i] = clamp(logG[ch][i] - avg, -0.45, 0.45);
          }
          for (let i = 0; i < N; i++) poses[i].gain[ch] = Math.exp(logG[ch][i]);
        }
      }
    }

    const maxShotW = Math.max(...shots.map(s => s.w));
    const EW = preview ? 1024 : (maxShotW >= 900 ? 2560 : 2048);
    const EH = EW >> 1;
    const NP = EW * EH;
    const sumRL = new Float32Array(NP), sumGL = new Float32Array(NP), sumBL = new Float32Array(NP), sumWL = new Float32Array(NP);
    // Sharp Voronoi-like high-frequency winner-take-all eliminates double-vision ghosting even offline!
    const bestHiW = doMulti ? new Float32Array(NP) : null;
    const hiR = doMulti ? new Float32Array(NP) : null;
    const hiG = doMulti ? new Float32Array(NP) : null;
    const hiB = doMulti ? new Float32Array(NP) : null;

    const cosLon = new Float32Array(EW), sinLon = new Float32Array(EW);
    for (let u = 0; u < EW; u++) { const lon = ((u + 0.5) / EW - 0.5) * 2 * Math.PI; cosLon[u] = Math.cos(lon); sinLon[u] = Math.sin(lon); }
    const cosLat = new Float32Array(EH), sinLat = new Float32Array(EH);
    for (let v = 0; v < EH; v++) { const lat = (0.5 - (v + 0.5) / EH) * Math.PI; cosLat[v] = Math.cos(lat); sinLat[v] = Math.sin(lat); }

    for (let k = 0; k < N; k++) {
      const shot = shots[k], iw = shot.w, ih = shot.h;
      const osdCut = Math.max(12, Math.round(ih * 0.08));
      const sRGBA = shot.canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, iw, ih).data;
      const low = doMulti ? boxBlurSeparable(sRGBA, iw, ih, Math.max(8, Math.round(iw / 32))) : null;
      const b = makeBasis(poses[k].yaw, poses[k].pitch);
      const gR = poses[k].gain[0], gG = poses[k].gain[1], gB = poses[k].gain[2];
      const f = (iw * 0.5) / Math.tan(hfov * 0.5 * DEG);
      const halfW = iw * 0.5, halfH = ih * 0.5, effH = Math.max(1, ih - osdCut);

      let latMin = Math.PI * 0.5, latMax = -Math.PI * 0.5, maxLonOff = 0;
      const cenLon = poses[k].yaw * DEG;
      const pts = [[-halfW,-halfH],[0,-halfH],[halfW,-halfH],[halfW,0],[halfW,halfH],[0,halfH],[-halfW,halfH],[-halfW,0]];
      for (const [px0, py0] of pts) {
        let xu = px0 / f, yu = py0 / f;
        for (let it = 0; it < 4; it++) { const s = 1 + k1 * (xu * xu + yu * yu); if (Math.abs(s) < 0.25) break; xu = (px0 / f) / s; yu = (py0 / f) / s; }
        const dx = b.fx + xu * b.rx - yu * b.ux;
        const dy = b.fy + xu * b.ry - yu * b.uy;
        const dz = b.fz + xu * b.rz - yu * b.uz;
        const invL = 1 / Math.hypot(dx, dy, dz);
        const lat = Math.asin(clamp(dy * invL, -1, 1));
        if (lat < latMin) latMin = lat; if (lat > latMax) latMax = lat;
        let dLon = Math.abs(Math.atan2(dx, dz) - cenLon);
        if (dLon > Math.PI) dLon = 2 * Math.PI - dLon;
        if (dLon > maxLonOff) maxLonOff = dLon;
      }
      const v0 = clamp(Math.floor((0.5 - (latMax + 0.08) / Math.PI) * EH), 0, EH - 1);
      const v1 = clamp(Math.ceil((0.5 - (latMin - 0.08) / Math.PI) * EH), 0, EH - 1);
      const fullWrap = maxLonOff > 1.35 || Math.abs(latMax) > 1.24 || Math.abs(latMin) > 1.24;
      const uHalf = fullWrap ? (EW >> 1) : Math.ceil(((maxLonOff + 0.08) / (2 * Math.PI)) * EW);
      const uCenter = Math.round(((cenLon / (2 * Math.PI)) + 0.5) * EW);

      for (let v = v0; v <= v1; v++) {
        const cl = cosLat[v], sl = sinLat[v], rowOff = v * EW;
        const duStart = fullWrap ? 0 : -uHalf, duEnd = fullWrap ? EW - 1 : uHalf;
        for (let du = duStart; du <= duEnd; du++) {
          let u = fullWrap ? du : (uCenter + du);
          if (u < 0) u += EW; else if (u >= EW) u -= EW;
          const dx = cl * sinLon[u], dy = sl, dz = cl * cosLon[u];
          const cz = dx * b.fx + dy * b.fy + dz * b.fz;
          if (cz <= 0.18) continue;
          const invCz = 1 / cz;
          const xu = (dx * b.rx + dy * b.ry + dz * b.rz) * invCz;
          const yu = -(dx * b.ux + dy * b.uy + dz * b.uz) * invCz;
          const r2 = xu * xu + yu * yu;
          if (r2 >= r2Max) continue;
          const ds = 1 + k1 * r2;
          const px = halfW + f * xu * ds;
          if (px < 1 || px >= iw - 2) continue;
          const py = halfH + f * yu * ds;
          if (py < 1 || py >= effH - 1) continue;

          const nx = (px / iw - 0.5) * 2, ny = (py / effH - 0.5) * 2;
          const wCenter = Math.max(0.001, (1 - nx * nx) * (1 - ny * ny));
          const wLo = wCenter * wCenter + 1e-5;

          const x0 = px | 0, y0 = py | 0, fx = px - x0, fy = py - y0;
          const i00 = (y0 * iw + x0) << 2, i10 = i00 + 4, i01 = i00 + (iw << 2), i11 = i01 + 4;
          const omx = 1 - fx, omy = 1 - fy;
          const k00 = omx * omy, k10 = fx * omy, k01 = omx * fy, k11 = fx * fy;
          const sR = (sRGBA[i00] * k00 + sRGBA[i10] * k10 + sRGBA[i01] * k01 + sRGBA[i11] * k11) * gR;
          const sG = (sRGBA[i00 + 1] * k00 + sRGBA[i10 + 1] * k10 + sRGBA[i01 + 1] * k01 + sRGBA[i11 + 1] * k11) * gG;
          const sB = (sRGBA[i00 + 2] * k00 + sRGBA[i10 + 2] * k10 + sRGBA[i01 + 2] * k01 + sRGBA[i11 + 2] * k11) * gB;

          const oi = rowOff + u;
          if (doMulti) {
            const li = (y0 * iw + x0) * 3;
            const lR = low[li] * gR, lG = low[li + 1] * gG, lB = low[li + 2] * gB;
            sumRL[oi] += lR * wLo; sumGL[oi] += lG * wLo; sumBL[oi] += lB * wLo; sumWL[oi] += wLo;
            // Center-closest tile supplies crisp high-frequency detail (zero double-vision ghosting!)
            if (wCenter > bestHiW[oi]) {
              bestHiW[oi] = wCenter;
              hiR[oi] = sR - lR; hiG[oi] = sG - lG; hiB[oi] = sB - lB;
            }
          } else {
            sumRL[oi] += sR * wLo; sumGL[oi] += sG * wLo; sumBL[oi] += sB * wLo; sumWL[oi] += wLo;
          }
        }
      }
    }

    const outC = document.createElement('canvas'); outC.width = EW; outC.height = EH;
    const octx = outC.getContext('2d');
    const img = octx.createImageData(EW, EH);
    const dst = img.data;
    const topValid = new Int32Array(EW).fill(-1), botValid = new Int32Array(EW).fill(-1);
    let cropY0 = -1, cropY1 = -1;
    for (let v = 0; v < EH; v++) {
      const rowOff = v * EW;
      let validInRow = 0;
      for (let u = 0; u < EW; u++) {
        const oi = rowOff + u, di = oi << 2, wl = sumWL[oi];
        if (wl > 0) {
          validInRow++;
          if (topValid[u] < 0) topValid[u] = v;
          botValid[u] = v;
          let r = sumRL[oi] / wl, g = sumGL[oi] / wl, b = sumBL[oi] / wl;
          if (doMulti && bestHiW[oi] > 0) { r += hiR[oi]; g += hiG[oi]; b += hiB[oi]; }
          dst[di] = clamp(r, 0, 255); dst[di + 1] = clamp(g, 0, 255); dst[di + 2] = clamp(b, 0, 255); dst[di + 3] = 255;
        } else {
          dst[di] = 15; dst[di + 1] = 18; dst[di + 2] = 26; dst[di + 3] = 255;
        }
      }
      if (validInRow >= EW * 0.94) { if (cropY0 < 0) cropY0 = v; cropY1 = v; }
    }
    if (cropY0 < 0 || cropY1 - cropY0 < 32) {
      cropY0 = EH; cropY1 = 0;
      for (let u = 0; u < EW; u++) { if (topValid[u] >= 0) { if (topValid[u] < cropY0) cropY0 = topValid[u]; if (botValid[u] > cropY1) cropY1 = botValid[u]; } }
      if (cropY0 >= cropY1) { cropY0 = 0; cropY1 = EH - 1; }
    }
    const flatH = cropY1 - cropY0 + 1;
    const flatC = document.createElement('canvas'); flatC.width = EW; flatC.height = flatH;
    const fImg = flatC.getContext('2d').createImageData(EW, flatH);
    fImg.data.set(dst.subarray(cropY0 * EW * 4, (cropY1 + 1) * EW * 4));
    flatC.getContext('2d').putImageData(fImg, 0, 0);

    // Silky horizontally-smoothed ambient dome cap fill (no black voids or vertical stripes!)
    const capTopR = new Float32Array(EW), capTopG = new Float32Array(EW), capTopB = new Float32Array(EW);
    const capBotR = new Float32Array(EW), capBotG = new Float32Array(EW), capBotB = new Float32Array(EW);
    for (let u = 0; u < EW; u++) {
      const tv = topValid[u], bv = botValid[u];
      if (tv >= 0) { const e = (tv * EW + u) << 2; capTopR[u] = dst[e]; capTopG[u] = dst[e + 1]; capTopB[u] = dst[e + 2]; }
      if (bv >= 0) { const e = (bv * EW + u) << 2; capBotR[u] = dst[e]; capBotG[u] = dst[e + 1]; capBotB[u] = dst[e + 2]; }
    }
    // Box-smooth cap colors circularly across 80 px horizontally
    const smooth1D = (arr) => {
      const out = new Float32Array(EW), rad = 40, win = rad * 2 + 1;
      let acc = 0;
      for (let k = -rad; k <= rad; k++) acc += arr[(k + EW) % EW];
      for (let u = 0; u < EW; u++) {
        out[u] = acc / win;
        acc += arr[(u + rad + 1) % EW] - arr[(u - rad + EW) % EW];
      }
      return out;
    };
    const stR = smooth1D(capTopR), stG = smooth1D(capTopG), stB = smooth1D(capTopB);
    const sbR = smooth1D(capBotR), sbG = smooth1D(capBotG), sbB = smooth1D(capBotB);
    for (let u = 0; u < EW; u++) {
      const tv = topValid[u], bv = botValid[u];
      if (tv > 0) {
        const ei = (tv * EW + u) << 2;
        const er = dst[ei], eg = dst[ei + 1], eb = dst[ei + 2];
        for (let v = 0; v < tv; v++) {
          const d = tv - v, a = clamp(d / 28, 0, 1), dim = clamp(1 - (d / (EH * 0.45)) * 0.45, 0.42, 1);
          const di = (v * EW + u) << 2;
          dst[di]     = clamp(er * (1 - a) + stR[u] * dim * a, 0, 255);
          dst[di + 1] = clamp(eg * (1 - a) + stG[u] * dim * a, 0, 255);
          dst[di + 2] = clamp(eb * (1 - a) + stB[u] * dim * a, 0, 255);
        }
      }
      if (bv >= 0 && bv < EH - 1) {
        const ei = (bv * EW + u) << 2;
        const er = dst[ei], eg = dst[ei + 1], eb = dst[ei + 2];
        for (let v = bv + 1; v < EH; v++) {
          const d = v - bv, a = clamp(d / 28, 0, 1), dim = clamp(1 - (d / (EH * 0.45)) * 0.45, 0.42, 1);
          const di = (v * EW + u) << 2;
          dst[di]     = clamp(er * (1 - a) + sbR[u] * dim * a, 0, 255);
          dst[di + 1] = clamp(eg * (1 - a) + sbG[u] * dim * a, 0, 255);
          dst[di + 2] = clamp(eb * (1 - a) + sbB[u] * dim * a, 0, 255);
        }
      }
    }
    octx.putImageData(img, 0, 0);
    const cropLatTop = (0.5 - cropY0 / EH) * 180;
    const cropLatBot = (0.5 - (cropY1 + 1) / EH) * 180;
    return { canvas: outC, flatCropCanvas: flatC, w: EW, h: EH, flatW: EW, flatH, cropLatTop, cropLatBot, alignedPairs, hfovDeg: hfov, k1, engine: 'Built-In JS' };
  }

  // ---- Continuous-Pan Slit-Scan (Pushbroom Strip) Engine with Vertical Radial Undistortion
  function extractSlitLuma(srcCanvas, scratchC) {
    const tw = 160, th = 48;
    if (scratchC.width !== tw || scratchC.height !== th) { scratchC.width = tw; scratchC.height = th; }
    const ctx = scratchC.getContext('2d', { willReadFrequently: true });
    const sw = srcCanvas.width, sh = srcCanvas.height;
    ctx.drawImage(srcCanvas, 0, Math.round(sh * 0.2), sw, Math.round(sh * 0.6), 0, 0, tw, th);
    const d = ctx.getImageData(0, 0, tw, th).data;
    const g = new Float32Array(tw * th);
    let rS = 0, gS = 0, bS = 0, cnt = 0;
    const x0 = (tw * 0.35) | 0, x1 = (tw * 0.65) | 0;
    for (let y = 0; y < th; y++) {
      for (let x = 0; x < tw; x++) {
        const idx = y * tw + x, j = idx << 2;
        const r = d[j], gr = d[j + 1], b = d[j + 2];
        g[idx] = 0.299 * r + 0.587 * gr + 0.114 * b;
        if (x >= x0 && x < x1) { rS += r; gS += gr; bS += b; cnt++; }
      }
    }
    return { tw, th, g, meanRgb: cnt ? [rS / cnt, gS / cnt, bS / cnt] : [128, 128, 128] };
  }

  function estimateSlitShift(prevL, curL, fullW) {
    const tw = curL.tw, th = curL.th, pg = prevL.g, cg = curL.g;
    const maxS = Math.min(34, Math.floor(tw * 0.24));
    const hw = Math.min(24, Math.floor((tw * 0.5) - maxS - 2));
    const cx = tw >> 1;
    if (hw < 8) return { dxPx: 0, score: -1 };
    let cSum = 0, cN = 0;
    for (let y = 2; y < th - 2; y += 2) {
      const row = y * tw;
      for (let ox = -hw; ox <= hw; ox += 2) { cSum += cg[row + cx + ox]; cN++; }
    }
    const cMean = cSum / Math.max(1, cN);
    let cVar = 0;
    for (let y = 2; y < th - 2; y += 2) {
      const row = y * tw;
      for (let ox = -hw; ox <= hw; ox += 2) { const dv = cg[row + cx + ox] - cMean; cVar += dv * dv; }
    }
    if (cVar < 80) return { dxPx: 0, score: -1 };

    const scores = new Float32Array(maxS * 2 + 1);
    let bestS = 0, bestSc = -1;
    for (let s = -maxS; s <= maxS; s++) {
      let pSum = 0;
      for (let y = 2; y < th - 2; y += 2) {
        const row = y * tw;
        for (let ox = -hw; ox <= hw; ox += 2) pSum += pg[row + cx + ox + s];
      }
      const pMean = pSum / Math.max(1, cN);
      let num = 0, pVar = 0;
      for (let y = 2; y < th - 2; y += 2) {
        const row = y * tw;
        for (let ox = -hw; ox <= hw; ox += 2) {
          const a = cg[row + cx + ox] - cMean, b = pg[row + cx + ox + s] - pMean;
          num += a * b; pVar += b * b;
        }
      }
      const sc = pVar >= 80 ? (num / Math.sqrt(cVar * pVar)) : -1;
      scores[s + maxS] = sc;
      if (sc > bestSc) { bestSc = sc; bestS = s; }
    }
    let sub = bestS;
    if (bestS > -maxS && bestS < maxS && bestSc > 0.3) {
      const sl = scores[bestS - 1 + maxS], sm = scores[bestS + maxS], sr = scores[bestS + 1 + maxS];
      const den = sl - 2 * sm + sr;
      if (Math.abs(den) > 1e-6) sub = bestS + clamp(0.5 * (sl - sr) / den, -0.5, 0.5);
    }
    return { dxPx: sub * (fullW / tw), score: bestSc };
  }

  function slitStripToEqui(stripC, fullW, hfovDeg, panSpanDeg) {
    const sw = stripC.width, sh = stripC.height;
    const EW = sh >= 540 ? 2560 : 2048;
    const EH = EW >> 1;
    const outC = document.createElement('canvas'); outC.width = EW; outC.height = EH;
    const octx = outC.getContext('2d');
    const sData = stripC.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, sw, sh).data;
    const img = octx.createImageData(EW, EH);
    const dst = img.data;

    const vfovRad = 2 * Math.atan(Math.tan(hfovDeg * 0.5 * DEG) * (sh / Math.max(1, fullW)));
    const halfSpanRad = clamp(panSpanDeg, 30, 360) * 0.5 * DEG;
    const tanHalfV = Math.tan(vfovRad * 0.5);
    const topValid = new Int32Array(EW).fill(-1), botValid = new Int32Array(EW).fill(-1);

    for (let v = 0; v < EH; v++) {
      const lat = (0.5 - (v + 0.5) / EH) * Math.PI;
      const inLat = Math.abs(lat) <= vfovRad * 0.5;
      const syF = inLat ? clamp((0.5 - Math.tan(lat) / (2 * tanHalfV)) * (sh - 1), 0, sh - 1) : -1;
      const y0 = syF >= 0 ? (syF | 0) : 0, y1 = Math.min(sh - 1, y0 + 1), fy = syF >= 0 ? (syF - y0) : 0;
      const rowOff = v * EW;
      for (let u = 0; u < EW; u++) {
        const di = (rowOff + u) << 2;
        if (!inLat) { dst[di] = 15; dst[di + 1] = 18; dst[di + 2] = 26; dst[di + 3] = 255; continue; }
        const lon = ((u + 0.5) / EW - 0.5) * 2 * Math.PI;
        if (Math.abs(lon) > halfSpanRad) { dst[di] = 15; dst[di + 1] = 18; dst[di + 2] = 26; dst[di + 3] = 255; continue; }
        const sxF = clamp(((lon / (2 * halfSpanRad)) + 0.5) * (sw - 1), 0, sw - 1);
        const x0 = sxF | 0, x1 = Math.min(sw - 1, x0 + 1), fx = sxF - x0;
        const i00 = (y0 * sw + x0) << 2, i10 = (y0 * sw + x1) << 2, i01 = (y1 * sw + x0) << 2, i11 = (y1 * sw + x1) << 2;
        const omx = 1 - fx, omy = 1 - fy;
        const k00 = omx * omy, k10 = fx * omy, k01 = omx * fy, k11 = fx * fy;
        dst[di]     = sData[i00] * k00 + sData[i10] * k10 + sData[i01] * k01 + sData[i11] * k11;
        dst[di + 1] = sData[i00 + 1] * k00 + sData[i10 + 1] * k10 + sData[i01 + 1] * k01 + sData[i11 + 1] * k11;
        dst[di + 2] = sData[i00 + 2] * k00 + sData[i10 + 2] * k10 + sData[i01 + 2] * k01 + sData[i11 + 2] * k11;
        dst[di + 3] = 255;
        if (topValid[u] < 0) topValid[u] = v;
        botValid[u] = v;
      }
    }
    for (let u = 0; u < EW; u++) {
      const tv = topValid[u], bv = botValid[u];
      if (tv > 0) {
        const ei = (tv * EW + u) << 2, er = dst[ei], eg = dst[ei + 1], eb = dst[ei + 2];
        const fadeH = Math.min(tv, Math.max(14, EH >> 4));
        for (let v = 0; v < tv; v++) {
          const t = clamp(1 - (tv - v) / fadeH, 0, 1), s = t * t * 0.55;
          const di = (v * EW + u) << 2;
          dst[di] = 15 + (er - 15) * s; dst[di + 1] = 18 + (eg - 18) * s; dst[di + 2] = 26 + (eb - 26) * s;
        }
      }
      if (bv >= 0 && bv < EH - 1) {
        const ei = (bv * EW + u) << 2, er = dst[ei], eg = dst[ei + 1], eb = dst[ei + 2];
        const fadeH = Math.min(EH - 1 - bv, Math.max(14, EH >> 4));
        for (let v = bv + 1; v < EH; v++) {
          const t = clamp(1 - (v - bv) / fadeH, 0, 1), s = t * t * 0.55;
          const di = (v * EW + u) << 2;
          dst[di] = 15 + (er - 15) * s; dst[di + 1] = 18 + (eg - 18) * s; dst[di + 2] = 26 + (eb - 26) * s;
        }
      }
    }
    octx.putImageData(img, 0, 0);
    return outC;
  }

  function assembleSlitScan(frames, opts) {
    const N = frames.length;
    if (N < 2) return null;
    const modeW = opts.slitW || 'auto';
    const fixedW = modeW === 'auto' ? 0 : Math.max(2, Number(modeW) || 8);
    const doExpo = !!opts.expo;
    const doBlend = !!opts.multiband;
    const flowSign = opts.flowSign < 0 ? -1 : 1;
    const k1 = typeof opts.k1 === 'number' ? opts.k1 : st.k1;
    const rawH = frames[0].h, fullW = frames[0].fullW;
    const osdCut = Math.max(12, Math.round(rawH * 0.08));
    const sh = rawH - osdCut;

    const ordered = flowSign >= 0 ? frames : frames.slice().reverse();
    const gains = ordered.map(() => [1, 1, 1]);
    if (doExpo && N >= 3) {
      const med = [0, 1, 2].map(ch => {
        const arr = ordered.map(f => f.meanRgb[ch]).sort((a, b) => a - b);
        return Math.max(20, arr[arr.length >> 1]);
      });
      const rawG = ordered.map(f => [
        clamp(med[0] / Math.max(16, f.meanRgb[0]), 0.68, 1.44),
        clamp(med[1] / Math.max(16, f.meanRgb[1]), 0.68, 1.44),
        clamp(med[2] / Math.max(16, f.meanRgb[2]), 0.68, 1.44),
      ]);
      for (let i = 0; i < N; i++) {
        for (let ch = 0; ch < 3; ch++) {
          let s = 0, w = 0;
          for (let d = -2; d <= 2; d++) { const j = clamp(i + d, 0, N - 1), wt = 3 - Math.abs(d); s += rawG[j][ch] * wt; w += wt; }
          gains[i][ch] = s / w;
        }
      }
    }

    const maxStrip = Math.max(4, Math.round(fullW * 0.16));
    const rawWidths = ordered.map(f => {
      const avail = Math.max(2, f.rw - 2);
      return fixedW > 0 ? Math.min(fixedW, avail) : clamp(Math.round(f.dxAuto), 2, Math.min(maxStrip, avail));
    });
    let totalW = 0; for (const w of rawWidths) totalW += w;
    const capScale = totalW > 6144 ? (6144 / totalW) : 1;
    const widths = rawWidths.map(w => Math.max(2, Math.round(w * capScale)));
    const outW = widths.reduce((a, b) => a + b, 0);

    // Precompute vertical radial barrel undistortion LUT for crisp straight vertical lines!
    const fPx = (fullW * 0.5) / Math.tan((opts.hfovDeg || st.hfovDeg) * 0.5 * DEG);
    const yLut = new Float32Array(sh);
    for (let y = 0; y < sh; y++) {
      const yu = (y - rawH * 0.5) / fPx;
      const yd = yu * (1 + k1 * yu * yu);
      yLut[y] = clamp(rawH * 0.5 + fPx * yd, 0, sh - 2);
    }

    const stripC = document.createElement('canvas');
    stripC.width = Math.max(16, outW); stripC.height = sh;
    const sctx = stripC.getContext('2d');
    const outImg = sctx.createImageData(stripC.width, sh);
    const dst = outImg.data, dstW = stripC.width;

    let curX = 0;
    for (let i = 0; i < N; i++) {
      const f = ordered[i], sw = widths[i];
      const fData = f.canvas.getContext('2d', { willReadFrequently: true }).getImageData(0, 0, f.rw, rawH).data;
      const gR = gains[i][0], gG = gains[i][1], gB = gains[i][2];
      const feath = (doBlend && i > 0) ? Math.min(3, sw, curX, Math.max(0, (f.rw - sw) >> 1)) : 0;
      const srcStart = Math.max(0, Math.floor((f.rw - sw) * 0.5));

      if (feath > 0 && srcStart >= feath) {
        for (let ox = 0; ox < feath; ox++) {
          const t = (ox + 1) / (feath + 1), omt = 1 - t;
          const dx = curX - feath + ox, sx = srcStart - feath + ox;
          for (let y = 0; y < sh; y++) {
            const sy = yLut[y], y0 = sy | 0, fy = sy - y0, omy = 1 - fy;
            const s0 = (y0 * f.rw + sx) << 2, s1 = ((y0 + 1) * f.rw + sx) << 2;
            const di = (y * dstW + dx) << 2;
            const r = (fData[s0] * omy + fData[s1] * fy) * gR;
            const g = (fData[s0 + 1] * omy + fData[s1 + 1] * fy) * gG;
            const b = (fData[s0 + 2] * omy + fData[s1 + 2] * fy) * gB;
            dst[di] = clamp(dst[di] * omt + r * t, 0, 255);
            dst[di + 1] = clamp(dst[di + 1] * omt + g * t, 0, 255);
            dst[di + 2] = clamp(dst[di + 2] * omt + b * t, 0, 255);
            dst[di + 3] = 255;
          }
        }
      }
      for (let lx = 0; lx < sw && (curX + lx) < dstW; lx++) {
        const sx = clamp(srcStart + lx, 0, f.rw - 1), dx = curX + lx;
        for (let y = 0; y < sh; y++) {
          const sy = yLut[y], y0 = sy | 0, fy = sy - y0, omy = 1 - fy;
          const s0 = (y0 * f.rw + sx) << 2, s1 = ((y0 + 1) * f.rw + sx) << 2;
          const di = (y * dstW + dx) << 2;
          dst[di]     = clamp((fData[s0] * omy + fData[s1] * fy) * gR, 0, 255);
          dst[di + 1] = clamp((fData[s0 + 1] * omy + fData[s1 + 1] * fy) * gG, 0, 255);
          dst[di + 2] = clamp((fData[s0 + 2] * omy + fData[s1 + 2] * fy) * gB, 0, 255);
          dst[di + 3] = 255;
        }
      }
      curX += sw;
    }
    sctx.putImageData(outImg, 0, 0);
    const equiC = slitStripToEqui(stripC, fullW, opts.hfovDeg, opts.panSpanDeg);
    return { canvas: equiC, stripCanvas: stripC, w: equiC.width, h: equiC.height, stripW: stripC.width, stripH: stripC.height, frames: N, avgStripW: (outW / N).toFixed(1) };
  }

  // ---- Horizon-Anchored Snake Grid Plan Builder (Calibrated for 330° Pan × 86° Tilt E27 Gimbal!)
  function buildGrid(preset) {
    const stops = [];
    // On upright O-KAM QC6 gimbal, tilt=-0.22 (y=1100) is level horizon (~0°), tilt=+0.42 is +29° upper, tilt=-0.78 is -25° lower!
    const rows = preset === 'quick' ? [-0.22]
               : preset === 'hemi'  ? [-0.78, -0.22, 0.48]
               : [-0.22, 0.42];
    for (let r = 0; r < rows.length; r++) {
      const tilt = rows[r];
      const cols = (preset === 'hemi' && r === 2) ? 7 : 9;
      for (let c = 0; c < cols; c++) {
        const idx = (r % 2 === 0) ? c : (cols - 1 - c); // snake reversal (minimal motor reversals)
        const pan = -1.0 + (2.0 * idx) / (cols - 1);
        stops.push({ row: r, col: idx, pan: Number(pan.toFixed(3)), tilt: Number(tilt.toFixed(3)) });
      }
    }
    return stops;
  }

  async function waitPtzIdle(targetPan, targetTilt, maxMs) {
    const budget = maxMs || 24000;
    const t0 = Date.now();
    let prevP = null, prevT = null, stable = 0, lastSt = null;
    while (Date.now() - t0 < budget) {
      if (st.abort) return null;
      await sleep(240);
      if (st.abort) return null;
      const r = await get('/api/ptz/status', 4000);
      if (!r || !r.ok) continue;
      lastSt = r;
      if (typeof r.pan_span_deg === 'number' && r.pan_span_deg > 30) st.panSpanDeg = r.pan_span_deg;
      if (typeof r.tilt_span_deg === 'number' && r.tilt_span_deg > 15) st.tiltSpanDeg = r.tilt_span_deg;
      if (typeof r.tilt_zero_pitch_deg === 'number') st.tiltZeroPitchDeg = r.tilt_zero_pitch_deg;
      st.camPan = Number(r.pan) || 0; st.camTilt = Number(r.tilt) || 0; st.camKnown = true;
      renderHud();
      if (r.moving === false) {
        if (Math.abs(st.camPan - targetPan) < 0.08 && Math.abs(st.camTilt - targetTilt) < 0.12) return r;
        stable++;
        if (stable >= 2) return r;
      } else if (typeof r.moving !== 'boolean') {
        if (prevP !== null && Math.abs(st.camPan - prevP) < 0.004 && Math.abs(st.camTilt - prevT) < 0.004) {
          stable++; if (stable >= 2) return r;
        } else stable = 0;
      } else stable = 0;
      prevP = st.camPan; prevT = st.camTilt;
    }
    return lastSt;
  }

  function setScanUiLocked(locked) {
    const ids = [
      'pano_start', 'pano_start_hero', 'pano_preset', 'pano_slit_w', 'pano_src',
      'pano_mount', 'pano_cv_engine', 'pano_hfov', 'pano_k1',
      'pano_align', 'pano_expo', 'pano_multiband', 'pano_crop', 'pano_cal_btn',
    ];
    for (const id of ids) { const el = $(id); if (el) el.disabled = !!locked; }
    if (locked) {
      $('pano_aim').disabled = true;
      $('pano_restitch').disabled = true;
      $('pano_clear').disabled = true;
    } else {
      $('pano_aim').disabled = !st.hasPano;
      $('pano_clear').disabled = !st.hasPano;
      $('pano_restitch').disabled = !(st.shots.length || st.slitFrames.length >= 2);
    }
  }

  function resizeFrameCanvas(srcC, targetW, targetH) {
    if (srcC.width === targetW && srcC.height === targetH) return srcC;
    const c = document.createElement('canvas'); c.width = targetW; c.height = targetH;
    c.getContext('2d').drawImage(srcC, 0, 0, targetW, targetH);
    return c;
  }

  async function captureFrame(preferHd) {
    if (preferHd) {
      const v = $('lvid');
      if (v && v.readyState >= 2 && v.videoWidth >= 640 && (Date.now() - vLast) < 2500) {
        const ct0 = v.currentTime, wt = Date.now();
        while (v.currentTime === ct0 && Date.now() - wt < 700 && !st.abort) await sleep(60);
        if (!st.abort && v.videoWidth >= 640) {
          const outW = Math.min(1280, v.videoWidth);
          const outH = Math.round(outW * v.videoHeight / v.videoWidth);
          const c = document.createElement('canvas'); c.width = outW; c.height = outH;
          c.getContext('2d').drawImage(v, 0, 0, outW, outH);
          return { canvas: c, w: outW, h: outH, src: 'hd' };
        }
      }
    }
    let lastErr = null;
    for (let attempt = 0; attempt < 4; attempt++) {
      if (st.abort) throw new Error('Scan cancelled');
      const gap = Date.now() - st.lastSnapMs;
      if (gap < 260) await sleep(260 - gap);
      if (st.abort) throw new Error('Scan cancelled');
      st.lastSnapMs = Date.now();
      const ctrl = new AbortController();
      const tmr = setTimeout(() => ctrl.abort(), 4000);
      const cancelHook = () => ctrl.abort();
      if (st.abortCtrl) st.abortCtrl.signal.addEventListener('abort', cancelHook, { once: true });
      try {
        const resp = await fetch('/api/snapshot.jpg?t=' + Date.now(), { cache: 'no-store', signal: ctrl.signal });
        if (resp.status === 401 || resp.status === 429) {
          if (typeof noteAuthBackoff === 'function') noteAuthBackoff(resp.status);
          throw new Error('Snapshot failed (HTTP ' + resp.status + ')');
        }
        if (resp.status === 503 && attempt < 3) {
          lastErr = new Error('Snapshot busy (HTTP 503)');
          await sleep(300);
          continue;
        }
        if (!resp.ok) throw new Error('Snapshot failed (HTTP ' + resp.status + ')');
        const blob = await resp.blob();
        const url = URL.createObjectURL(blob);
        try {
          const img = await new Promise((res, rej) => {
            const im = new Image(); im.onload = () => res(im); im.onerror = () => rej(new Error('Image decode failed')); im.src = url;
          });
          const c = document.createElement('canvas');
          c.width = img.naturalWidth || 640; c.height = img.naturalHeight || 360;
          c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
          return { canvas: c, w: c.width, h: c.height, src: 'snap' };
        } finally { URL.revokeObjectURL(url); }
      } catch (e) {
        if (st.abort) throw new Error('Scan cancelled');
        lastErr = e;
        if (attempt < 2 && /503|abort|network/i.test(String(e && e.message || ''))) { await sleep(300); continue; }
        throw e;
      } finally {
        clearTimeout(tmr);
        if (st.abortCtrl) st.abortCtrl.signal.removeEventListener('abort', cancelHook);
      }
    }
    throw lastErr || new Error('Snapshot failed');
  }

  function renderStrip() {
    const strip = $('pano_strip');
    strip.innerHTML = '';
    if (!st.shots.length) { strip.hidden = true; return; }
    strip.hidden = false;
    st.shots.forEach((sh, i) => {
      const btn = document.createElement('button');
      btn.type = 'button'; btn.className = 'pthumb';
      btn.title = 'Jump viewer to shot ' + (i + 1);
      const im = document.createElement('img');
      im.alt = 'Shot ' + (i + 1); im.src = sh.thumbUrl;
      const cap = document.createElement('span');
      cap.textContent = (sh.yawDeg >= 0 ? '+' : '') + Math.round(sh.yawDeg) + '° / ' + (sh.pitchDeg >= 0 ? '+' : '') + Math.round(sh.pitchDeg) + '°';
      btn.appendChild(im); btn.appendChild(cap);
      btn.onclick = () => {
        const sgn = st.mount === 'ceiling' ? -1 : 1;
        st.yaw = wrapDeg(sgn * sh.yawDeg);
        st.pitch = clamp(sgn * sh.pitchDeg, -82, 82);
        st.spin = false; $('pano_spin').setAttribute('aria-pressed', 'false');
        wake();
      };
      strip.appendChild(btn);
    });
  }

  function applyStitchedResult(res, metaText, persist) {
    st.equiCanvas = res.canvas;
    st.stripCanvas = res.stripCanvas || null;
    st.flatCropCanvas = res.flatCropCanvas || null;
    st.cropLatTop = typeof res.cropLatTop === 'number' ? res.cropLatTop : 90;
    st.cropLatBot = typeof res.cropLatBot === 'number' ? res.cropLatBot : -90;
    st.isSlit = !!res.stripCanvas;
    st.hasPano = true;
    st.texDirty = true;
    _s2dSrc = null;
    $('pano_empty').hidden = true;
    $('pano_hint').hidden = false;
    $('pano_aim').disabled = st.scanning;
    $('pano_spin').disabled = false;
    $('pano_reset').disabled = false;
    $('pano_dl_jpg').disabled = false;
    $('pano_dl_png').disabled = false;
    $('pano_clear').disabled = st.scanning;
    $('pano_restitch').disabled = st.scanning || !(st.shots.length || st.slitFrames.length >= 2);
    if (metaText) $('pano_meta').textContent = metaText;
    wake();
    if (persist) {
      const pEqui = canvasToBlob(res.canvas, 'image/jpeg', 0.91);
      const pStrip = res.stripCanvas ? canvasToBlob(res.stripCanvas, 'image/jpeg', 0.92) : Promise.resolve(null);
      const pFlat = res.flatCropCanvas ? canvasToBlob(res.flatCropCanvas, 'image/jpeg', 0.92) : Promise.resolve(null);
      Promise.all([pEqui, pStrip, pFlat]).then(([b, sb, fb]) => idbSave(b, Object.assign({}, st.meta || {}, { hasStrip: !!sb, hasFlat: !!fb, cropLatTop: st.cropLatTop, cropLatBot: st.cropLatBot }), sb, fb)).catch(() => {});
    }
  }

  async function runSlitRestitch() {
    if (st.slitFrames.length < 2 || st.stitching) return;
    st.stitching = true;
    const showOv = $('pano_prog_ov').hidden;
    if (showOv) {
      $('pano_prog_ov').hidden = false;
      $('pano_prog_t').textContent = 'Assembling Slit-Scan strip (OpenCV WASM)…';
      $('pano_prog_sub').textContent = st.slitFrames.length + ' strips · remap + sharpness + matchTemplate + 360° closure';
      $('pano_bar_fill').style.width = '12%';
    }
    const t0 = performance.now();
    try {
      const slitMode = $('pano_slit_w').value;
      const sgn = st.mount === 'ceiling' ? -1 : 1;
      const slitPitchDeg = sgn * (st.tiltZeroPitchDeg + (-0.22) * (st.tiltSpanDeg * 0.5));
      const opts = {
        slitW: slitMode, align: swOn('pano_align'), expo: swOn('pano_expo'), multiband: swOn('pano_multiband'),
        hfovDeg: st.hfovDeg, k1: st.k1, panSpanDeg: st.panSpanDeg, flowSign: st.slitFlowSign, pitchDeg: slitPitchDeg,
      };
      let res = null;
      if ($('pano_cv_engine').value !== 'js') {
        try { res = await stitchSlitWithOpenCvWorker(st.slitFrames, opts); } catch (_) { res = null; }
      }
      if (!res) res = assembleSlitScan(st.slitFrames, opts);
      if (!res) return;
      const dt = ((performance.now() - t0) / 1000).toFixed(2);
      const ts = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      const engName = res.engine || 'Built-In JS';
      st.meta = {
        isSlit: true, slitW: slitMode, shots: res.frames, w: res.w, h: res.h,
        stripW: res.stripW, stripH: res.stripH, hfov: st.hfovDeg, k1: st.k1,
        panSpanDeg: st.panSpanDeg, tiltSpanDeg: st.tiltSpanDeg, mount: st.mount,
        engine: engName, closed360: !!res.closed360, droppedBlur: res.droppedBlur || 0, ts: new Date().toISOString(),
      };
      const modeLbl = slitMode === 'auto' ? ('Auto ~' + res.avgStripW + ' px/frame') : (slitMode + ' px/frame');
      const extras = (res.closed360 ? ' · 360° loop-closed' : '') + (res.droppedBlur ? (' · ' + res.droppedBlur + ' blurry dropped') : '');
      const metaTxt = 'Slit-Scan (' + engName + ') · ' + res.frames + ' center strips (' + modeLbl + extras + ') · ' +
        res.stripW + '×' + res.stripH + ' long image + ' + res.w + '×' + res.h + ' 360° sphere · ' + dt + ' s · ' + ts;
      applyStitchedResult(res, metaTxt, true);
      setBadge('Slit-Scan Ready (' + res.stripW + '×' + res.stripH + ')', 'ok');
      sayPano('Assembled ' + res.frames + ' unwarped center strips via ' + engName + ' into ' + res.stripW + '×' + res.stripH + ' panorama' + (res.closed360 ? ' (360° closed!)' : '') + ' in ' + dt + ' s');
    } finally {
      st.stitching = false;
      if (showOv) $('pano_prog_ov').hidden = true;
    }
  }

  async function runRestitch(preview, autoOptics) {
    if (st.isSlit && st.slitFrames.length >= 2 && !preview) { await runSlitRestitch(); return; }
    if (!st.shots.length) return;
    if (preview) {
      const res = stitchShotsJS(st.shots, {
        preview: true, hfovDeg: st.hfovDeg, k1: st.k1,
        align: false, expo: swOn('pano_expo'), multiband: false, mount: st.mount,
      });
      if (res) applyStitchedResult(res, 'Live preview · ' + st.shots.length + ' shots captured so far…', false);
      return;
    }
    if (st.stitching) return;
    st.stitching = true;
    const showOv = $('pano_prog_ov').hidden;
    if (showOv) {
      $('pano_prog_ov').hidden = false;
      $('pano_prog_t').textContent = 'Stitching 360° panorama…';
      $('pano_prog_sub').textContent = st.shots.length + ' shots · preparing OpenCV WASM 4.3';
      $('pano_bar_fill').style.width = '10%';
    }
    $('pano_restitch').disabled = true;
    const t0 = performance.now();
    try {
      const opts = {
        hfovDeg: st.hfovDeg, k1: st.k1, autoOptics: !!autoOptics, autoFov: !!autoOptics,
        panSpanDeg: st.panSpanDeg, tiltSpanDeg: st.tiltSpanDeg, tiltZeroPitchDeg: st.tiltZeroPitchDeg,
        align: swOn('pano_align'), expo: swOn('pano_expo'), multiband: swOn('pano_multiband'), mount: st.mount,
      };
      let res = null;
      if ($('pano_cv_engine').value !== 'js') {
        try {
          res = await stitchWithOpenCvWorker(st.shots, opts);
        } catch (e) {
          res = null;
        }
      }
      if (!res) {
        $('pano_prog_t').textContent = 'Stitching 360° room (Built-In JS)…';
        await sleep(20);
        res = stitchShotsJS(st.shots, opts);
      }
      if (!res) return;
      if (autoOptics) {
        if (res.hfovDeg && res.hfovDeg !== st.hfovDeg) {
          st.hfovDeg = res.hfovDeg;
          $('pano_hfov').value = String(st.hfovDeg);
          $('pano_hfov_v').textContent = st.hfovDeg + '° (auto)';
        }
        if (typeof res.k1 === 'number' && Math.abs(res.k1 - st.k1) >= 0.02) {
          st.k1 = res.k1;
          $('pano_k1').value = st.k1.toFixed(2);
          $('pano_k1_v').textContent = st.k1.toFixed(2) + ' (auto)';
        }
        if (typeof res.panSpanDeg === 'number' && res.panSpanDeg > 200) st.panSpanDeg = res.panSpanDeg;
      }
      // Aim initial 360 Street View cleanly at the solved vertical midpoint of the captured room
      const avgTilt = st.shots.reduce((a, s) => a + s.tilt, 0) / st.shots.length;
      const sgnView = st.mount === 'ceiling' ? -1 : 1;
      const solvedPitch = (typeof res.basePitchDeg === 'number')
        ? (res.basePitchDeg + sgnView * avgTilt * (st.tiltSpanDeg * 0.5))
        : (sgnView * (st.tiltZeroPitchDeg + avgTilt * (st.tiltSpanDeg * 0.5)));
      st.pitch = clamp(solvedPitch, -65, 65);

      const dt = ((performance.now() - t0) / 1000).toFixed(2);
      const ts = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
      const engName = res.engine || 'Built-In JS';
      st.meta = {
        shots: st.shots.length, w: res.w, h: res.h, flatW: res.flatW, flatH: res.flatH,
        cropLatTop: res.cropLatTop, cropLatBot: res.cropLatBot,
        hfov: st.hfovDeg, k1: st.k1, panSpanDeg: st.panSpanDeg, tiltSpanDeg: st.tiltSpanDeg,
        mount: st.mount, alignedPairs: res.alignedPairs, engine: engName, ts: new Date().toISOString(),
      };
      const metaTxt = engName + ' · ' + st.shots.length + ' shots · ' + res.w + '×' + res.h +
        ' 360° sphere (' + (res.flatW || res.w) + '×' + (res.flatH || res.h) + ' cropped flat) · HFOV ' + st.hfovDeg +
        '° · k1 ' + st.k1.toFixed(2) + ' · ' + res.alignedPairs + ' RANSAC pairs in ' + dt + ' s · ' + ts;
      applyStitchedResult(res, metaTxt, true);
      setBadge('360° Ready · ' + engName, 'ok');
      sayPano('Stitched ' + st.shots.length + ' shots via ' + engName + ' (' + res.w + '×' + res.h + ', ' + res.alignedPairs + ' aligned pairs) in ' + dt + ' s');
    } finally {
      st.stitching = false;
      $('pano_restitch').disabled = !(st.shots.length || st.slitFrames.length >= 2);
      if (showOv) $('pano_prog_ov').hidden = true;
    }
  }

  async function startScan() {
    if (st.scanning || st.stitching) return;
    st.scanning = true;
    st.abort = false;
    const myGen = ++st.scanGen;
    st.abortCtrl = new AbortController();
    setScanUiLocked(true);
    sayPano('');

    const p0 = await get('/api/ptz/status', 5000);
    if (!p0 || !p0.ok || st.abort) {
      st.scanning = false; st.abortCtrl = null; setScanUiLocked(false);
      if (!st.abort) sayPano('Could not read PTZ status from camera', true);
      return;
    }
    if (p0.calibrating) {
      st.scanning = false; st.abortCtrl = null; setScanUiLocked(false);
      sayPano('PTZ calibration is running — wait for it to finish, then scan', true);
      return;
    }
    if (typeof p0.pan_span_deg === 'number' && p0.pan_span_deg > 30) st.panSpanDeg = p0.pan_span_deg;
    if (typeof p0.tilt_span_deg === 'number' && p0.tilt_span_deg > 15) st.tiltSpanDeg = p0.tilt_span_deg;
    if (typeof p0.tilt_zero_pitch_deg === 'number') st.tiltZeroPitchDeg = p0.tilt_zero_pitch_deg;
    st.camCalibrated = p0.ptz_calibrated !== false;
    $('pano_cal_btn').hidden = st.camCalibrated;

    // Warm up OpenCV WASM in the background only after user explicitly initiates a scan
    if ($('pano_cv_engine').value !== 'js') ensureOpenCvWorker().catch(() => {});

    const origPan = Number(p0.pan) || 0, origTilt = Number(p0.tilt) || 0;
    const preset = $('pano_preset').value;
    let canHd = false;
    if ($('pano_src').value === 'auto') {
      if (typeof mInfo === 'object' && mInfo && mInfo.enabled !== undefined) canHd = !!(mInfo.enabled && mInfo.mediad_running);
      else { const mt = await get('/api/media/token', 3000); if (mt && mt.ok) canHd = !!(mt.enabled && mt.mediad_running); }
    }
    if (st.abort) {
      st.scanning = false; st.abortCtrl = null; setScanUiLocked(false);
      return;
    }
    const wantHd = canHd;
    st.mount = $('pano_mount').value;
    let prevLens = null;
    try {
      const hw0 = await get('/api/hw', 3000);
      if (hw0 && hw0.ok && hw0.lens !== 0) {
        prevLens = hw0.lens;
        setBadge('Switching to PTZ Lens 0…', 'warn');
        await post('/api/hw', { cmd: 'lens', val: '0' }, 4000).catch(() => {});
        await sleep(1400);
        if (typeof loadHw === 'function') loadHw();
      }
    } catch (_) {}
    if (st.abort) {
      if (prevLens !== null) { await post('/api/hw', { cmd: 'lens', val: String(prevLens) }, 4000).catch(() => {}); if (typeof loadHw === 'function') loadHw(); }
      st.scanning = false; st.abortCtrl = null; setScanUiLocked(false);
      return;
    }
    if (preset === 'slit') { await runSlitScan(origPan, origTilt, wantHd, myGen, prevLens); return; }
    const grid = buildGrid(preset);

    st.useHd = wantHd; st.shots = []; st.slitFrames = [];
    st.isSlit = false; st.stripCanvas = null; st.flatCropCanvas = null; st.flatZoom = 1; st.flatPanX = 0.5;
    renderStrip();
    $('pano_cancel').hidden = false; $('pano_prog_ov').hidden = false; $('pano_empty').hidden = true;
    $('pano_bar_fill').style.width = '2%';
    setBadge('Scanning 0 / ' + grid.length, 'warn');

    const prevMode = sMode;
    let hdStopped = false;
    const releaseHd = () => {
      if (hdStopped) return;
      hdStopped = true;
      st.useHd = false;
      sMode = prevMode;
      syncMedia();
    };
    if (wantHd) {
      sMode = 'hd'; syncMedia();
      $('pano_prog_t').textContent = 'Warming up 1280×720 HD stream…';
      const tw = Date.now();
      while (Date.now() - tw < 2600 && !st.abort) {
        const v = $('lvid');
        if (v && v.readyState >= 2 && v.videoWidth >= 640 && (Date.now() - vLast) < 1500) break;
        await sleep(150);
      }
    }

    let hdCount = 0, snapCount = 0, scanErr = false;
    try {
      for (let i = 0; i < grid.length; i++) {
        if (st.abort) break;
        const g = grid[i];
        const tgtYaw = Math.round(g.pan * st.panSpanDeg * 0.5);
        const tgtPitch = Math.round(st.tiltZeroPitchDeg + g.tilt * st.tiltSpanDeg * 0.5);
        $('pano_prog_t').textContent = 'Capturing shot ' + (i + 1) + ' of ' + grid.length + '…';
        $('pano_prog_sub').textContent = 'Row ' + (g.row + 1) + ' · Pan ' + (tgtYaw >= 0 ? '+' : '') + tgtYaw + '° · Pitch ' + (tgtPitch >= 0 ? '+' : '') + tgtPitch + '°';
        $('pano_bar_fill').style.width = Math.max(4, Math.round((i / grid.length) * 84)) + '%';
        setBadge('Scanning ' + (i + 1) + ' / ' + grid.length, 'warn');

        const mv = await post('/api/ptz', { move: 'abs', pan: String(g.pan), tilt: String(g.tilt), speed: '0.72' }, 5000);
        if (!mv.ok) throw new Error(mv.error || 'PTZ move failed');
        const settled = await waitPtzIdle(g.pan, g.tilt, 24000);
        if (st.abort) break;
        await sleep(wantHd ? 480 : 620);
        if (st.abort) break;

        const fr = await captureFrame(wantHd);
        if (fr.src === 'hd') hdCount++; else snapCount++;
        const baseW = st.shots.length ? st.shots[0].w : fr.w;
        const baseH = st.shots.length ? st.shots[0].h : fr.h;
        const normCanvas = resizeFrameCanvas(fr.canvas, baseW, baseH);
        const realPan = settled ? Number(settled.pan) : g.pan;
        const realTilt = settled ? Number(settled.tilt) : g.tilt;
        const tc = document.createElement('canvas'); tc.width = 160; tc.height = 90;
        tc.getContext('2d').drawImage(normCanvas, 0, 0, 160, 90);
        st.shots.push({
          canvas: normCanvas, w: baseW, h: baseH,
          pan: realPan, tilt: realTilt,
          yawDeg: realPan * (st.panSpanDeg * 0.5),
          pitchDeg: st.tiltZeroPitchDeg + realTilt * (st.tiltSpanDeg * 0.5),
          row: g.row, col: g.col,
          thumbUrl: tc.toDataURL('image/jpeg', 0.72),
        });
        renderStrip();
        if ((i + 1) < grid.length && (grid[i + 1].row !== g.row || (i + 1) % 4 === 0)) {
          await runRestitch(true, false);
        }
      }

      // Release HD WebSocket BEFORE CPU-heavy stitching!
      releaseHd();

      if (st.shots.length >= 2) {
        $('pano_prog_t').textContent = 'Running OpenCV WASM 360° Stitcher…';
        $('pano_prog_sub').textContent = st.shots.length + ' shots (' + (hdCount ? hdCount + ' HD' : '') + (hdCount && snapCount ? ' + ' : '') + (snapCount ? snapCount + ' Snapshot' : '') + ')';
        $('pano_bar_fill').style.width = '88%';
        await sleep(30);
        await runRestitch(false, true);
        $('pano_bar_fill').style.width = '100%';
      } else if (!st.abort) {
        sayPano('Scan stopped before enough shots were captured.', true);
      }
    } catch (e) {
      scanErr = true;
      if (!st.abort) {
        sayPano('Room scan interrupted: ' + (e && e.message ? e.message : 'network error'), true);
        setBadge('Scan error', 'err');
      }
    } finally {
      releaseHd();
      if (st.abort) {
        await post('/api/ptz', { move: 'stop' }, 3000).catch(() => {});
        sayPano('Room scan cancelled' + (st.hasPano ? ' — partial panorama kept.' : '.'));
        setBadge(st.hasPano ? 'Partial 360°' : 'Ready to scan', st.hasPano ? 'ok' : '');
      } else if (!scanErr && curView === 'pano' && myGen === st.scanGen) {
        $('pano_prog_t').textContent = 'Returning camera to starting position…';
        $('pano_prog_sub').textContent = 'Waiting for PTZ gimbal to settle';
        await sleep(300);
        if (!st.abort && curView === 'pano' && myGen === st.scanGen) {
          const rh = await post('/api/ptz', { move: 'abs', pan: origPan.toFixed(3), tilt: origTilt.toFixed(3), speed: '0.5' }, 5000).catch(() => ({}));
          if (rh && rh.ok && !st.abort) await waitPtzIdle(origPan, origTilt, 24000);
        }
      }
      if (prevLens !== null && prevLens !== 0) {
        await post('/api/hw', { cmd: 'lens', val: String(prevLens) }, 4000).catch(() => {});
        if (typeof loadHw === 'function') loadHw();
      }
      st.scanning = false;
      st.abortCtrl = null;
      $('pano_cancel').hidden = true;
      $('pano_prog_ov').hidden = true;
      setScanUiLocked(false);
      if (!st.hasPano) $('pano_empty').hidden = false;
    }
  }

  // ---- Continuous-Pan Slit-Scan Capture Pipeline (Horizon-Anchored at QC6 tilt=-0.22!)
  async function runSlitScan(origPan, origTilt, wantHd, myGen, prevLens) {
    const startPan = st.mount === 'ceiling' ? 1.0 : -1.0;
    const endPan = -startPan;
    const horizonTilt = -0.22;
    const slitMode = $('pano_slit_w').value;

    st.useHd = wantHd; st.shots = []; st.slitFrames = [];
    st.slitFlowSign = 1; st.isSlit = true; st.stripCanvas = null; st.flatCropCanvas = null;
    st.flatZoom = 1; st.flatPanX = 0.5;
    renderStrip();
    st.mode = 'flat'; st.spin = false;
    $('pano_spin').setAttribute('aria-pressed', 'false');
    $('pano_m_sphere').setAttribute('aria-pressed', 'false');
    $('pano_m_flat').setAttribute('aria-pressed', 'true');

    $('pano_cancel').hidden = false; $('pano_prog_ov').hidden = false; $('pano_empty').hidden = true;
    $('pano_bar_fill').style.width = '3%';
    setBadge('Slit-Scan: Positioning…', 'warn');

    const prevMode = sMode;
    let hdStopped = false;
    const releaseHd = () => {
      if (hdStopped) return;
      hdStopped = true;
      st.useHd = false;
      sMode = prevMode;
      syncMedia();
    };
    let useVideo = false;
    if (wantHd) {
      sMode = 'hd'; syncMedia();
      $('pano_prog_t').textContent = 'Warming up 1280×720 HD stream for continuous slit-scan…';
      const tw = Date.now();
      while (Date.now() - tw < 2600 && !st.abort) {
        const v = $('lvid');
        if (v && v.readyState >= 2 && v.videoWidth >= 640 && (Date.now() - vLast) < 1500) { useVideo = true; break; }
        await sleep(150);
      }
    }

    let sweepPollTimer = 0, sweepPollStop = false, scanErr = false;
    try {
      $('pano_prog_t').textContent = 'Moving to horizon sweep start edge…';
      $('pano_prog_sub').textContent = 'Pan ' + (startPan < 0 ? '-' : '+') + Math.round(st.panSpanDeg * 0.5) + '° · Horizon Tilt';
      const mv0 = await post('/api/ptz', { move: 'abs', pan: String(startPan), tilt: String(horizonTilt), speed: '0.72' }, 5000);
      if (!mv0.ok) throw new Error(mv0.error || 'PTZ start move failed');
      await waitPtzIdle(startPan, horizonTilt, 24000);
      if (st.abort) return;
      await sleep(420);
      if (st.abort) return;

      const sweepSpeed = useVideo ? '0.45' : '0.32';
      $('pano_prog_t').textContent = 'Continuous 355° slit-scan panning…';
      $('pano_prog_sub').textContent = 'Capturing undistorted center vertical strips live';
      setBadge('Slit-Scan: Panning…', 'warn');
      const mv1 = await post('/api/ptz', { move: 'abs', pan: String(endPan), tilt: String(horizonTilt), speed: sweepSpeed }, 5000);
      if (!mv1.ok) throw new Error(mv1.error || 'PTZ continuous pan failed');

      let curPan = startPan, lastFramePan = startPan, sawMoving = false, sweepDone = false;
      const pollStart = Date.now();
      const runSweepPoll = async () => {
        if (sweepPollStop || st.abort || sweepDone) return;
        const r = await get('/api/ptz/status', 3000);
        if (r && r.ok && !sweepPollStop && !st.abort) {
          curPan = Number(r.pan) || curPan;
          st.camPan = curPan; st.camTilt = Number(r.tilt) || horizonTilt; st.camKnown = true;
          if (r.moving === true) sawMoving = true;
          const frac = clamp(Math.abs(curPan - startPan) / Math.max(0.01, Math.abs(endPan - startPan)), 0, 1);
          $('pano_bar_fill').style.width = Math.max(8, Math.round(8 + frac * 84)) + '%';
          if ((sawMoving && r.moving === false) || frac >= 0.985 || (Date.now() - pollStart > 2200 && r.moving === false)) sweepDone = true;
        }
        if (!sweepPollStop && !st.abort && !sweepDone) {
          sweepPollTimer = setTimeout(runSweepPoll, 300);
        }
      };
      sweepPollTimer = setTimeout(runSweepPoll, 280);

      const lumaScratch = document.createElement('canvas');
      const frameScratch = document.createElement('canvas');
      const pvCanvas = document.createElement('canvas');
      let liveC = null, liveCtx = null, liveX = 0;
      let prevLuma = null, lastVidCt = -1;
      let baseFullW = 0, baseFullH = 0;
      const dxSamples = [];
      let signVotes = 0;
      const sweepT0 = Date.now(), maxSweepMs = 44000;

      while (!st.abort && !sweepDone && (Date.now() - sweepT0) < maxSweepMs) {
        let srcW = 0, srcH = 0, srcEl = null;
        if (useVideo) {
          const v = $('lvid');
          if (v && v.readyState >= 2 && v.videoWidth >= 320 && (Date.now() - vLast) < 2500) {
            const wt = Date.now();
            while (v.currentTime === lastVidCt && !st.abort && !sweepDone && Date.now() - wt < 160) await sleep(20);
            if (v.currentTime !== lastVidCt) {
              lastVidCt = v.currentTime;
              srcW = Math.min(1280, v.videoWidth);
              srcH = Math.round(srcW * v.videoHeight / v.videoWidth);
              if (frameScratch.width !== srcW || frameScratch.height !== srcH) { frameScratch.width = srcW; frameScratch.height = srcH; }
              frameScratch.getContext('2d').drawImage(v, 0, 0, srcW, srcH);
              srcEl = frameScratch;
            } else { await sleep(25); continue; }
          } else useVideo = false;
        }
        if (!useVideo) { const fr = await captureFrame(false); srcEl = fr.canvas; srcW = fr.w; srcH = fr.h; }
        if (!srcEl || st.abort) break;

        if (!baseFullW) { baseFullW = srcW; baseFullH = srcH; }
        else if (srcW !== baseFullW || srcH !== baseFullH) {
          srcEl = resizeFrameCanvas(srcEl, baseFullW, baseFullH);
          srcW = baseFullW; srcH = baseFullH;
        }

        const curLuma = extractSlitLuma(srcEl, lumaScratch);
        const focalPx = (srcW * 0.5) / Math.tan(st.hfovDeg * 0.5 * DEG);
        const dPanMotor = Math.abs(curPan - lastFramePan);
        const motorDx = dPanMotor * (st.panSpanDeg * 0.5) * DEG * focalPx;
        lastFramePan = curPan;

        let dxAuto = 0;
        if (prevLuma) {
          const est = estimateSlitShift(prevLuma, curLuma, srcW);
          if (est.score >= 0.45 && Math.abs(est.dxPx) >= 1.2) {
            dxAuto = Math.abs(est.dxPx); signVotes += est.dxPx >= 0 ? 1 : -1; dxSamples.push(dxAuto);
          } else if (motorDx >= 1.5) dxAuto = motorDx;
          else if (dxSamples.length) { const s = dxSamples.slice(-15).sort((a, b) => a - b); dxAuto = s[s.length >> 1]; }
          else dxAuto = Math.max(4, Math.round(srcW * 0.014));
        } else dxAuto = Math.max(4, Math.round(srcW * 0.014));
        prevLuma = curLuma;

        const rw = clamp(Math.min(256, srcW), 96, Math.min(256, srcW));
        const rx = Math.max(0, Math.floor((srcW - rw) * 0.5));
        const rib = document.createElement('canvas'); rib.width = rw; rib.height = srcH;
        rib.getContext('2d').drawImage(srcEl, rx, 0, rw, srcH, 0, 0, rw, srcH);
        st.slitFrames.push({ canvas: rib, rw, h: srcH, fullW: srcW, dxAuto, meanRgb: curLuma.meanRgb, pan: curPan });

        const sw = slitMode === 'auto' ? clamp(Math.round(dxAuto), 2, Math.min(rw - 2, Math.round(srcW * 0.16))) : clamp(Number(slitMode) || 8, 2, rw - 2);
        const osdCut = Math.max(12, Math.round(srcH * 0.08)), effH = srcH - osdCut;
        if (!liveC) {
          liveC = document.createElement('canvas'); liveC.width = 4096; liveC.height = effH;
          liveCtx = liveC.getContext('2d'); liveCtx.fillStyle = '#0b0d13'; liveCtx.fillRect(0, 0, liveC.width, liveC.height);
        } else if (liveX + sw > liveC.width && liveC.width < 8192) {
          const grown = document.createElement('canvas'); grown.width = Math.min(8192, liveC.width + 2048); grown.height = effH;
          const gctx = grown.getContext('2d'); gctx.fillStyle = '#0b0d13'; gctx.fillRect(0, 0, grown.width, grown.height);
          gctx.drawImage(liveC, 0, 0); liveC = grown; liveCtx = gctx;
        }
        if (liveX + sw <= liveC.width) {
          liveCtx.drawImage(rib, Math.floor((rw - sw) * 0.5), 0, sw, effH, liveX, 0, sw, effH);
          liveX += sw;
        }
        if (st.slitFrames.length === 1 || st.slitFrames.length % 2 === 0) {
          const pw = Math.max(16, liveX);
          if (pvCanvas.width !== pw || pvCanvas.height !== effH) { pvCanvas.width = pw; pvCanvas.height = effH; }
          pvCanvas.getContext('2d').drawImage(liveC, 0, 0, pw, effH, 0, 0, pw, effH);
          st.stripCanvas = pvCanvas; st.hasPano = true;
          $('pano_prog_sub').textContent = st.slitFrames.length + ' strips · ' + pw + '×' + effH + ' px · Pan ' + Math.round(curPan * st.panSpanDeg * 0.5) + '°';
          setBadge('Slit-Scan: ' + st.slitFrames.length + ' strips', 'warn');
          wake();
        }
        if (st.slitFrames.length >= 420) break;
      }

      sweepPollStop = true;
      if (sweepPollTimer) { clearTimeout(sweepPollTimer); sweepPollTimer = 0; }
      // Stop motor immediately if sweep exited early (frame cap or timeout) while still moving
      if (!sweepDone && !st.abort) {
        await post('/api/ptz', { move: 'stop' }, 3000).catch(() => {});
      }
      // Release HD WebSocket BEFORE CPU-heavy stitching!
      releaseHd();
      st.slitFlowSign = signVotes < 0 ? -1 : 1;

      if (st.slitFrames.length >= 2) {
        $('pano_prog_t').textContent = 'Running OpenCV WASM Slit-Scan stitcher…';
        $('pano_bar_fill').style.width = '90%';
        await sleep(30);
        await runSlitRestitch();
        $('pano_bar_fill').style.width = '100%';
      } else if (!st.abort) {
        sayPano('Slit-scan stopped before enough strips were captured.', true);
      }
    } catch (e) {
      scanErr = true;
      if (!st.abort) {
        sayPano('Slit-scan interrupted: ' + (e && e.message ? e.message : 'network error'), true);
        setBadge('Scan error', 'err');
      }
    } finally {
      sweepPollStop = true;
      if (sweepPollTimer) { clearTimeout(sweepPollTimer); sweepPollTimer = 0; }
      releaseHd();
      if (st.abort) {
        await post('/api/ptz', { move: 'stop' }, 3000).catch(() => {});
        sayPano('Slit-scan cancelled' + (st.hasPano ? ' — partial strip kept.' : '.'));
        setBadge(st.hasPano ? 'Partial Slit-Scan' : 'Ready to scan', st.hasPano ? 'ok' : '');
      } else if (!scanErr && curView === 'pano' && myGen === st.scanGen) {
        $('pano_prog_t').textContent = 'Returning camera to starting position…';
        $('pano_prog_sub').textContent = 'Waiting for PTZ gimbal to settle';
        await sleep(300);
        if (!st.abort && curView === 'pano' && myGen === st.scanGen) {
          const rh = await post('/api/ptz', { move: 'abs', pan: origPan.toFixed(3), tilt: origTilt.toFixed(3), speed: '0.5' }, 5000).catch(() => ({}));
          if (rh && rh.ok && !st.abort) await waitPtzIdle(origPan, origTilt, 24000);
        }
      }
      if (prevLens !== null && prevLens !== 0) {
        await post('/api/hw', { cmd: 'lens', val: String(prevLens) }, 4000).catch(() => {});
        if (typeof loadHw === 'function') loadHw();
      }
      st.scanning = false;
      st.abortCtrl = null;
      $('pano_cancel').hidden = true;
      $('pano_prog_ov').hidden = true;
      setScanUiLocked(false);
      if (!st.hasPano) $('pano_empty').hidden = false;
    }
  }

  async function pollCamPos() {
    if (curView !== 'pano' || st.scanning || st.pollBusy || document.hidden || Date.now() < authBackoffUntil) return;
    st.pollBusy = true;
    try {
      const r = await get('/api/ptz/status', 3500);
      if (!r || !r.ok) return;
      st.camPan = Number(r.pan) || 0; st.camTilt = Number(r.tilt) || 0;
      st.camKnown = true;
      st.camCalibrated = r.ptz_calibrated !== false;
      if (typeof r.pan_span_deg === 'number' && r.pan_span_deg > 30) st.panSpanDeg = r.pan_span_deg;
      if (typeof r.tilt_span_deg === 'number' && r.tilt_span_deg > 15) st.tiltSpanDeg = r.tilt_span_deg;
      if (typeof r.tilt_zero_pitch_deg === 'number') st.tiltZeroPitchDeg = r.tilt_zero_pitch_deg;
      $('pano_cal_btn').hidden = st.camCalibrated;
      wake();
    } finally {
      st.pollBusy = false;
      if (curView === 'pano') {
        clearTimeout(st.pollTimer);
        st.pollTimer = setTimeout(pollCamPos, 2500);
      }
    }
  }

  async function loadSaved() {
    const rec = await idbLoad();
    if (!rec || !rec.blob) return;
    const loadImgBlob = async b => {
      const url = URL.createObjectURL(b);
      try {
        const im = await new Promise((res, rej) => { const img = new Image(); img.onload = () => res(img); img.onerror = rej; img.src = url; });
        const c = document.createElement('canvas'); c.width = im.naturalWidth; c.height = im.naturalHeight;
        c.getContext('2d').drawImage(im, 0, 0);
        return c;
      } finally { URL.revokeObjectURL(url); }
    };
    try {
      const c = await loadImgBlob(rec.blob);
      const sc = rec.stripBlob ? await loadImgBlob(rec.stripBlob) : null;
      const fc = rec.flatBlob ? await loadImgBlob(rec.flatBlob) : null;
      st.meta = rec.meta || { w: c.width, h: c.height };
      if (st.meta.hfov) { st.hfovDeg = st.meta.hfov; $('pano_hfov').value = String(st.hfovDeg); $('pano_hfov_v').textContent = st.hfovDeg + '°'; }
      if (typeof st.meta.k1 === 'number') { st.k1 = st.meta.k1; $('pano_k1').value = st.k1.toFixed(2); $('pano_k1_v').textContent = st.k1.toFixed(2); }
      if (st.meta.mount) { st.mount = st.meta.mount; $('pano_mount').value = st.mount; }
      const when = st.meta.ts ? new Date(st.meta.ts).toLocaleString() : 'previous session';
      if (sc && st.meta.isSlit) {
        st.mode = 'flat';
        $('pano_m_sphere').setAttribute('aria-pressed', 'false');
        $('pano_m_flat').setAttribute('aria-pressed', 'true');
        applyStitchedResult({ canvas: c, stripCanvas: sc, w: c.width, h: c.height },
          'Loaded saved Slit-Scan strip (' + (st.meta.shots || '?') + ' strips · ' + sc.width + '×' + sc.height + ' · ' + when + ')', false);
        setBadge('Slit-Scan Saved (' + sc.width + '×' + sc.height + ')', 'ok');
      } else {
        applyStitchedResult({ canvas: c, flatCropCanvas: fc, w: c.width, h: c.height, cropLatTop: st.meta.cropLatTop, cropLatBot: st.meta.cropLatBot },
          'Loaded saved room panorama (' + (st.meta.engine || 'Saved') + ' · ' + (st.meta.shots || '?') + ' shots · ' + c.width + '×' + c.height + ' · ' + when + ')', false);
        setBadge('360° Saved (' + c.width + '×' + c.height + ')', 'ok');
      }
    } catch (_) {}
  }

  function wireEvents() {
    if (st.inited) return;
    st.inited = true;
    const glCanvas = $('pano_gl');
    glCanvas.addEventListener('webglcontextlost', e => {
      e.preventDefault();
      st.gl = null; st.glLost = true;
      wake();
    });
    glCanvas.addEventListener('webglcontextrestored', () => {
      st.glLost = false;
      if (initWebGL()) { st.texDirty = true; wake(); }
    });
    window.addEventListener('pagehide', () => {
      if (st.scanning) {
        st.abort = true;
        if (st.abortCtrl) { try { st.abortCtrl.abort(); } catch (_) {} }
        post('/api/ptz', { move: 'stop' }, 2000).catch(() => {});
      }
    });
    initWebGL();
    updateCvPill();

    const stage = $('pano_stage');
    stage.addEventListener('pointerdown', e => {
      if (!st.hasPano || e.target.closest('button')) return;
      stage.setPointerCapture(e.pointerId);
      st.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (st.pointers.size === 1) {
        st.dragging = true; st.dragMoved = false;
        st.lastX = e.clientX; st.lastY = e.clientY;
        st.velYaw = 0; st.velPitch = 0;
        stage.classList.add('drag');
      } else if (st.pointers.size === 2) {
        const pts = Array.from(st.pointers.values());
        st.pinchDist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
      }
      wake();
    });
    stage.addEventListener('pointermove', e => {
      if (!st.pointers.has(e.pointerId)) return;
      st.pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (st.pointers.size === 2) {
        const pts = Array.from(st.pointers.values());
        const d = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y);
        if (st.pinchDist > 0) st.fov = clamp(st.fov * (st.pinchDist / Math.max(10, d)), 35, 105);
        st.pinchDist = d;
        wake(); return;
      }
      if (!st.dragging) return;
      const dx = e.clientX - st.lastX, dy = e.clientY - st.lastY;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 2) st.dragMoved = true;
      st.lastX = e.clientX; st.lastY = e.clientY;
      if (st.mode === 'flat') {
        const fr = $('pano_2d')._flatRect;
        if (fr && fr.wideStrip && st.flatZoom > 1.01) {
          st.flatPanX = clamp(st.flatPanX - dx / Math.max(200, stage.clientWidth * st.flatZoom), 0, 1);
          wake();
        }
        return;
      }
      const scale = st.fov / Math.max(240, stage.clientHeight);
      const dYaw = -dx * scale, dPitch = dy * scale;
      st.yaw = wrapDeg(st.yaw + dYaw);
      st.pitch = clamp(st.pitch + dPitch, -82, 82);
      st.velYaw = dYaw * 0.65; st.velPitch = dPitch * 0.65;
      wake();
    });
    function endPtr(e) {
      st.pointers.delete(e.pointerId);
      if (st.pointers.size < 2) st.pinchDist = 0;
      if (st.pointers.size === 1) {
        const rem = st.pointers.values().next().value;
        if (rem) { st.lastX = rem.x; st.lastY = rem.y; }
      }
      if (st.pointers.size === 0) { st.dragging = false; stage.classList.remove('drag'); }
    }
    stage.addEventListener('pointerup', endPtr);
    stage.addEventListener('pointercancel', endPtr);
    stage.addEventListener('lostpointercapture', endPtr);
    stage.addEventListener('wheel', e => {
      if (!st.hasPano) return;
      if (st.mode === 'flat') {
        const fr = $('pano_2d')._flatRect;
        if (fr && fr.wideStrip) {
          e.preventDefault();
          st.flatZoom = clamp(st.flatZoom * (e.deltaY < 0 ? 1.15 : 0.87), 1, 6);
          wake();
        }
        return;
      }
      e.preventDefault();
      st.fov = clamp(st.fov + e.deltaY * 0.05, 35, 105);
      wake();
    }, { passive: false });
    stage.addEventListener('dblclick', e => {
      if (!st.hasPano || st.scanning || st.dragMoved || e.target.closest('button')) return;
      const ang = screenToAngles(e.clientX, e.clientY);
      aimCameraTo(ang.yaw, ang.pitch);
    });
    stage.addEventListener('keydown', e => {
      if (!st.hasPano) return;
      if (e.key === 'ArrowLeft')  { st.yaw = wrapDeg(st.yaw - 6); wake(); e.preventDefault(); }
      else if (e.key === 'ArrowRight') { st.yaw = wrapDeg(st.yaw + 6); wake(); e.preventDefault(); }
      else if (e.key === 'ArrowUp')    { st.pitch = clamp(st.pitch + 5, -82, 82); wake(); e.preventDefault(); }
      else if (e.key === 'ArrowDown')  { st.pitch = clamp(st.pitch - 5, -82, 82); wake(); e.preventDefault(); }
      else if (e.key === '+' || e.key === '=') { st.fov = clamp(st.fov - 5, 35, 105); wake(); }
      else if (e.key === '-') { st.fov = clamp(st.fov + 5, 35, 105); wake(); }
      else if (e.key === 'r' || e.key === 'R') { st.yaw = 0; st.pitch = 10; st.fov = 76; wake(); }
    });
    window.addEventListener('resize', () => { if (curView === 'pano') wake(); });

    $('pano_m_sphere').onclick = () => {
      st.mode = 'sphere';
      $('pano_m_sphere').setAttribute('aria-pressed', 'true');
      $('pano_m_flat').setAttribute('aria-pressed', 'false');
      wake();
    };
    $('pano_m_flat').onclick = () => {
      st.mode = 'flat'; st.spin = false;
      $('pano_spin').setAttribute('aria-pressed', 'false');
      $('pano_m_sphere').setAttribute('aria-pressed', 'false');
      $('pano_m_flat').setAttribute('aria-pressed', 'true');
      wake();
    };
    $('pano_aim').onclick = () => aimCameraTo(st.yaw, st.pitch);
    $('pano_spin').onclick = () => {
      if (st.mode !== 'sphere') $('pano_m_sphere').click();
      st.spin = !st.spin;
      $('pano_spin').setAttribute('aria-pressed', st.spin ? 'true' : 'false');
      wake();
    };
    $('pano_reset').onclick = () => { st.yaw = 0; st.pitch = 10; st.fov = 76; st.velYaw = 0; st.velPitch = 0; st.flatZoom = 1; st.flatPanX = 0.5; wake(); };
    $('pano_full').onclick = () => {
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      else if (stage.requestFullscreen) stage.requestFullscreen().catch(() => {});
    };

    const syncSlitUi = () => { $('pano_slit_row').hidden = $('pano_preset').value !== 'slit'; };
    $('pano_preset').onchange = syncSlitUi;
    syncSlitUi();
    $('pano_slit_w').onchange = () => { if (st.isSlit && st.slitFrames.length >= 2) runSlitRestitch(); };
    $('pano_start').onclick = startScan;
    $('pano_start_hero').onclick = startScan;
    const doCancel = () => {
      st.abort = true;
      if (st.abortCtrl) { try { st.abortCtrl.abort(); } catch (_) {} }
    };
    $('pano_cancel').onclick = doCancel;
    $('pano_cancel_ov').onclick = doCancel;
    $('pano_cal_btn').onclick = async () => {
      if (st.scanning) return;
      $('pano_cal_btn').disabled = true;
      try {
        const r = await post('/api/ptz/calibrate', { action: 'start' });
        sayPano(r.ok ? 'PTZ calibration started (~23 s) — scan once calibration completes.' : (r.error || 'Calibration failed'), !r.ok);
      } finally {
        $('pano_cal_btn').disabled = false;
      }
    };

    $('pano_cv_engine').onchange = () => {
      if ($('pano_cv_engine').value === 'auto' && st.cvState === 'offline') st.cvState = 'idle';
      updateCvPill();
      if (!st.scanning && (st.shots.length || st.slitFrames.length >= 2)) runRestitch(false, false);
    };
    $('pano_hfov').oninput = () => { st.hfovDeg = Number($('pano_hfov').value) || 66; $('pano_hfov_v').textContent = st.hfovDeg + '°'; };
    $('pano_hfov').onchange = () => { if (st.shots.length || st.slitFrames.length >= 2) runRestitch(false, false); };
    $('pano_k1').oninput = () => { st.k1 = Number($('pano_k1').value); $('pano_k1_v').textContent = st.k1.toFixed(2); };
    $('pano_k1').onchange = () => { if (st.shots.length || st.slitFrames.length >= 2) runRestitch(false, false); };
    $('pano_mount').onchange = () => { st.mount = $('pano_mount').value; if (st.shots.length || st.slitFrames.length >= 2) runRestitch(false, false); else wake(); };
    for (const sid of ['pano_align', 'pano_expo', 'pano_multiband']) {
      $(sid).onclick = () => { toggleSw(sid); if (st.shots.length || st.slitFrames.length >= 2) runRestitch(false, false); };
    }
    $('pano_crop').onclick = () => { toggleSw('pano_crop'); wake(); };
    $('pano_restitch').onclick = () => runRestitch(false, false);

    $('pano_dl_jpg').onclick = async () => {
      if (!st.equiCanvas) return;
      try {
        const rawBlob = await canvasToBlob(st.equiCanvas, 'image/jpeg', 0.92);
        const rawBytes = new Uint8Array(await rawBlob.arrayBuffer());
        const gpanoBytes = injectGPanoXmp(rawBytes, st.equiCanvas.width, st.equiCanvas.height);
        const outBlob = new Blob([gpanoBytes], { type: 'image/jpeg' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(outBlob);
        a.download = (st.isSlit ? 'room-slitscan-360-' : 'room-360-') + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-') + '.jpg';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        toast('Downloaded 360° Street View JPEG (GPano XMP)');
      } catch (e) { sayPano('JPEG export failed', true); }
    };
    $('pano_dl_png').onclick = async () => {
      const targetC = activeFlatCanvas();
      if (!targetC) return;
      try {
        const blob = await canvasToBlob(targetC, 'image/png');
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = (st.isSlit ? 'room-slitscan-strip-' : 'room-panorama-') + new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-') + '.png';
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        toast('Downloaded Flat Panorama PNG (' + targetC.width + '×' + targetC.height + ')');
      } catch (e) { sayPano('PNG export failed', true); }
    };
    $('pano_clear').onclick = async () => {
      if (st.scanning || st.stitching) return;
      await idbClear();
      st.shots = []; st.slitFrames = []; st.isSlit = false; st.stripCanvas = null; st.flatCropCanvas = null; st.equiCanvas = null; st.hasPano = false; st.meta = null; _s2dSrc = null; st.flatZoom = 1; st.flatPanX = 0.5;
      st.spin = false; $('pano_spin').setAttribute('aria-pressed', 'false');
      st.cropLatTop = 90; st.cropLatBot = -90;
      renderStrip();
      $('pano_empty').hidden = false; $('pano_hint').hidden = true;
      $('pano_aim').disabled = true; $('pano_spin').disabled = true; $('pano_reset').disabled = true;
      $('pano_dl_jpg').disabled = true; $('pano_dl_png').disabled = true; $('pano_clear').disabled = true; $('pano_restitch').disabled = true;
      $('pano_meta').textContent = 'Saved panorama cleared from browser storage.';
      setBadge('Ready to scan', '');
      renderHud();
      toast('Cleared saved room panorama');
    };

    loadSaved();
  }

  function onEnter() {
    wireEvents();
    clearTimeout(st.pollTimer);
    st.pollTimer = 0;
    pollCamPos();
    wake();
  }

  function onLeave() {
    if (st.pollTimer) { clearTimeout(st.pollTimer); st.pollTimer = 0; }
    if (st.rafId) { cancelAnimationFrame(st.rafId); st.rafId = 0; }
    if (st.scanning) {
      st.abort = true;
      if (st.abortCtrl) { try { st.abortCtrl.abort(); } catch (_) {} }
      post('/api/ptz', { move: 'stop' }, 2500).catch(() => {});
    } else if (!st.stitching && (st.shots.length || st.slitFrames.length)) {
      // Release heavy raw capture canvases on view exit (rendered panorama stays cached)
      st.shots = []; st.slitFrames = [];
      renderStrip();
      $('pano_restitch').disabled = true;
    }
  }

  return {
    onEnter, onLeave, startScan,
    isScanning: () => !!(st.scanning || st.stitching),
    wantsHdVideo: () => st.scanning && st.useHd,
    // Expose helper for automated verification
    _debug: () => ({
      hasPano: st.hasPano, scanning: st.scanning, stitching: st.stitching, mode: st.mode, isSlit: st.isSlit, cvState: st.cvState,
      shots: st.shots.length, slitFrames: st.slitFrames.length,
      yaw: st.yaw, pitch: st.pitch, fov: st.fov, hfovDeg: st.hfovDeg, k1: st.k1,
      panSpanDeg: st.panSpanDeg, tiltSpanDeg: st.tiltSpanDeg,
      cropLatTop: st.cropLatTop, cropLatBot: st.cropLatBot,
      hasGl: !!st.gl,
      w: st.equiCanvas ? st.equiCanvas.width : 0, h: st.equiCanvas ? st.equiCanvas.height : 0,
      flatW: st.flatCropCanvas ? st.flatCropCanvas.width : 0, flatH: st.flatCropCanvas ? st.flatCropCanvas.height : 0,
      stripW: st.stripCanvas ? st.stripCanvas.width : 0, stripH: st.stripCanvas ? st.stripCanvas.height : 0,
      meta: st.meta, injectGPanoXmp, sha256Hex,
      // Export canvases as dataURL for visual Playwright audits
      exportEqui: () => st.equiCanvas ? st.equiCanvas.toDataURL('image/jpeg', 0.92) : null,
      exportFlat: () => { const c = activeFlatCanvas(); return c ? c.toDataURL('image/jpeg', 0.92) : null; },
      _crashWorkerForTest: () => { if (st.cvWorker) st.cvWorker.dispatchEvent(new ErrorEvent('error', { message: 'simulated worker crash' })); else resetCvWorker('simulated worker crash'); },
    }),
  };
})();
"""

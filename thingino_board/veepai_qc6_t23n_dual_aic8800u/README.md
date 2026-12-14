# Thingino Board Profile: VStarcam / VeePai O-KAM QC6 (`veepai_qc6_t23n_dual_aic8800u`)

Ready-to-drop-in board profile for [`thingino-firmware`](https://github.com/themactep/thingino-firmware) , preconfigured for the open-source **[`Lu-Fi/open-tx-isp`](https://github.com/Lu-Fi/open-tx-isp)** + **[`Lu-Fi/openimp`](https://github.com/Lu-Fi/openimp)** ISP/encoder stack (`BR2_PACKAGE_THINGINO_ISP_OPEN=y`, `BR2_PACKAGE_OPEN_TX_ISP=y`, `BR2_PACKAGE_OPENIMP=y`).

## Usage
```bash
cp -r thingino_board/veepai_qc6_t23n_dual_aic8800u \
      <thingino-firmware-dir>/configs/cameras-exp/
cd <thingino-firmware-dir>
make BOARD=veepai_qc6_t23n_dual_aic8800u
```

## Dual-Lens `open-tx-isp` Patch & Hardware Notes
- **Dual-Lens MIPI Switch (`PA07 / GPIO 7`):** Apply `patches/patch_open_tx_isp_t23.py` to `open-tx-isp/driver/t23/tx_isp_t23_core.c` so `tx-isp-t23.ko` exposes `mipi_switch_gpio=7` and live runtime `/sys/module/tx_isp_t23/parameters/mipi_active_lens` (`0` / `1`).
- **Sensor Pair Selection:** Stock ROM supports both **dual `OS02N10`/`OS02N10S1`** (`0x3C`/`0x3D`) and **dual `GC1084`/`GC1084S1`** (`0x37`/`0x3F`) with `reset_gpio=18`. If your unit has dual `GC1084` soldered instead of `OS02N10`, change `BR2_SENSOR_1_NAME`/`BR2_SENSOR_2_NAME` in `veepai_qc6_t23n_dual_aic8800u_defconfig` to `"gc1084"` / `"gc1084s1"`.
- **TMI8150B I2C PTZ + IR-Cut:** `I2C-2` (`SDA=52`, `SCL=53`, addr `0x20`, chip ID `0x1D=0x53`), controlled via `src/t23_ptz/t23_ptz.c` and `t23_hw.c` (GPL-2.0-or-later).
- **Standalone Open-Source Image:** For a drop-in 8 MiB flash image preserving stock `mtd0`/`mtd1`/`mtd5` with `open-tx-isp`, `openimp` (native Helix, zero OEM `libimp.so`), and strict LAN-only hardening, see [`README.md`](../../README.md).

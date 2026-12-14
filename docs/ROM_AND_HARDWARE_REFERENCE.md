# Complete ROM, Magic Numbers, GPIO, I2C Motor, Dual-Sensor & Hardware Settings Reference

**Target Hardware:** VStarcam / VeePai **O-KAM QC6** Dual-Lens PTZ IP Camera (`PID: VP080S-JB7A2-XJG`, SDK tag `t23_Ingenic-SDK-T23-1.0.1-20230630-NS-v9-qc6-v8-8800-v7`)  
**SoC:** Ingenic XBurst **T23N** (`MIPS32_R1`, `xburst1`, 64 MiB DDR2 — `mem=42M@0x0`, `rmem=22M@0x2A00000`)  
**Flash:** XMC **`XM25QH64C`** (JEDEC `20 40 17`, 64 Mbit / 8,388,608 bytes, 2.3V–3.6V; reads cleanly in-circuit at `1.8V`)  
**Baseline ROM SHA-256:** `ec8af6d960b32ebdd8d3766855ef43e778e2f65357aa18d9338d794b13b14a4c`

---

## 1. SPI NOR Flash Partition Map & Boot Chain

### 1.1 MTD Partition Table (`jz_sfc`)
Kernel command line (`bootargs` in `mtd0` @ `0x02FB44`):
```text
console=ttyS1,115200n8 quiet mem=42M@0x0 rmem=22M@0x2A00000 init=/linuxrc rootfstype=squashfs root=/dev/mtdblock2 rw mtdparts=jz_sfc:256k(boot),1376k(kernel),3136k(root),2976k(system),192k(www),256k(param),8m@0(all)
```
U-Boot boot command (`bootcmd` @ `0x02FC25`):
```text
sf probe;sf read 0x80600000 0x40000 0x200000; bootm 0x80600000
```

| MTD | Name | Start Offset | End Offset | Size | Format / Compression | Used / Free | SHA-256 (first 16 hex) |
|---|---|---|---|---|---|---|---|
| `mtd0` | `boot` | `0x000000` | `0x040000` | 256 KiB | Ingenic SPL + U-Boot `2013.07` (Jan 20 2025) + default env | ~240 KiB used (`0x3C000..0x3FFFF` zeroed) | `101d082af8846d6f` |
| `mtd1` | `kernel` | `0x040000` | `0x198000` | 1,376 KiB | uImage (`0x27051956`, LZMA `comp=3`, `Linux-3.10.14__isvp_pike_1.0__`) | `1,335,842 B` used (`73,150 B` free) | `eddd33d361bd19d0` |
| `mtd2` | `root` | `0x198000` | `0x4A8000` | 3,136 KiB | SquashFS 4.0 XZ (`bsz=65536`, 395 inodes) | `3,108,584 B` used (`102,680 B` free) | `63c68e437750740f` |
| `mtd3` | `system` | `0x4A8000` | `0x790000` | 2,976 KiB | SquashFS 4.0 XZ (`bsz=65536`, 40 inodes) | `2,802,926 B` used (`244,498 B` free) | `077e995ed51c4bcb` |
| `mtd4` | `www` | `0x790000` | `0x7C0000` | 192 KiB | SquashFS 4.0 XZ (`bsz=65536`, 44 inodes) | `64,614 B` used (`131,994 B` free) | `db894df2a0fc3be0` |
| `mtd5` | `param` | `0x7C0000` | `0x800000` | 256 KiB | Dual-copy `PCAM` NVS (`0x7C0000` & `0x7E0000`, 64 KiB used each) + `open-t23-dual` `T23P` A/B slots (`0x7D0000` & `0x7F0000`) | `42,410 B` factory PCAM per copy; `64 KiB` × 2 free for `T23P` | `552504c62bbcfc30` |
| `mtd6` | `all` | `0x000000` | `0x800000` | 8,192 KiB | Full-chip alias (`8m@0`) | Full 8 MiB | `ec8af6d960b32ebdd8d37668...` |

### 1.2 U-Boot Default Environment & Hardware Write-Lock (`sfc_lock`)
- **U-Boot Defaults (`0x02FB44`):** `bootdelay=1`, `baudrate=115200`, `ethaddr=00:d0:d0:00:95:27`, `ipaddr=192.168.1.126`, `serverip=192.168.1.101`, `gatewayip=192.168.1.1`, `netmask=255.255.255.0`, `b0_crc=0x5670d044`.
- **Kernel uImage Header (`0x040000`):** Magic `0x27051956`, Load `0x80010000`, Entry `0x80322F50`, Arch `5` (MIPS), OS `5` (Linux), Type `2` (Kernel), Comp `3` (LZMA), Decompressed `vmlinux.bin` = `4,093,012` bytes.
- **XMC `XM25QH64C` Flash Write-Protection (`/usr/sbin/sfc_lock`):**
  - Stock `/etc/init.d/rcS` runs `/usr/sbin/sfc_lock lock` on every boot.
  - Opens `/dev/jz_sfc` and sends ioctl `1` (`lock`: sets XM25QH64C status register BP bits protecting the lower half `0x000000`–`0x3FFFFF`, i.e., `mtd0`, `mtd1`, and lower `mtd2`) or ioctl `2` (`unlock`: clears BP bits before OTA).
  - **Crucial for T48 & OTA Flashing:** Clear XM25QH64C status-register BP bits (`WREN 0x06` + `WRSR 0x01 0x00`, or `sfc_lock unlock` on live Linux) before erasing/writing `mtd2` or lower flash!

---

## 2. All Binary Magic Numbers & File Formats

### 2.1 Ingenic T23 SPL Header (`mtd0` @ `0x000000`)
| Offset | Bytes (Hex) | Meaning |
|---|---|---|
| `0x0000` | `06 05 04 03 02 55 AA 55 AA` | Ingenic T23 SFC NOR boot ROM magic signature |
| `0x0009` | `17 00 00` | SPI flash parameters / boot config |
| `0x000C` | `C0 2A 00 00` | SPL length (`0x2AC0` = 10,944 B) |
| `0x006800` | U-Boot stage-2 starts (`~26 KiB` offset) | Relocated U-Boot 2013.07 |

### 2.2 `mtd5` `PCAM` Dual-Copy NVS Format (`0x7C0000` Primary & `0x7E0000` Mirror)
Decoded and CRC-verified 100% by [decode_rom.py](../tools/decode_rom.py):
- **CRC-32 Algorithm:** Reflected IEEE 802.3 (`poly = 0xEDB88320`), **`init = 0x00000000`**, **`xorout = 0x00000000`** (raw `crc32`, NOT standard zlib inverted init/xor).
- **Container Header (2,304 bytes = `0x0000..0x08FF`):**
  - `0x0000` (`4 B`): Magic `0x4D414350` (`"PCAM"`)
  - `0x0004` (`u32 LE`): `total_size = 0x00020000` (131,072 B = 128 KiB per copy)
  - `0x0008` (`u32 LE`): `use_size = 0x00009CAA` (40,106 B currently used)
  - `0x000C..0x08FB`: Array of up to 143 item descriptors (`16 B` each, terminated by zero entry):
    ```c
    struct pcam_nvs_item {
        uint32_t offset_primary; // Offset within Copy A (starts at 0x00900)
        uint32_t offset_backup;  // Offset within mtd5 Copy B (offset_primary + 0x20000)
        uint32_t length;         // Byte length of "key\0" + value payload
        uint32_t crc32;          // Raw IEEE CRC-32 (init=0, xorout=0) over `length` bytes
    };
    ```
  - `0x08FC` (`u32 LE`): Header CRC-32 over bytes `0x0000..0x08FB` (`0x9829AB42` — verified OK).
- **Payload Region (`0x0900..0x1FFFF`):** Concatenated `key\0` + raw/JSON value blobs:

| Slot | Key | Offset (Copy A) | Len | Verified Value / Meaning |
|---|---|---|---|---|
| 0 | `app_param` | `0x00900` | 18,858 B | Primary runtime config struct (18,848 B): NTP servers (`time.nist.gov`, `ntp.ntsc.ac.cn`, `ntp.aliyun.com`), default creds (`admin`/`888888`), Wi-Fi/LAN defaults (`WIFICAM`, `TEST*001`, `192.168.1.126`), `veepai-dev.eye4.cn` |
| 1 | `LPC-CFG` | `0x052AA` | 36 B | Low-power controller config (`7 x u32`: `[0, 0, 5, 0, 1, 0, 0]`) |
| 2 | `PIR-CFG` | `0x052CE` | 36 B | PIR sensor config (`7 x u32`: `[0, 1, 0, 0, 0, 1, 0]`) |
| 3 | `vp_version` | `0x052F2` | 24 B | `"20.211.109.8"` |
| 4 | `AIC8800_BLE_MAC` | `0x0530A` | 22 B | 6-byte binary BLE MAC (stored little-endian) |
| 5 | `dashboard_list` | `0x05320` | 1,223 B | Binary preset/dashboard table (1,208 B) |
| 6 | `fac_hw_config` | `0x057E7` | 618 B | JSON hardware capability & motor calibration descriptor (see §5) |
| 7 | `app_param_back` | `0x05A51` | 18,863 B | Shadow backup copy of `app_param` |
| 8 | `fac_order_config` | `0x0A400` | 374 B | JSON default timezone, mirror, SD recording, audio gains & WebRTC AEC config (see §5) |
| 9 | `VP_DEV_ID` | `0x0A576` | 24 B | Factory unique cloud device ID (redacted in public docs) |
| 10 | `VP_DEV_KEY` | `0x0A58E` | 28 B | Factory unique 16-hex cloud key (redacted in public docs) |

#### 2.2.1 `open-t23-dual` On-Board SPI NOR Persistence (`mtd5` `T23P` Atomic A/B Slots)
In the stock `mtd5` (`256 KiB`, `XM25QH64C` verified `erasesize = 32,768 B` / `32 KiB`, upper 4 MiB always unlocked and untouched by OTA), each `PCAM` copy uses only `42,410 B` (`0x00000..0x0A5A9` and `0x20000..0x2A5A9`), leaving two `64 KiB` (`2 × 32 KiB` erase-block aligned) regions 100% erased (`0xFF`). `t23-persist` stores user settings atomically across these two unused halves without ever erasing or modifying factory `PCAM` Copy A or Copy B:

| `mtd5` Offset | Flash Address | Size | Owner / Mutability | Contents |
|---|---|---|---|---|
| `0x00000..0x0FFFF` | `0x7C0000..0x7CFFFF` | 64 KiB | **Factory `PCAM` Copy A (Read-Only)** | Untouched OEM hardware/calibration NVS (`42,410 B` used) |
| `0x10000..0x1FFFF` | `0x7D0000..0x7DFFFF` | 64 KiB | **`t23-persist` Slot A (R/W, A/B)** | 32-byte `T23P` v1 header + sorted TLV payload (`<= 65,504 B`) |
| `0x20000..0x2FFFF` | `0x7E0000..0x7EFFFF` | 64 KiB | **Factory `PCAM` Copy B (Read-Only)** | Untouched OEM mirror NVS (`42,410 B` used) |
| `0x30000..0x3FFFF` | `0x7F0000..0x7FFFFF` | 64 KiB | **`t23-persist` Slot B (R/W, A/B)** | Ping-pong alternate slot for power-fail-safe updates |

- **Header Format (`32 B` LE):** `magic = 0x50333254` (`"T23P"`), `version = 1`, `seq` (monotonically increasing `u32`), `payload_len` (`<= 65,504 B`), `payload_crc32` (standard IEEE CRC-32), `flags = 0`, `reserved = 0`, `header_crc32` (IEEE CRC-32 over bytes `0..27`).
- **Power-Fail & Wear-Leveling Rules:** Writes always target the inactive slot (`MEMERASE` + write + full read-back & CRC verify); if the newly serialized deterministic archive matches the active slot byte-for-byte, the flash write is skipped. `t23-hwprobe` hashes only factory `PCAM` `0x00900..0x0FFFF` + 64 KiB virtual `0xFF` padding so `wlan0`'s derived MAC remains bit-for-bit identical before and after writing settings. `cctv-factory-reset` wipes only Slots A & B back to `0xFF`, restoring `mtd5` 100% byte-for-byte to factory state.

### 2.3 `www/sotfLimitParam.ini` (32-Byte Binary PTZ Soft-Limit Table)
| Offset | Type | Value | Meaning |
|---|---|---|---|
| `0x00` | `u32 LE` | `3383` (`0x00000D37`) | Soft limit parameter 0 |
| `0x04` | `u32 LE` | `12350` (`0x0000303E`) | Soft limit parameter 1 |
| `0x08` | `u32 LE` | `1245` (`0x000004DD`) | Soft limit parameter 2 |
| `0x0C..0x1F` | `5 x u32` | `0` | Reserved / padding |

---

## 3. Complete GPIO, Pinmux, I2C, PWM & Device-Node Map

Ingenic T23 GPIO numbering: `PA = 0..31`, `PB = 32..63`, `PC = 64..95`, `PD = 96..127` (`gpio = port * 32 + pin`).

| Subsystem | Pin / Bus | GPIO # | Source / Verification | Notes |
|---|---|---|---|---|
| **Dual-Sensor MIPI Switch** | `PA07` | **7** | `tx-isp-t23_double.ko` (`mipi_switch_gpio=7`) | Switches shared MIPI CSI-2 lanes between Lens 0 and Lens 1 (`isp_clk=153 MHz`, `isp_clka=416 MHz`) |
| **Sensor 0 Reset** | `PA18` | **18** | `sinfo.ko`, `sensor_gc1084_t23_double.ko`, `sensor_os02n10_t23_double.ko` | Active-low sensor reset (`reset_gpio`/`rst_gpio = 18`, shared rail; Sensor 1 uses `-1`) |
| **Sensor Powerdown** | — | **-1** | All 4 sensor `.ko` + `sinfo.ko` | Not connected / tied active on PCB (`pwdn_gpio = -1`) |
| **Sensor I2C Bus 0/1** | `I2C-0` / `I2C-1` | HW I2C | `sinfo.ko` (`i2c_num_max=2`, `i2c_adapter_nr=0`) | `GC1084`: `0x37` (s0) / `0x3F` (s1); `OS02N10`: `0x3C` (s0) / `0x3D` (s1); MCLK `27 MHz` (`0x019BFCC0`) |
| **Motor + IR-Cut I2C Bus 2** | `PB20` / `PB21` | **52 (SDA), 53 (SCL)** | `i2c-gpio.ko` (`iic_sda=52`, `iic_scl=53`) + `motor_iic.ko` (`i2c_get_adapter(2)`) | Bit-banged I2C-2 to **TMI8150B** @ 7-bit addr **`0x20`** (Chip ID reg `0x1D = 0x53`) |
| **IR-Cut Filter Coil** | I2C-2 `0x20` | TMI8150B regs `0x15`–`0x17` | `motor_iic.ko::tmi_ircut_control` (`cmd = 98` / `0x62`) | Driven directly by TMI8150B integrated H-bridge (`p1 = 1` idle, `2` day, `3` night, `4` brake; writes `reg 0x16 = p1 - 1`) |
| **Speaker Amplifier PA** | `PB31` | **63** | `audio.ko` (`spk_gpio=63`, `spk_level=1` active-high) | `vp_project` loads `audio.ko spk_gpio=-1 samplerate=16000` and toggles PA via `/dev/vp_gpio` |
| **MicroSD (`msc0`)** | `PB` 4-bit | `msc0-pb-4bit` (`CD=PB27/59`, `PWR=PB28/60`) | `vmlinux.bin` + O-KAM/Besder T23N family reference | 4-bit SDIO/MMC0, supports FAT32 & exFAT (`exfat.ko` + `nls_utf8.ko`) |
| **PWM Channels (IR/White/RGB LEDs)** | `tcu_chn0..2` | `pwm-jz.0`, `.1`, `.2` | `sample_pwm_hal.ko` (`/dev/pwm`) | `PB18` (50, white), `PB29` (61, IR 850nm) on O-KAM T23N family; `fac_hw_config` confirms RGB + White Floodlight + IR LED |
| **Wi-Fi / BLE Radio** | USB (`dwc2`) + PWR GPIO | `PB30` (62, active-low on O-KAM T23N) | `aic_load_fw.ko` + `aic8800_fdrv.ko` + `aic_btusb.ko` | **AIC8800DC / AIC8800D80** USB Wi-Fi 6 + BLE (`/addfs/wifi/`); `esp32_sdio.ko` also bundled as alternate build driver |
| **Serial Console (`ttyS1`)** | UART1 | `PB23`/`PB24` (`115200 8N1`) | `bootargs=console=ttyS1,115200n8` | Active Linux console & U-Boot prompt (`bootdelay=1`) |
| **ADC (Day/Night LDR)** | SARADC | `/dev/jz_adc_aux_0` | `vp_project` `/dev/jz_adc_aux_` | Ambient light sensor channel |
| **Physical Buttons** | Reset + Front Btn 1 + Front Btn 2 | **`PB26` (58)** Reset, **`PB22` (54)** Btn 1, **`PB19` (51)** Btn 2 | Verified on live hardware & stock disassembly (`tfUpgrade VA 0x408a5c`, `vp_project VA 0x41ff08`/`0x420500`) | All active-low (`0` = pressed, `1` = released); `fac_hw_config`: `DoorKey.Have=1`, `key_hang_up=1`, `one_key_call=1` |

---

## 4. Kernel Driver `ioctl` Magic Numbers & Register Protocols

### 4.1 `/dev/key_gpio` (`motor_iic.ko` — **TMI8150B** I2C Dual Stepper + IR-Cut)
Verified instruction-by-instruction from MIPS32 disassembly of `motor_iic.ko` (`iic motor driver e and f version:1.0 date:20250825`, `motor_probe` VA `0x1b0`, `motor_ioctl` VA `0x23a0`, `SendMotoCmd` VA `0x2114`, `init_gc6153` VA `0x4c`) and OEM `vp_project` (`vp_motor.c` VA `0x4ad500..0x4ae6b0`, `vp_ptz.c` VA `0x498600..0x4998b0`, privacy VA `0x41f198..0x41f274`):

- **Device Node:** `/dev/key_gpio` (`miscdevice.name = "key_gpio"` — kernel error string refers to `/dev/motor` historically).
- **I2C Target & Chip ID (`init_gc6153`):** Bit-banged I2C Bus `2` (`i2c-gpio.ko`, SDA=`PB20`/52, SCL=`PB21`/53), 7-bit address **`0x20`**. Reads reg **`0x1D`** and checks **`0x53`** (**TMI8150B**).
  - TMI8150B (`0x53`) init register sequence: `0x17=0x00` -> read `0x1D==0x53` -> `0x17=0x1F`, `0x12=0xC4`, `0x13=0x33`, `0x14=0x0F`, `0x00=0x10`, `0x01=0x00`, `0x09=0x10`, `0x0A=0x00`, `0x03=0x00`, `0x0C=0x00`, `0x02=0x04`, `0x0B=0x04`, `0x05=0x08`, `0x0E=0x08`, `0x06=0x22`, `0x0F=0x22`, `0x18..0x1B=0x00`, `0x17=0x0F`.
  - Angle counter readback (`VP_Xaxis_angel_read` / `VP_Yaxis_angel_read`): X reads regs **`0x1A`/`0x1B`**, Y reads regs **`0x18`/`0x19`**, divided by **`4`** (4 microsteps/step).
  - Motor coil voltage / torque (`reg 0x0A` X, `reg 0x01` Y): `torque=0` -> **`0x7F`** (100%, default), `torque=1` -> **`0x60`** (75%), `torque=2` -> **`0x40`** (50%).
- **TCU Timer (`motor_probe`):** `tcu_chn3`, clock divider `4`, full count **`9375`** (`0x249F`).
- **Probe Defaults (before `CMD 200..203`):** `H_max = 0x8000 (32768)`, `H_mid = 0x4000 (16384)`, `V_max = 0x4000 (16384)`, `V_mid = 0x2000 (8192)`, `h_cur = 0`, `v_cur = 0`, `speed = 5`, **`coordinate_turn_flag = 1`**, `torque = 0 (0x7F)`.
- **Speed Formula (`VP_Xaxis_motor_solution` / `VP_Yaxis_motor_manual_start`):**
  - Input `speed` in **`0..10`** (`10` = fastest, `1` = slowest). `inv = max(1, 10 - speed)`.
  - Base clock divider `S = 30 * inv + 215` (e.g. `speed=10` -> `245`, OEM default `speed=8` -> `275`, `speed=5` -> `365`, `speed=1` -> `485`), stepped through a 5-stage S-curve ramp `[S, 9S/10, 8S/10, 6S/10, 5S/10]` into regs `0x10`/`0x11` (X) and `0x07`/`0x08` (Y).
  - OEM `vp_project` (`VA 0x5f8a54..0x5f8a68`) floors/defaults manual PTZ speed to **`8`**, and uses **`10`** for `goto`/presets/homing/privacy.
- **Coordinate Inversion & Direction Polarity (`Moto.soft=1`, `HMotor.Dir=1`, `VMotor.Dir=1`):**
  - `CmdSetCoordinateTurn` (`CMD 212` / `0xD4`) has **inverted flag semantics**: `flag = 0` sets `dev->coordinate_turn_flag = 1` (probe default), whereas `flag = 1` sets `dev->coordinate_turn_flag = 0`!
  - Because QC6 `fac_hw_config` sets `Moto.soft = 1`, OEM `vp_ptz_start` (`VA 0x49982c`) **skips `CMD 212`** and leaves `coordinate_turn_flag = 1`.
  - Because `HMotor.Dir = 1` and `VMotor.Dir = 1`, OEM `vp_ptz_motor_cmd` (`VA 0x498d24..0x498e34`) swaps manual directional commands before ioctl: **User UP -> `CMD 2`** (`cur_y += steps`), **User DOWN -> `CMD 0`** (`cur_y -= steps`), **User LEFT -> `CMD 6`** (`cur_x -= steps`), **User RIGHT -> `CMD 4`** (`cur_x += steps`). This makes manual direction, `CmdPreCallSit` (`goto`), `motor_center` (`CMD 25`), and step readback (`0..6300`, `0..1800`) 100% consistent!
- **OEM Privacy Mode (`VA 0x41f198..0x41f274`, `privacy_pos = {direction: 0, offset: 700}`):**
  - **Enter privacy:** Temporarily expands `V_max` via `CMD 201` to **`1800 + 700 = 2500`**, then runs `CMD 127` (`CmdPreCallSit`) to **`(H_mid=3150, y=2500)`** at `speed = 10` so the lens physically tucks behind the housing.
  - **Exit privacy:** Moves back into `0..1800` **first** (before restoring `V_max`, avoiding premature kernel `v_cur` clamp), waits until `CMD 204` (`busy == 0`), then restores `CMD 201` (`V_max = 1800`).
- **Persistent Step File:** `/system/param/motosit.bin` (`68` bytes: `speed`, `h_max/mid/cur`, `v_max/mid/cur` at struct offsets `0, 16, 20, 24, 44, 48, 52`).
- **`CmdPreCallSit` Deadband:** Ignores axis deltas `< 10` steps (`sltiu v1, s1, 10`).
- **24-Byte `ioctl` Struct (`motor_ioctl` ignores the ioctl request number and ALWAYS copies 24 bytes from `user_ptr`, dispatching on byte 0):**
  - `+0: uint8_t cmd`, `+1: uint8_t p1 (speed / ircut_mode / speed_out)`, `+2: uint8_t p2`, `+3: uint8_t p3`, `+4: int32_t level_x`, `+8: int32_t level_center`, `+12: int32_t vert_y`, `+16: int32_t vert_center`, `+20: int8_t flag`, `+21..23: pad[3]`.

| Cmd (Dec) | Cmd (Hex) | Kernel Handler / Exact Verified Behavior |
|---|---|---|
| `0` | `0x00` | `SendMotoCmd(0, p1)` -> `Motor_run_up_down(dir=1, p1)` (QC6 `VMotor.Dir=1`: **Tilt Down**, `v_cur--`) |
| `1` | `0x01` | `SendMotoCmd(1)` -> `CheckStopMotorAndUpdateSteps` (**Stop**) |
| `2` | `0x02` | `SendMotoCmd(2, p1)` -> `Motor_run_up_down(dir=2, p1)` (QC6 `VMotor.Dir=1`: **Tilt Up**, `v_cur++`) |
| `4` | `0x04` | `SendMotoCmd(4, p1)` -> `Motor_run_left_right(dir=1, p1)` (QC6 `HMotor.Dir=1`: **Pan Right**, `h_cur++`) |
| `6` | `0x06` | `SendMotoCmd(6, p1)` -> `Motor_run_left_right(dir=2, p1)` (QC6 `HMotor.Dir=1`: **Pan Left**, `h_cur--`) |
| `25` | `0x19` | `SendMotoCmd(25)` -> **`motor_center` (`state=12`)** — full mechanical H+V endstop calibration & return to `(H_mid, V_mid)` |
| `26` | `0x1A` | `SendMotoCmd(26, p1)` -> V-axis continuous cruise (`motor_up_down`) |
| `27` | `0x1B` | `SendMotoCmd(27)` -> Stop V cruise |
| `28` | `0x1C` | `SendMotoCmd(28, p1)` -> H-axis continuous cruise (`motor_left_right`) |
| `29` | `0x1D` | `SendMotoCmd(29)` -> Stop H cruise |
| `98` | `0x62` | `tmi_ircut_control(p1)` — IR-cut filter coil (`p1=1` idle, `2` day, `3` night, `4` brake; writes `reg 0x16 = p1-1`) |
| `100` | `0x64` | Set current position in kernel without moving (`dev->h_cur = level_x`, `dev->v_cur = vert_y`) |
| `126` | `0x7E` | `motor_cmd_get_pre_sit` — read current `level_x`, `vert_y`, and `p1 = speed` |
| `127` | `0x7F` | `CmdPreCallSit(p1=speed, level_x, vert_y)` — move to absolute H/V step coordinates (10-step deadband) |
| `200` | `0xC8` | `VP_Set_level_max_step(level_x)` — configure H max steps (`6300`; clamps `h_cur`) |
| `201` | `0xC9` | `VP_Set_vert_max_step(vert_y)` — configure V max steps (`1800` normal, `2500` privacy; clamps `v_cur`) |
| `202` | `0xCA` | Set horizontal center step (`level_center = 3150`) |
| `203` | `0xCB` | Set vertical center step (`vert_center = 1100`) |
| `204` | `0xCC` | Read busy state (`flag = h_running \| v_running`) |
| `205` | `0xCD` | Driver presence probe (`flag = 1`) |
| `206` | `0xCE` | `MotoSaveRunSit` — save 68-byte position state to `/system/param/motosit.bin` |
| `207` | `0xCF` | `MotoReadRunSit` — load 68-byte position state from `/system/param/motosit.bin` |
| `210` | `0xD2` | `CmdLevelHoming` — drive X axis to stop `0` at `speed=10` (does not center) |
| `211` | `0xD3` | `CmdLevelVertHoming` — drive X+Y axes to `(0, 0)` at `speed=10` (does not center) |
| `212` | `0xD4` | `CmdSetCoordinateTurn(flag)` — **inverted**: `flag=0` -> `coordinate_turn_flag=1` (OEM QC6), `flag=1` -> `0` |
| `240` | `0xF0` | `CmdSetPCBATest(flag)` — PCBA factory self-test mode |
| `241` | `0xF1` | `CmdSetTorqueType(flag)` — `flag=0` -> torque `0` (`0x7F`, 100%), `flag=1` -> torque `2` (`0x40`, 50%) |
| `254` | `0xFE` | Debug dump of `coordinate_turn_flag`, `torque`, `speed`, H/V max, center, and current steps via `printk` |

### 4.2 `/dev/pwm` (`sample_pwm_hal.ko` — JZ TCU PWM Channels 0..2)
- **Struct size:** 16 bytes (`{int chn, int duty, int period, int polarity}`), max period `999,999,800 ns` (`0x3B9AC939`).
- **Commands:** `0x001` (`PWM_CONFIG`), `0x002` (`PWM_CONFIG_DUTY`), `0x010` (`PWM_ENABLE`), `0x100` (`PWM_DISABLE`).

### 4.3 `/dev/vp_gpio` (`vp-gpio.ko` — JZ GPIO Wrapper)
- **Struct size:** 20 bytes (`port 0..3` = PA..PD, `pin 0..31`, function/pull/drive/value/irq fields).
- **Base Magic:** `0x4008` + command index dispatching to `gpio_request`, `gpio_free`, `gpio_direction_output`, `gpio_direction_input`, `jzgpio_set_func`, `jz_gpio_set_drive_strength`, `__gpio_set_value`, `__gpio_get_value`, `request_threaded_irq`, `enable_irq`, `disable_irq`, `free_irq`.

### 4.4 `/dev/jz_sfc` (`sfc_lock` — XMC SPI Flash Lock, verified from `vmlinux` `sfc_ioctl` VA `0x801ee21c`)
- **`0x20005300` (`READ_SR`):** copies 3 bytes (`{SR1, SR2, SR3}`) into `uint8_t[4]`.
- **`0x20005303` (`WRITE_SR`):** reads 4-byte aligned `uint32_t` SR1 value (`0x38` locks lower 4 MiB via `BP2|BP1|BP0`; `0x00` unlocks); asynchronous (callers must poll `SR1 & 0x01` `WIP` bit for ~5–15 ms).
- **`0x20005307` (`READ_MFG`):** copies 3-byte JEDEC ID (`0x20 0x40 0x17` for XMC `XM25QH64C`) into `uint8_t[4]`.

### 4.5 `sinfo.ko` Dual-Sensor Auto-Probe Table (`g_sinfo` & `g_sinfo_1`, MCLK `27 MHz`)
| Sensor | Primary I2C (`g_sinfo`) | Secondary I2C (`g_sinfo_1`) | Chip ID Registers | Expected ID Bytes | Bundled in ROM |
|---|---|---|---|---|---|
| `gc1084` / `gc1084s1` | `0x37` | `0x3F` | `0x03F0`, `0x03F1` | `0x10`, `0x84` | **Yes** (`.ko` + `.bin` IQ) |
| `os02n10` / `os02n10s1` | `0x3C` | `0x3D` | `0x02`, `0x03`, `0x04`, `0x05` | `0x53`, `0x02`, `0x4E`, `0x10` | **Yes** (`.ko` + `.bin` IQ) |
| `gc2083` / `gc2083s1` | `0x37` | `0x3F` | `0x03F0`, `0x03F1` | `0x20`, `0x83` | Probe entry only |
| `jxf38p` | `0x40` | — | `0x0A`, `0x0B` | `0x08`, `0x44` | Probe entry only |
| `os04d10` / `os04l10` / `os02h10` | `0x3C` | — | `0x02..0x05` | `0x53 0x04 0x44/0x4C 0x10`, `0x53 0x02 0x48 0x10` | Probe entry only |
| `gc2053` | `0x37` | — | `0xF0`, `0xF1` | `0x20`, `0x53` | Probe entry only |

### 4.6 `/dev/dsp` (`audio.ko` — Ingenic T23 Internal AMIC + Speaker Codec, verified via disassembly & live silicon)
- **Refcounted Multi-Open Full-Duplex:** `dsp_open` / `dsp_release` maintain a reference counter (`-8(s0)`), permitting simultaneous `O_RDONLY` (AI microphone capture) and `O_WRONLY` (AO speaker playback) file descriptors without hardware contention.
- **Speaker Amplifier PA (`PB31` / GPIO 63):** Controlled automatically by `audio.ko` when loaded with `spk_gpio=63 spk_level=1`; `t23-audiod` opens `O_WRONLY` only during active talkback bursts under `/run/t23/audio.lock` so `t23-audio` voice/siren playback shares the speaker cleanly.
- **Verified T23 Audio `ioctl` Commands (magic `'P'` / `0x50`):**
  - **AI (Microphone):** `AMIC_SET_DEVICE` (`0x40045047`, dev=`1` internal AMIC), `AMIC_SET_PARAM` (`0x40105046`, 16-byte `{rate=8000, width=16, channels=1, buf_cnt}`), `AMIC_SET_GAIN` (`0x40045045`, OEM factory `InputAigain=25`), `AMIC_ENABLE` (`0x5040`), `AMIC_DISABLE` (`0x5041`), `AMIC_GET_STREAM` (`0xc0145042`, 20-byte `struct t23_ai_stream`).
  - **AO (Speaker):** `AO_SET_PARAM` (`0x40105026`), `AO_SET_GAIN` (`0x40045025`, OEM factory `OutputAigain=28`), `AO_ENABLE` (`0x5020`), `AO_DISABLE` (`0x5021`), `AO_PUT_STREAM` (`0x400c5022`).

---

## 5. Factory Hardware & Audio Calibration Settings (`mtd5` `PCAM`)

- **Horizontal PTZ (`HMotor`):** `Have=1`, `Dir=1`, `MaxStep=6300`, `MidStep=3150`; **live-verified optical span `355°`**, Lens 0 (`GC1084` PTZ gimbal) rectilinear **`HFOV ≈ 66°`** (`k1 ≈ -0.08`).
- **Vertical PTZ (`VMotor`):** `Have=1`, `Dir=1`, `Start_Dir=1`, `MaxStep=1800`, `MidStep=1100`; **live-verified optical span `90°`** (`y=0` = `+55°` up, `y=900` `tilt=0.0` = `+10°`, `y=1100` `V_mid` / `tilt=-0.222` = `0°` level horizon, `y=1800` = `-35°` down, `y=2500` = privacy tuck).
- **PTZ Features (`Moto` / `privacy_pos` / `vTracking`):** `coordinate_turn=1`, `soft=1`, `privacy_pos={direction: 0, offset: 700}`, `vTracking={Have: 1, Horizontal_Have: 1}`; Lens 0 (`lens=0`) is the motorized PTZ gimbal lens and Lens 1 (`lens=1`) is the fixed body lens.
- **Lighting (`wLed` / `IRLed` / `Ircut`):** `wLed={Have:1, Ctrl:1, Color:1, ColorMode:0, ColorShow:7, FloodLight:1}`, `IRLed={Have:1, Ctrl:1}`, `Ircut={Have:1, Ctrl:1}`
- **Audio (`Speaker` / `Mic` / `fac_order_config.Audio`):** `Siren=1`, `Speak=1`, `dbTalk=1` (full-duplex), `audio_sample_rate_16k=1`, `InputBaseVol=125`, `InputAigain=25`, `OutputBaseVol=120`, `OutputAigain=28`, `webrtc_ini={delay_ms: 0, set_safe_suppression_value: 0.5}`
- **Buttons (`DoorKey` / `one_key_call`):** `DoorKey={Have:1, key_hang_up:1}`, `one_key_call={Have:1}`
- **AIC8800 RF Config (`aic_userconfig_8800dc.txt` / `8800d80.txt`):** 2.4 GHz TX power `15–20 dBm` (8800DC) / `13–18 dBm` (8800D80), 5 GHz TX power `14–18 dBm`, `xtal_cap=24`, `xtal_cap_fine=31`.

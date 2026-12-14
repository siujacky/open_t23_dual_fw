/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * t23_dual_hw_map.h - Verified hardware register, GPIO, TMI8150B I2C motor/IR-cut
 * ioctl, dual-sensor, PWM, audio, and 8 MiB SPI NOR flash map for VStarcam / VeePai
 * O-KAM QC6 (PID VP080S-JB7A2-XJG, Ingenic XBurst T23N, Linux 3.10.14 MIPS32r1).
 *
 * Every constant below was extracted directly from the verified ROM dump
 * (cctv_dual_xm25qh64c_t48_rom.bin), MIPS32 disassembly of its GPL kernel modules,
 * and live COM62 hardware probing.
 */
#ifndef T23_DUAL_HW_MAP_H
#define T23_DUAL_HW_MAP_H

#include <stdint.h>

/* ---------------- Ingenic T23 GPIO Banks (gpio = bank * 32 + pin) ---------------- */
#define T23_GPIO_PA(n)          (0  + (n))
#define T23_GPIO_PB(n)          (32 + (n))
#define T23_GPIO_PC(n)          (64 + (n))
#define T23_GPIO_PD(n)          (96 + (n))

/* ---------------- Verified Board GPIOs ---------------- */
#define T23_GPIO_MIPI_SWITCH    T23_GPIO_PA(7)   /*  7: open-tx-isp mipi_switch_gpio */
#define T23_GPIO_SENSOR_RST     T23_GPIO_PA(18)  /* 18: sinfo.ko / sensor_0 reset_gpio */
#define T23_GPIO_SENSOR_PWDN    (-1)             /* -1: tied active */
#define T23_GPIO_I2C2_SDA       T23_GPIO_PB(20)  /* 52: i2c-gpio.ko iic_sda (TMI8150B bus) */
#define T23_GPIO_I2C2_SCL       T23_GPIO_PB(21)  /* 53: i2c-gpio.ko iic_scl (TMI8150B bus) */
#define T23_GPIO_SPK_PA         T23_GPIO_PB(31)  /* 63: audio.ko spk_gpio (active-high=1) */
#define T23_GPIO_RST_BTN        T23_GPIO_PB(26)  /* 58: verified QC6 Reset button (active-low=0, stock tfUpgrade VA 0x408a5c) */
#define T23_GPIO_FRONT_BTN1     T23_GPIO_PB(22)  /* 54: Front Button 1 (one_key_call, active-low=0, stock vp_project VA 0x41ff08) */
#define T23_GPIO_FRONT_BTN2     T23_GPIO_PB(19)  /* 51: Front Button 2 (call_down / key_hang_up, active-low=0, stock vp_project VA 0x420500) */
#define T23_GPIO_STATUS_LED     (-1)             /* -1: QC6 DoorKey PCB repurposes PB22 for Front Button 1; no dedicated status LED */
#define T23_FRONT_BTN_LONG_MS   2000L            /* 2.0 s long-press threshold (Btn1 -> floodlight, Btn2 -> siren) */

/* Family-reference GPIOs (O-KAM QC3 / Besder W9Q T23N sibling boards) */
#define T23_GPIO_WHITE_LED_REF  T23_GPIO_PB(18)  /* 50: white floodlight LED */
#define T23_GPIO_MMC0_CD_REF    T23_GPIO_PB(27)  /* 59: SD card detect active-low */
#define T23_GPIO_MMC0_PWR_REF   T23_GPIO_PB(28)  /* 60: SD card power */
#define T23_GPIO_IR850_LED_REF  T23_GPIO_PB(29)  /* 61: 850nm IR LED */
#define T23_GPIO_WLAN_PWR_REF   T23_GPIO_PB(30)  /* 62: AIC8800 USB power active-low */

/* ---------------- Device Nodes (Verified Live on COM62) ---------------- */
#define T23_DEV_MOTOR           "/dev/key_gpio"  /* motor_iic.ko miscdevice name = "key_gpio" */
#define T23_DEV_VP_GPIO         "/dev/vp_gpio"
#define T23_DEV_PWM             "/dev/pwm"
#define T23_DEV_DSP             "/dev/dsp"
#define T23_DEV_TX_ISP          "/dev/tx-isp"
#define T23_DEV_SINFO           "/dev/sinfo"
#define T23_PROC_SINFO          "/proc/jz/sinfo/info"
#define T23_DEV_ADC_LDR         "/dev/jz_adc_aux_0"
#define T23_DEV_JZ_SFC          "/dev/jz_sfc"
#define T23_DEV_WATCHDOG        "/dev/watchdog"
#define T23_DEV_I2C_SENSOR0     "/dev/i2c-0"
#define T23_DEV_I2C_SENSOR1     "/dev/i2c-1"
#define T23_DEV_I2C_MOTOR       "/dev/i2c-2"

/* ---------------- TMI8150B I2C Dual Stepper + IR-Cut (motor_iic.ko) ---------------- */
#define TMI8150B_I2C_BUS        2
#define TMI8150B_I2C_ADDR       0x20
#define TMI8150B_REG_CHIP_ID    0x1D
#define TMI8150B_CHIP_ID_VAL    0x53         /* init_gc6153 VA 0x104: 0x53 = TMI8150B */
#define TMI8150B_REG_X_VOLT     0x0A         /* voltage: 0x7F (100% torque=0), 0x60 (75%), 0x40 (50% torque=2) */
#define TMI8150B_REG_Y_VOLT     0x01
#define TMI8150B_REG_Y_STEP_LO  0x07
#define TMI8150B_REG_Y_STEP_HI  0x08
#define TMI8150B_REG_X_STEP_LO  0x10
#define TMI8150B_REG_X_STEP_HI  0x11
#define TMI8150B_REG_IRCUT_A    0x15
#define TMI8150B_REG_IRCUT_B    0x16
#define TMI8150B_REG_CTRL       0x17
#define TMI8150B_REG_Y_ANG_LO   0x18         /* VP_Yaxis_angel_read: (reg18/19) / 4 */
#define TMI8150B_REG_Y_ANG_HI   0x19
#define TMI8150B_REG_X_ANG_LO   0x1A         /* VP_Xaxis_angel_read: (reg1A/1B) / 4 */
#define TMI8150B_REG_X_ANG_HI   0x1B

/*
 * Verified /dev/key_gpio (motor_iic.ko) 24-byte ioctl ABI (from motor_ioctl VA 0x23a0
 * and OEM vp_project vp_motor.c / vp_ptz.c disassembly):
 *   motor_ioctl(filp, ioctl_cmd, user_ptr) ignores ioctl_cmd and ALWAYS copies 24 bytes
 *   from user_ptr, dispatching on byte 0 (req.cmd), and copies the 24 bytes back on return.
 *   TCU timer: tcu_chn3, divider 4, full count 9375 (0x249F).
 *   Speed math (speed in 0..10): inv = max(1, 10 - speed); S = 30 * inv + 215 (10=fastest).
 *   CmdPreCallSit deadband: |target - cur| < 10 steps is ignored by kernel driver.
 *   Note: CmdSetCoordinateTurn (CMD 212) has INVERTED flag semantics:
 *     flag=0 -> dev->coordinate_turn_flag=1 (motor_probe default & OEM QC6 state with Moto.soft=1)
 *     flag=1 -> dev->coordinate_turn_flag=0 (inverted)
 */
#define T23_MOTOR_CMD_V_DIR1        0u   /* SendMotoCmd(0, speed=p1) -> Motor_run_up_down(1, p1) [OEM Dir=1: DOWN] */
#define T23_MOTOR_CMD_STOP          1u   /* SendMotoCmd(1) -> CheckStopMotorAndUpdateSteps */
#define T23_MOTOR_CMD_V_DIR2        2u   /* SendMotoCmd(2, speed=p1) -> Motor_run_up_down(2, p1) [OEM Dir=1: UP] */
#define T23_MOTOR_CMD_H_DIR1        4u   /* SendMotoCmd(4, speed=p1) -> Motor_run_left_right(1, p1) [OEM Dir=1: RIGHT] */
#define T23_MOTOR_CMD_H_DIR2        6u   /* SendMotoCmd(6, speed=p1) -> Motor_run_left_right(2, p1) [OEM Dir=1: LEFT] */
/* Logical QC6 directional opcodes (matching mtd5 fac_hw_config HMotor.Dir=1, VMotor.Dir=1, coordinate_turn_flag=1) */
#define T23_MOTOR_CMD_TILT_UP       T23_MOTOR_CMD_V_DIR2
#define T23_MOTOR_CMD_TILT_DOWN     T23_MOTOR_CMD_V_DIR1
#define T23_MOTOR_CMD_PAN_LEFT      T23_MOTOR_CMD_H_DIR2
#define T23_MOTOR_CMD_PAN_RIGHT     T23_MOTOR_CMD_H_DIR1
#define T23_MOTOR_CMD_CALIBRATE_CTR 25u  /* 0x19: SendMotoCmd(25) -> motor_center (state=12: full H+V cal & center) */
#define T23_MOTOR_CMD_CRUISE_V      26u  /* 0x1A: SendMotoCmd(26) -> V continuous cruise */
#define T23_MOTOR_CMD_CRUISE_V_STOP 27u  /* 0x1B: SendMotoCmd(27) -> stop V cruise */
#define T23_MOTOR_CMD_CRUISE_H      28u  /* 0x1C: SendMotoCmd(28) -> H continuous cruise */
#define T23_MOTOR_CMD_CRUISE_H_STOP 29u  /* 0x1D: SendMotoCmd(29) -> stop H cruise */
#define T23_MOTOR_CMD_IRCUT         98u  /* 0x62: tmi_ircut_control(p1 in 1..4) */
#define T23_MOTOR_CMD_SET_CURR_POS  100u /* 0x64: set kernel h_cur=level_x, v_cur=vert_y without moving */
#define T23_MOTOR_CMD_GET_PRESIT    126u /* 0x7E: motor_cmd_get_pre_sit -> level_x, vert_y, p1 */
#define T23_MOTOR_CMD_CALL_PRESIT   127u /* 0x7F: CmdPreCallSit(p1=speed, level_x, vert_y) */
#define T23_MOTOR_CMD_SET_H_MAX     200u /* 0xC8: VP_Set_level_max_step(level_x) */
#define T23_MOTOR_CMD_SET_V_MAX     201u /* 0xC9: VP_Set_vert_max_step(vert_y) */
#define T23_MOTOR_CMD_SET_H_MID     202u /* 0xCA: set horizontal center (level_center) */
#define T23_MOTOR_CMD_SET_V_MID     203u /* 0xCB: set vertical center (vert_center) */
#define T23_MOTOR_CMD_GET_BUSY      204u /* 0xCC: flag = h_running | v_running */
#define T23_MOTOR_CMD_GET_PRESENT   205u /* 0xCD: flag = 1 (driver ready) */
#define T23_MOTOR_CMD_SAVE_SIT      206u /* 0xCE: save 68-byte /system/param/motosit.bin */
#define T23_MOTOR_CMD_READ_SIT      207u /* 0xCF: load 68-byte /system/param/motosit.bin */
#define T23_MOTOR_CMD_HOME_H        210u /* 0xD2: CmdLevelHoming (parks X at 0, does not center) */
#define T23_MOTOR_CMD_HOME_HV       211u /* 0xD3: CmdLevelVertHoming (parks H+V at 0,0, does not center) */
#define T23_MOTOR_CMD_COORD_TURN    212u /* 0xD4: CmdSetCoordinateTurn(flag): 0->flag=1 (OEM), 1->flag=0 */
#define T23_MOTOR_CMD_PCBA_TEST     240u /* 0xF0: CmdSetPCBATest(flag) */
#define T23_MOTOR_CMD_TORQUE        241u /* 0xF1: CmdSetTorqueType(flag): 0->0x7F(100%), 1->0x40(50%) */
#define T23_MOTOR_CMD_DEBUG_DUMP    254u /* 0xFE: printk step counters */

/* Verified TMI8150B IR-cut p1 modes for T23_MOTOR_CMD_IRCUT (reg 0x16 = p1 - 1) */
#define T23_IRCUT_MODE_IDLE         1u   /* reg 0x16 = 0 (de-energize coil) */
#define T23_IRCUT_MODE_DAY          2u   /* reg 0x16 = 1 (forward pulse -> day IR-cut IN) */
#define T23_IRCUT_MODE_NIGHT        3u   /* reg 0x16 = 2 (reverse pulse -> night IR-cut OUT) */
#define T23_IRCUT_MODE_BRAKE        4u   /* reg 0x16 = 3 (brake/release) */

/* Verified factory motor step calibration (from mtd5 fac_hw_config & OEM vp_project) */
#define T23_MOTOR_H_DIR         1        /* fac_hw_config HMotor.Dir = 1 */
#define T23_MOTOR_V_DIR         1        /* fac_hw_config VMotor.Dir = 1 */
#define T23_MOTOR_V_START_DIR   1        /* fac_hw_config VMotor.Start_Dir = 1 */
#define T23_MOTOR_H_MAX_STEP    6300
#define T23_MOTOR_H_MID_STEP    3150
#define T23_MOTOR_V_MAX_STEP    1800
#define T23_MOTOR_V_MID_STEP    1100
#define T23_MOTOR_PRIVACY_DIR   0        /* fac_hw_config privacy_pos.direction = 0 */
#define T23_MOTOR_PRIVACY_OFF   700      /* fac_hw_config privacy_pos.offset = 700 (V_max + 700 = 2500) */
#define T23_MOTOR_PRIVACY_V_MAX (T23_MOTOR_V_MAX_STEP + T23_MOTOR_PRIVACY_OFF)
#define T23_MOTOR_COORD_OEM     0        /* CMD 212 flag=0 -> kernel coordinate_turn_flag=1 (OEM default) */
#define T23_MOTOR_TORQUE_FULL   0        /* CMD 241 flag=0 -> voltage 0x7F (100% torque) */
#define T23_MOTOR_DEFAULT_SPEED 8u       /* OEM vp_project VA 0x5f8a64 default/floor speed = 8 (1..10) */
#define T23_MOTOR_FAST_SPEED    10u      /* OEM vp_project goto/privacy/homing speed = 10 (fastest) */
/* Empirically verified O-KAM QC6 PTZ optical geometry (live silicon calibration on GC1084 Lens 0):
 *   x: 0..6300 spans 355 deg horizontal (x increases left->right);
 *   y: 0..1800 spans 90 deg vertical (y=0 full up +55 deg, y=900 tilt=0.0 +10 deg,
 *      y=1100 V_mid level horizon 0 deg, y=1800 full down -35 deg, y=2500 privacy tuck). */
#define T23_MOTOR_PAN_SPAN_DEG        355.0
#define T23_MOTOR_TILT_SPAN_DEG       90.0
#define T23_MOTOR_TILT_ZERO_PITCH_DEG 10.0

/* Verified factory audio gains from mtd5_param.bin (0x7ca411):
 *   InputAigain=25 (0..31), OutputAigain=28 (0..31), InputBaseVol=125, OutputBaseVol=120 */
#define T23_AUDIO_AI_GAIN_OEM   25u
#define T23_AUDIO_AO_GAIN_OEM   28u

struct t23_motor_ioctl_req {
    uint8_t cmd;          /* +0  (sp+92): opcode */
    uint8_t p1;           /* +1  (sp+93): speed / ircut_mode / status_out */
    uint8_t p2;           /* +2  (sp+94): aux byte */
    uint8_t p3;           /* +3  (sp+95): aux byte */
    int32_t level_x;      /* +4  (sp+96): H max (200) / H target (127) / H cur_out (126) */
    int32_t level_center; /* +8  (sp+100): H center (202) */
    int32_t vert_y;       /* +12 (sp+104): V max (201) / V target (127) / V cur_out (126) */
    int32_t vert_center;  /* +16 (sp+108): V center (203) */
    int8_t  flag;         /* +20 (sp+112): busy_out (204) / turn (212) / pcba (240) / torque (241) */
    uint8_t pad[3];       /* +21..23 */
};

typedef char t23_motor_ioctl_req_size_check[(sizeof(struct t23_motor_ioctl_req) == 24) ? 1 : -1];

/* ---------------- /dev/pwm (sample_pwm_hal.ko) ---------------- */
#define T23_PWM_IOCTL_CONFIG        0x001
#define T23_PWM_IOCTL_CONFIG_DUTY   0x002
#define T23_PWM_IOCTL_ENABLE        0x010
#define T23_PWM_IOCTL_DISABLE       0x100
#define T23_PWM_MAX_PERIOD_NS       999999800 /* 0x3B9AC938 */

struct t23_pwm_ioctl_data {
    int32_t chn;      /* 0..2: tcu_chn0..2 */
    int32_t duty;     /* ns */
    int32_t period;   /* ns */
    int32_t polarity; /* 0 or 1 */
};

/* ---------------- /dev/jz_sfc (XMC XM25QH64C lower-half write lock) ---------------- */
/* Verified from stock kernel jz_sfc.c sfc_ioctl (VA 0x801ee21c..0x801ee6ec) and sfc_lock:
 *   READ_SR  (0x20005300): copy_to_user(arg, sr[3], 3)  -> uint8_t[4] {SR1, SR2, SR3}
 *   WRITE_SR (0x20005303): get_user(val, (uint32_t*)arg)-> 4-byte aligned uint32_t; async (no WIP wait!)
 *   READ_MFG (0x20005307): copy_to_user(arg, id[3], 3)  -> uint8_t[4] {mfg, mem_type, capacity} */
#define T23_SFC_IOCTL_READ_SR       0x20005300UL /* uint8_t sr[4]: {sr1, sr2, sr3} */
#define T23_SFC_IOCTL_WRITE_SR      0x20005303UL /* const uint32_t *sr1_val (4-byte aligned) */
#define T23_SFC_IOCTL_READ_MFG      0x20005307UL /* uint8_t id[4]: {mfg_id, type, cap} (0x20 = XMC) */
#define T23_SFC_XMC_MFG_ID          0x20u
#define T23_SFC_SR_WIP_MASK         0x01u        /* Write-In-Progress busy bit (non-volatile WRSR takes ~5-15 ms) */
#define T23_SFC_SR_BP_MASK          0x7Cu        /* SEC|TB|BP2|BP1|BP0 protection bits (excludes WIP/WEL/SRP0) */
#define T23_SFC_SR_LOCK_LOWER_HALF  0x38u        /* BP2|BP1|BP0: lock lower 4 MiB */
#define T23_SFC_SR_UNLOCK           0x00u

/* ---------------- Dual-Sensor I2C Addresses & Clocks (sinfo.ko / sensor_*_t23_double.ko) ---------------- */
#define T23_SNS_GC1084_S0_ADDR      0x37         /* i2c-0 @ 0x37 (1280x720 15fps) */
#define T23_SNS_GC1084_S1_ADDR      0x37         /* i2c-1 @ 0x37 (1280x720 15fps) */
#define T23_SNS_OS02N10_S0_ADDR     0x3C
#define T23_SNS_OS02N10_S1_ADDR     0x3D
#define T23_ISP_CLK_HZ              153000000
#define T23_ISP_CLKA_HZ             416000000

/* ---------------- 8 MiB SPI NOR Flash Map (XM25QH64C, JEDEC 20 40 17) ---------------- */
#define T23_FLASH_TOTAL_BYTES       (8 * 1024 * 1024)
#define T23_MTD0_BOOT_OFF           0x000000u
#define T23_MTD0_BOOT_SIZE          0x040000u /*  256 KiB - PROTECTED */
#define T23_MTD1_KERNEL_OFF         0x040000u
#define T23_MTD1_KERNEL_SIZE        0x158000u /* 1376 KiB - PROTECTED */
#define T23_MTD2_ROOT_OFF           0x198000u
#define T23_MTD2_ROOT_SIZE          0x310000u /* 3136 KiB */
#define T23_MTD3_SYSTEM_OFF         0x4A8000u
#define T23_MTD3_SYSTEM_SIZE        0x2E8000u /* 2976 KiB */
#define T23_MTD4_WWW_OFF            0x790000u
#define T23_MTD4_WWW_SIZE           0x030000u /*  192 KiB */
#define T23_MTD5_PARAM_OFF          0x7C0000u
#define T23_MTD5_PARAM_SIZE         0x040000u /*  256 KiB - PROTECTED (PCAM NVS) */

/* ---------------- PCAM Dual-Copy NVS Header (mtd5) ---------------- */
#define T23_PCAM_MAGIC              0x4D414350u /* "PCAM" little-endian */
#define T23_PCAM_COPY_SIZE          0x20000u    /* 128 KiB per mirrored copy */
#define T23_PCAM_FACTORY_USED_MAX   0x10000u    /* Lower 64 KiB of each copy holds factory PCAM (42.4 KiB used) */
#define T23_PCAM_HDR_CRC_OFF        0x08FCu
#define T23_PCAM_DATA_OFF           0x0900u

/* ---------------- Open-T23-Dual Atomic A/B SPI NOR Persist Store (mtd5) ----------------
 * Uses ONLY the two verified 100%-erased (0xFF) 64 KiB regions of mtd5 (2 x 32 KiB XM25QH64C
 * erase blocks each), strictly disjoint from factory PCAM Copy A (0x00000..0x0FFFF) and
 * Copy B (0x20000..0x2FFFF). Upper 4 MiB (>= 0x400000): unlocked at all times, survives OTA. */
#define T23_PERSIST_MAGIC           0x50333254u /* "T23P" little-endian */
#define T23_PERSIST_VERSION         1u
#define T23_PERSIST_SLOT_SIZE       0x10000u    /* 64 KiB per A/B ping-pong slot */
#define T23_PERSIST_SLOT_A_OFF      0x10000u    /* mtd5 + 0x10000 (abs 0x7D0000) */
#define T23_PERSIST_SLOT_B_OFF      0x30000u    /* mtd5 + 0x30000 (abs 0x7F0000) */
#define T23_PERSIST_HDR_SIZE        32u
#define T23_PERSIST_MAX_PAYLOAD     (T23_PERSIST_SLOT_SIZE - T23_PERSIST_HDR_SIZE)

#endif /* T23_DUAL_HW_MAP_H */

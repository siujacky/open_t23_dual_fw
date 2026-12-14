#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""
patch_open_tx_isp_t23.py - Deterministic dual-lens MIPI switch GPIO patch for
Lu-Fi/open-tx-isp (driver/t23/tx_isp_t23_core.c).

Adds:
  - module_param(mipi_switch_gpio, int, 0444): default -1; set to 7 (PA07) on O-KAM QC6
  - module_param_cb(mipi_active_lens, ...): 0 or 1, writable at runtime via
    /sys/module/tx_isp_t23/parameters/mipi_active_lens to switch the shared MIPI CSI-2 mux
  - Clean gpio_request / gpio_direction_output / gpio_free lifecycle in init_module & cleanup_module
"""
import sys
from pathlib import Path

PARAM_ANCHOR = """static int print_level = 1;
module_param(print_level, int, 0);
MODULE_PARM_DESC(print_level, "isp print level");"""

PARAM_ADDITION = PARAM_ANCHOR + """

/* open-t23-dual: dual-lens MIPI CSI-2 mux GPIO (e.g., PA07 = 7 on O-KAM QC6) */
static int mipi_switch_gpio = -1;
module_param(mipi_switch_gpio, int, 0444);
MODULE_PARM_DESC(mipi_switch_gpio, "select mipi switch gpio (-1 disabled)");

static int mipi_active_lens = 0;
static int mipi_switch_gpio_owned = 0;
static void __iomem *t23_vic_mmio_base = NULL;
static void __iomem *t23_csi_mmio_base = NULL;
static uint32_t t23_vic_unlock_val = 0;
static DEFINE_MUTEX(t23_mipi_switch_lock);
static int t23_mipi_switch_apply_lens(int lens);

/* open-t23-dual: secondary lens (gc1084s1/os02n10s1 on i2c-1) state */
static DEFINE_MUTEX(t23_sec_lock);
static struct i2c_driver *t23_sec_driver = NULL;
static int t23_sec_addr = 0;
static struct i2c_client *t23_sec_client = NULL;
static void *t23_sec_sd = NULL;
static int t23_sec_probing = 0;
static bool t23_sec_identified = false;
static bool t23_sec_initialized = false;
static bool t23_sec_streaming = false;
static bool t23_sec_mod_pinned = false;
static int t23_gc1084_vts_boost = 0;
static struct i2c_driver *regtrace_t23_sensor_driver;

static int t23_gc1084_i2c_write(struct i2c_adapter *adap, int addr, uint16_t reg, uint8_t val)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    uint8_t buf[3] = { (uint8_t)(reg >> 8), (uint8_t)(reg & 0xffU), val };
    struct i2c_msg msg = { .addr = (uint16_t)addr, .flags = 0, .len = 3, .buf = buf };
    return i2c_transfer(adap, &msg, 1) == 1 ? 0 : -EIO;
#else
    (void)adap; (void)addr; (void)reg; (void)val;
    return -ENOSYS;
#endif
}

static void t23_gc1084_boost_25fps(void)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    int bus, ok_buses = 0, ok_bus0 = 0;
    int is_gc1084 = 0;
    int max_bus = 0;
    int sec_addr = 0x37;

    mutex_lock(&t23_sec_lock);
    if (t23_sec_driver && t23_sec_driver->driver.name &&
        strncmp(t23_sec_driver->driver.name, "gc1084", 6) == 0) {
        is_gc1084 = 1;
        max_bus = 1;
        if (t23_sec_addr > 0)
            sec_addr = t23_sec_addr;
    } else if (regtrace_t23_sensor_driver && regtrace_t23_sensor_driver->driver.name &&
               strncmp(regtrace_t23_sensor_driver->driver.name, "gc1084", 6) == 0) {
        is_gc1084 = 1;
        max_bus = 0;
    }
    mutex_unlock(&t23_sec_lock);
    if (!is_gc1084)
        return;

    /* GC1084 PCLK=54MHz, HTS=1800: VTS=1200 (0x04b0) => exact 25.0 fps (40ms/frame, 16ms blanking) */
    for (bus = 0; bus <= max_bus; bus++) {
        int addr = (bus == 1) ? sec_addr : 0x37;
        struct i2c_adapter *adap = i2c_get_adapter(bus);
        if (!adap)
            continue;
        if (t23_gc1084_i2c_write(adap, addr, 0x0d41, 0x04) == 0 &&
            t23_gc1084_i2c_write(adap, addr, 0x0d42, 0xb0) == 0) {
            ok_buses++;
            if (bus == 0)
                ok_bus0 = 1;
        } else {
            printk(KERN_WARNING "t23: gc1084 i2c-%d 25fps VTS write failed\\n", bus);
        }
        i2c_put_adapter(adap);
    }
    if (ok_bus0) {
        t23_gc1084_vts_boost = 1;
        printk(KERN_INFO "t23: dual gc1084 VTS boosted 2000->1200 on %d bus(es) (25.0 fps, max_it=1184)\\n", ok_buses);
    }
#endif
}

static int t23_is_secondary_sensor_name(const char *name)
{
    size_t len;
    if (!name)
        return 0;
    len = strlen(name);
    return len >= 2 && name[len - 2] == 's' && (name[len - 1] == '1' || name[len - 1] == '2');
}

static int t23_mipi_lens_param_set(const char *val, const struct kernel_param *kp)
{
    int lens = 0;
    int ret;
    (void)kp;
    ret = kstrtoint(val, 0, &lens);
    if (ret)
        return ret;
    lens = lens ? 1 : 0;
    return t23_mipi_switch_apply_lens(lens);
}

static int t23_mipi_lens_param_get(char *buf, const struct kernel_param *kp)
{
    (void)kp;
    return scnprintf(buf, PAGE_SIZE, "%d\\n", mipi_active_lens);
}

static const struct kernel_param_ops t23_mipi_lens_ops = {
    .set = t23_mipi_lens_param_set,
    .get = t23_mipi_lens_param_get,
};
module_param_cb(mipi_active_lens, &t23_mipi_lens_ops, &mipi_active_lens, 0644);
MODULE_PARM_DESC(mipi_active_lens, "active dual-lens MIPI mux index (0=PA07 high/i2c-0, 1=PA07 low/i2c-1)");

static void t23_mipi_switch_init(void)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    mutex_lock(&t23_mipi_switch_lock);
    if (mipi_switch_gpio >= 0) {
        if (gpio_request(mipi_switch_gpio, "tx_isp_mipi_switch") == 0) {
            if (gpio_direction_output(mipi_switch_gpio, mipi_active_lens ? 0 : 1) == 0) {
                mipi_switch_gpio_owned = 1;
            } else {
                printk(KERN_WARNING "tx-isp-t23: gpio_direction_output(%d) failed\\n",
                       mipi_switch_gpio);
                gpio_free(mipi_switch_gpio);
            }
        } else {
            printk(KERN_WARNING "tx-isp-t23: gpio_request(%d) for mipi_switch_gpio failed\\n",
                   mipi_switch_gpio);
        }
    }
    mutex_unlock(&t23_mipi_switch_lock);
#endif
}

static void t23_sec_teardown_locked(void);

static void t23_mipi_switch_exit(void)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    mutex_lock(&t23_sec_lock);
    t23_sec_teardown_locked();
    t23_sec_driver = NULL;
    t23_sec_addr = 0;
    t23_gc1084_vts_boost = 0;
    mutex_unlock(&t23_sec_lock);

    mutex_lock(&t23_mipi_switch_lock);
    t23_vic_mmio_base = NULL;
    t23_csi_mmio_base = NULL;
    if (mipi_switch_gpio_owned && mipi_switch_gpio >= 0) {
        gpio_free(mipi_switch_gpio);
        mipi_switch_gpio_owned = 0;
    }
    mutex_unlock(&t23_mipi_switch_lock);
#endif
}"""

INIT_ANCHOR = """    if (!ret)
        regtrace_t23_text_check("module-init", 0);
    return ret;"""

INIT_REPLACEMENT = """    if (!ret) {
        t23_mipi_switch_init();
        regtrace_t23_text_check("module-init", 0);
    }
    return ret;"""

EXIT_ANCHOR = """    regtrace_t23_vin_proc_exit();
    tx_isp_sinfo_exit();
    return;"""

EXIT_REPLACEMENT = """    t23_mipi_switch_exit();
    regtrace_t23_vin_proc_exit();
    tx_isp_sinfo_exit();
    return;"""

SINFO_ADD_ANCHOR = """void tx_isp_t23_sinfo_driver_added(struct i2c_driver *drv,
                                   int default_i2c_addr,
                                   struct module *owner)
{
    printk(KERN_INFO "t23: sensor-info driver add %s addr=0x%x\\n",
           drv && drv->driver.name ? drv->driver.name : "unknown",
           default_i2c_addr);
    regtrace_t23_sensor_driver = drv;"""

SINFO_ADD_REPLACEMENT = """void tx_isp_t23_sinfo_driver_added(struct i2c_driver *drv,
                                   int default_i2c_addr,
                                   struct module *owner)
{
    const char *dname = (drv && drv->driver.name) ? drv->driver.name : "unknown";
    printk(KERN_INFO "t23: sensor-info driver add %s addr=0x%x\\n",
           dname, default_i2c_addr);
    if (regtrace_t23_sensor_driver && t23_is_secondary_sensor_name(dname)) {
        printk(KERN_INFO "t23: preserving primary sensor driver; secondary %s kept off primary slot\\n", dname);
        return;
    }
    regtrace_t23_sensor_driver = drv;"""

SINFO_BIND_ANCHOR = """void tx_isp_t23_sinfo_sensor_bound(void *subdev, struct module *owner)
{
    struct tx_isp_subdev *sd = subdev;

    if (regtrace_t23_sensor_sd != sd)"""

SINFO_BIND_REPLACEMENT = """void tx_isp_t23_sinfo_sensor_bound(void *subdev, struct module *owner)
{
    struct tx_isp_subdev *sd = subdev;

    if (regtrace_t23_sensor_sd && regtrace_t23_sensor_sd != sd &&
        owner && t23_is_secondary_sensor_name(owner->name)) {
        printk(KERN_INFO "t23: keeping primary sensor subdev %p (ignoring secondary bind %s)\\n",
               regtrace_t23_sensor_sd, owner->name);
        return;
    }
    if (regtrace_t23_sensor_sd != sd)"""

CAPTURE_SUBDEV_ANCHOR = """    if (regtrace_t23_is_internal_isp_platform(name))
        return 0;

    regtrace_t23_sensor_sd = (struct tx_isp_subdev *)sd;"""

CAPTURE_SUBDEV_REPLACEMENT = """    if (regtrace_t23_is_internal_isp_platform(name))
        return 0;

    if (t23_sec_probing || t23_is_secondary_sensor_name(name)) {
        t23_sec_sd = (void *)sd;
        t23_sec_identified = false;
        t23_sec_initialized = false;
        t23_sec_streaming = false;
        printk(KERN_INFO "t23: captured secondary lens subdev name=%s sd=%p ops=%p\\n",
               name, (void *)sd, (void *)ops);
        return 1;
    }

    regtrace_t23_sensor_sd = (struct tx_isp_subdev *)sd;"""

I2C_ADD_ANCHOR = """int private_i2c_add_driver(struct i2c_driver *driver)
{
    /*
     * The sensor module follows this with tx_isp_sinfo_driver_add(), which
     * supplies its real bus address.  Guessing here made the ISP work only
     * for sensors at the address used by the recovery fixture.
     */
    return i2c_add_driver(driver);
}"""

I2C_ADD_REPLACEMENT = """static int t23_default_sensor_addr(const char *name)
{
    if (!name)
        return 0;
    if (!strncmp(name, "gc1084", 6))
        return 0x37;
    if (!strncmp(name, "os02n10s1", 9))
        return 0x3d;
    if (!strncmp(name, "os02n10", 7))
        return 0x3c;
    return 0;
}

int private_i2c_add_driver(struct i2c_driver *driver)
{
    int ret = i2c_add_driver(driver);
    if (ret == 0 && driver && driver->driver.name) {
        int addr = t23_default_sensor_addr(driver->driver.name);
        if (addr > 0) {
            if (!t23_is_secondary_sensor_name(driver->driver.name)) {
                printk(KERN_INFO "t23: stock SDK sensor compat -> tx_isp_sinfo_driver_add(%s, 0x%x)\\n",
                       driver->driver.name, addr);
                tx_isp_sinfo_driver_add(driver, addr, driver->driver.owner);
            } else {
                mutex_lock(&t23_sec_lock);
                t23_sec_driver = driver;
                t23_sec_addr = addr;
                mutex_unlock(&t23_sec_lock);
                printk(KERN_INFO "t23: registered secondary lens driver %s (i2c-1 @ 0x%x)\\n",
                       driver->driver.name, addr);
            }
        }
    }
    return ret;
}"""

I2C_DEL_ANCHOR = """void private_i2c_del_driver(struct i2c_driver *driver)
{
    regtrace_t23_release_sensor_client(driver, "private-i2c-del-driver");
    i2c_del_driver(driver);"""

I2C_DEL_REPLACEMENT = """void private_i2c_del_driver(struct i2c_driver *driver)
{
    mutex_lock(&t23_sec_lock);
    if (driver && driver == t23_sec_driver) {
        t23_sec_teardown_locked();
        t23_sec_driver = NULL;
        t23_sec_addr = 0;
        t23_gc1084_vts_boost = 0;
    }
    mutex_unlock(&t23_sec_lock);
    regtrace_t23_release_sensor_client(driver, "private-i2c-del-driver");
    i2c_del_driver(driver);"""

SEC_EXPO_PRE_ANCHOR = """    if (!integration)
        return -EINVAL;
    ret = regtrace_t23_call_sensor_ioctl(REGTRACE_TX_ISP_EVENT_SENSOR_EXPO,
                                         &packed);"""

SEC_EXPO_PRE_REPLACEMENT = """    if (!integration)
        return -EINVAL;
    if (t23_gc1084_vts_boost && integration > 1184U) {
        integration = 1184U;
        packed = (again << 16) | integration;
    }
    ret = regtrace_t23_call_sensor_ioctl(REGTRACE_TX_ISP_EVENT_SENSOR_EXPO,
                                         &packed);"""

SEC_EXPO_ANCHOR = """    if (!ret)
        regtrace_t23_expo_note(requested);"""

SEC_EXPO_REPLACEMENT = """    if (!ret)
        regtrace_t23_expo_note(packed);
    mutex_lock(&t23_sec_lock);
    if (t23_sec_streaming && regtrace_t23_valid_ptr((uintptr_t)t23_sec_sd)) {
        struct t23_subdev_view *s2 = (struct t23_subdev_view *)t23_sec_sd;
        if (regtrace_t23_valid_ptr((uintptr_t)s2->ops) &&
            regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor) &&
            regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor->ioctl)) {
            uint32_t sp = packed;
            uint32_t si = integration;
            uint32_t sa = again;
            int sret = s2->ops->sensor->ioctl((void *)s2, REGTRACE_TX_ISP_EVENT_SENSOR_EXPO, &sp);
            if (sret == -ENOIOCTLCMD) {
                (void)s2->ops->sensor->ioctl((void *)s2, REGTRACE_TX_ISP_EVENT_SENSOR_INT_TIME, &si);
                (void)s2->ops->sensor->ioctl((void *)s2, REGTRACE_TX_ISP_EVENT_SENSOR_AGAIN, &sa);
            }
        }
    }
    mutex_unlock(&t23_sec_lock);"""

SEC_STREAM_ANCHOR = """static int regtrace_t23_call_sensor_stream(int enable, const char *reason)"""

SEC_STREAM_PREFIX = """static void t23_sec_teardown_locked(void)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    if (t23_sec_streaming && regtrace_t23_valid_ptr((uintptr_t)t23_sec_sd)) {
        uintptr_t sd = (uintptr_t)t23_sec_sd;
        uintptr_t ops = *(uint32_t *)(sd + REGTRACE_TX_ISP_SUBDEV_OPS_OFFSET);
        uintptr_t video_ops = regtrace_t23_valid_ptr(ops) ? *(uint32_t *)(ops + 4) : 0;
        uintptr_t fn = regtrace_t23_valid_ptr(video_ops) ? *(uint32_t *)(video_ops + 0) : 0;
        if (regtrace_t23_valid_ptr(fn))
            (void)((int (*)(void *, int))(uintptr_t)fn)((void *)sd, 0);
    }
    t23_sec_streaming = false;
    if (t23_sec_client) {
        i2c_unregister_device(t23_sec_client);
        t23_sec_client = NULL;
    }
    if (t23_sec_mod_pinned && t23_sec_driver && t23_sec_driver->driver.owner) {
        module_put(t23_sec_driver->driver.owner);
        t23_sec_mod_pinned = false;
    }
    t23_sec_sd = NULL;
    t23_sec_identified = false;
    t23_sec_initialized = false;
#endif
}

static void t23_sec_sensor_stream(int enable)
{
#ifdef REGTRACE_KERNEL_TREE_BUILD
    uintptr_t sd, ops, core_ops, video_ops, fn;
    int ret;

    mutex_lock(&t23_sec_lock);
    if (!t23_sec_driver || !t23_sec_addr) {
        mutex_unlock(&t23_sec_lock);
        return;
    }

    if (enable) {
        if (!t23_sec_mod_pinned && t23_sec_driver->driver.owner) {
            if (!try_module_get(t23_sec_driver->driver.owner)) {
                printk(KERN_WARNING "t23: secondary lens %s unloading; skipping stream on\\n",
                       t23_sec_driver->driver.name);
                mutex_unlock(&t23_sec_lock);
                return;
            }
            t23_sec_mod_pinned = true;
        }
        if (!t23_sec_client) {
            struct i2c_board_info info;
            struct i2c_adapter *adap = i2c_get_adapter(1);
            if (!adap) {
                printk(KERN_WARNING "t23: secondary lens %s: i2c-1 adapter missing\\n",
                       t23_sec_driver->driver.name);
                goto err_unpin;
            }
            memset(&info, 0, sizeof(info));
            snprintf(info.type, sizeof(info.type), "%s", t23_sec_driver->driver.name);
            info.addr = t23_sec_addr;
            t23_sec_probing = 1;
            t23_sec_client = i2c_new_device(adap, &info);
            t23_sec_probing = 0;
            i2c_put_adapter(adap);
            printk(KERN_INFO "t23: created secondary i2c sensor client %s addr=0x%x adapter=1 client=%p sd=%p\\n",
                   info.type, info.addr, t23_sec_client, t23_sec_sd);
        }
        sd = (uintptr_t)t23_sec_sd;
        if (!regtrace_t23_valid_ptr(sd))
            goto err_unpin;
        ops = *(uint32_t *)(sd + REGTRACE_TX_ISP_SUBDEV_OPS_OFFSET);
        if (!regtrace_t23_valid_ptr(ops))
            goto err_unpin;
        core_ops = *(uint32_t *)(ops + 0);
        video_ops = *(uint32_t *)(ops + 4);
        if (regtrace_t23_valid_ptr(core_ops) && !t23_sec_identified) {
            fn = *(uint32_t *)(core_ops + 0);
            if (regtrace_t23_valid_ptr(fn)) {
                ret = ((int (*)(void *, void *))(uintptr_t)fn)((void *)sd, NULL);
                printk(KERN_INFO "t23: secondary lens g_chip_ident ret=%d\\n", ret);
                if (!ret)
                    t23_sec_identified = true;
            } else {
                t23_sec_identified = true;
            }
        }
        if (regtrace_t23_valid_ptr(core_ops) && !t23_sec_initialized) {
            fn = *(uint32_t *)(core_ops + 4);
            if (regtrace_t23_valid_ptr(fn)) {
                ret = ((int (*)(void *, int))(uintptr_t)fn)((void *)sd, 1);
                if (ret == -ENOIOCTLCMD)
                    ret = 0;
                printk(KERN_INFO "t23: secondary lens init ret=%d\\n", ret);
                if (!ret)
                    t23_sec_initialized = true;
            } else {
                t23_sec_initialized = true;
            }
        } else if (!regtrace_t23_valid_ptr(core_ops)) {
            t23_sec_initialized = true;
        }
        if (t23_sec_initialized && !t23_sec_streaming && regtrace_t23_valid_ptr(video_ops)) {
            fn = *(uint32_t *)(video_ops + 0);
            if (regtrace_t23_valid_ptr(fn)) {
                ret = ((int (*)(void *, int))(uintptr_t)fn)((void *)sd, 1);
                printk(KERN_INFO "t23: secondary lens stream on ret=%d\\n", ret);
                if (!ret) {
                    struct t23_subdev_view *s2 = (struct t23_subdev_view *)sd;
                    uint32_t fps = regtrace_t23_sensor_fps_request ?
                                   regtrace_t23_sensor_fps_request :
                                   ((t23_sec_driver && t23_sec_driver->driver.name &&
                                     !strncmp(t23_sec_driver->driver.name, "gc1084", 6)) ?
                                    0x00190001U : 0x000f0001U);
                    t23_sec_streaming = true;
                    if (regtrace_t23_valid_ptr((uintptr_t)s2->ops) &&
                        regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor) &&
                        regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor->ioctl)) {
                        (void)s2->ops->sensor->ioctl((void *)s2, REGTRACE_TX_ISP_EVENT_SENSOR_FPS, &fps);
                    }
                }
            }
        }
        if (!t23_sec_streaming)
            goto err_unpin;
        mutex_unlock(&t23_sec_lock);
        return;
err_unpin:
        if (!t23_sec_streaming && t23_sec_mod_pinned && t23_sec_driver && t23_sec_driver->driver.owner) {
            module_put(t23_sec_driver->driver.owner);
            t23_sec_mod_pinned = false;
        }
    } else if (t23_sec_streaming || t23_sec_mod_pinned) {
        if (t23_sec_streaming) {
            sd = (uintptr_t)t23_sec_sd;
            if (regtrace_t23_valid_ptr(sd)) {
                ops = *(uint32_t *)(sd + REGTRACE_TX_ISP_SUBDEV_OPS_OFFSET);
                video_ops = regtrace_t23_valid_ptr(ops) ? *(uint32_t *)(ops + 4) : 0;
                fn = regtrace_t23_valid_ptr(video_ops) ? *(uint32_t *)(video_ops + 0) : 0;
                if (regtrace_t23_valid_ptr(fn))
                    (void)((int (*)(void *, int))(uintptr_t)fn)((void *)sd, 0);
            }
            t23_sec_streaming = false;
        }
        if (t23_sec_mod_pinned && t23_sec_driver && t23_sec_driver->driver.owner) {
            module_put(t23_sec_driver->driver.owner);
            t23_sec_mod_pinned = false;
        }
    }
    mutex_unlock(&t23_sec_lock);
#endif
}

static int regtrace_t23_call_sensor_stream(int enable, const char *reason)"""

SEC_STREAM_CALL_ANCHOR = """        if (enable)
            ret = regtrace_t23_sensor_fps_stream_on(reason);
        if (enable && !ret)
            ret = regtrace_t23_source_resolve_sensor_config();"""

SEC_STREAM_CALL_REPLACEMENT = """        if (enable)
            ret = regtrace_t23_sensor_fps_stream_on(reason);
        if (!ret) {
            t23_sec_sensor_stream(enable);
            if (enable) {
                t23_gc1084_boost_25fps();
                if (t23_gc1084_vts_boost && regtrace_t23_valid_ptr((uintptr_t)regtrace_t23_sensor_sd)) {
                    uintptr_t attrp = *(uint32_t *)((uintptr_t)regtrace_t23_sensor_sd + REGTRACE_T23_SENSOR_VIDEO_ATTR_OFFSET);
                    if (regtrace_t23_valid_ptr(attrp)) {
                        /* Patch max_it_native (0xac), integration_time_limit (0xae), total_height (0xb6),
                         * and max_integration_time (0xb8); preserve min_integration_time_native (0xaa). */
                        *(uint16_t *)(attrp + REGTRACE_T23_ATTR_MAX_IT_NATIVE) = 1184U;
                        *(uint16_t *)(attrp + REGTRACE_T23_ATTR_IT_LIMIT) = 1184U;
                        *(uint16_t *)(attrp + REGTRACE_T23_ATTR_TOTAL_HEIGHT) = 1200U;
                        *(uint16_t *)(attrp + REGTRACE_T23_ATTR_MAX_IT) = 1184U;
                    }
                }
            } else {
                t23_gc1084_vts_boost = 0;
            }
        }
        if (enable && !ret)
            ret = regtrace_t23_source_resolve_sensor_config();"""

CSI_BASE_ANCHOR = """    regtrace_t23_csi_initialized = true;
    csi->state = 3;"""

CSI_BASE_REPLACEMENT = """    mutex_lock(&t23_mipi_switch_lock);
    t23_csi_mmio_base = base;
    mutex_unlock(&t23_mipi_switch_lock);
    regtrace_t23_csi_initialized = true;
    csi->state = 3;"""

VIC_BASE_ANCHOR = """    regtrace_t23_program_vic_irq_regs(base, reason);
    vic_sd->state = 4;
    vic_start_ok = 1;
    regtrace_t23_vic_streaming = true;
    printk(KERN_WARNING "t23: VIC source start ret=%d reg0=0x%x size=0x%x fmt=0x%x reg100=0x%x reg10c=0x%x reg110=0x%x reg1a4=0x%x reason=%s\\n",
           ret, readl(base + 0x0), readl(base + 0x04), readl(base + 0x14),
           readl(base + 0x100), readl(base + 0x10c), readl(base + 0x110),
           readl(base + 0x1a4), reason ? reason : "?");
    return 0;
}"""

VIC_BASE_REPLACEMENT = """    mutex_lock(&t23_mipi_switch_lock);
    t23_vic_mmio_base = base;
    t23_vic_unlock_val = unlock_value;
    regtrace_t23_program_vic_irq_regs(base, reason);
    vic_sd->state = 4;
    vic_start_ok = 1;
    regtrace_t23_vic_streaming = true;
    mutex_unlock(&t23_mipi_switch_lock);
    printk(KERN_WARNING "t23: VIC source start ret=%d reg0=0x%x size=0x%x fmt=0x%x reg100=0x%x reg10c=0x%x reg110=0x%x reg1a4=0x%x reason=%s\\n",
           ret, readl(base + 0x0), readl(base + 0x04), readl(base + 0x14),
           readl(base + 0x100), readl(base + 0x10c), readl(base + 0x110),
           readl(base + 0x1a4), reason ? reason : "?");
    return 0;
}

/* Clean frame-synchronized PA07 MIPI CSI-2 mux switch: masks VIC IRQs, pauses VIC cleanly,
 * flips PA07 while idle, pulses CSI-2 RESETN to clear any partial packet, and re-arms VIC on
 * the next Frame-Start (FS) so there is zero horizontal line-split or Bayer phase shift. */
static int t23_mipi_switch_apply_lens(int lens)
{
    mutex_lock(&t23_mipi_switch_lock);
    if (!mipi_switch_gpio_owned) {
        if (mipi_switch_gpio < 0) {
            mutex_unlock(&t23_mipi_switch_lock);
            return -ENODEV;
        }
        /* Allow early module_param(mipi_active_lens=...) before init_module() owns GPIO */
        mipi_active_lens = lens;
        mutex_unlock(&t23_mipi_switch_lock);
        return 0;
    }
    if (lens == mipi_active_lens) {
        mutex_unlock(&t23_mipi_switch_lock);
        return 0;
    }
    mipi_active_lens = lens;
#ifdef REGTRACE_KERNEL_TREE_BUILD
    if (mipi_switch_gpio >= 0) {
        if (regtrace_t23_vic_streaming && t23_vic_mmio_base) {
            regtrace_t23_vic_streaming = false;
            mb();
            /* Mask and clear VIC IRQs before stopping/resetting so ISR cannot race mid-switch */
            writel(0xffffffffU, t23_vic_mmio_base + 0x1e8);
            writel(0xffffffffU, t23_vic_mmio_base + 0x1ec);
            writel(0xffffffffU, t23_vic_mmio_base + 0x1f0);
            writel(0xffffffffU, t23_vic_mmio_base + 0x1f4);
            wmb();
            writel(2, t23_vic_mmio_base + 0x0);
            wmb();
            if (regtrace_t23_wait_vic_idle(t23_vic_mmio_base, "mipi-switch-stop") != 0)
                printk(KERN_WARNING "t23: mipi-switch stop wait timeout\\n");
            gpio_set_value(mipi_switch_gpio, lens ? 0 : 1);
            usleep_range(1000, 1500);
            if (t23_csi_mmio_base) {
                writel(readl(t23_csi_mmio_base + REGTRACE_T23_CSI_RESETN) & ~1U,
                       t23_csi_mmio_base + REGTRACE_T23_CSI_RESETN);
                wmb();
                usleep_range(500, 800);
                writel(1, t23_csi_mmio_base + REGTRACE_T23_CSI_RESETN);
                wmb();
                usleep_range(500, 1000);
            }
            writel(2, t23_vic_mmio_base + 0x0);
            writel(4, t23_vic_mmio_base + 0x0);
            writel(t23_vic_unlock_val, t23_vic_mmio_base + 0x1a0);
            wmb();
            if (regtrace_t23_wait_vic_idle(t23_vic_mmio_base, "mipi-switch-rearm") != 0)
                printk(KERN_WARNING "t23: mipi-switch rearm wait timeout\\n");
            writel(0, t23_vic_mmio_base + 0x104);
            writel(0, t23_vic_mmio_base + 0x108);
            writel(1, t23_vic_mmio_base + 0x10);
            writel(1, t23_vic_mmio_base + 0x0);
            wmb();
            regtrace_t23_program_vic_irq_regs(t23_vic_mmio_base, "mipi-switch-rearm");
            regtrace_t23_vic_streaming = true;
            mb();
        } else {
            gpio_set_value(mipi_switch_gpio, lens ? 0 : 1);
        }
    }
#endif
    mutex_unlock(&t23_mipi_switch_lock);
    return 0;
}"""

VIC_STREAM_OFF_ANCHOR = """    if (!enable) {
        if (state == 4)
            vic->state = 3;
        regtrace_t23_call_sensor_stream(0, reason);
        regtrace_t23_vic_streaming = false;"""

VIC_STREAM_OFF_REPLACEMENT = """    if (!enable) {
        mutex_lock(&t23_mipi_switch_lock);
        regtrace_t23_vic_streaming = false;
        mutex_unlock(&t23_mipi_switch_lock);
        if (state == 4)
            vic->state = 3;
        regtrace_t23_call_sensor_stream(0, reason);"""

REMOVE_CSI_ANCHOR = """    if (!csi)
        return 0;
    phy = csi->phy;"""

REMOVE_CSI_REPLACEMENT = """    mutex_lock(&t23_mipi_switch_lock);
    t23_csi_mmio_base = NULL;
    mutex_unlock(&t23_mipi_switch_lock);
    if (!csi)
        return 0;
    phy = csi->phy;"""

REMOVE_VIC_ANCHOR = """    if (vic)
        regtrace_t23_vic_quiesce_regs((void __iomem *)(uintptr_t)*(uint32_t *)(vic + 184));"""

REMOVE_VIC_REPLACEMENT = """    mutex_lock(&t23_mipi_switch_lock);
    regtrace_t23_vic_streaming = false;
    t23_vic_mmio_base = NULL;
    mutex_unlock(&t23_mipi_switch_lock);
    if (vic)
        regtrace_t23_vic_quiesce_regs((void __iomem *)(uintptr_t)*(uint32_t *)(vic + 184));"""

# Stock dual-sensor (*_t23_double.ko) modules are compiled with CONFIG_MULTI_SENSOR,
# shifting struct tx_isp_video_in inside struct tx_isp_sensor by +0x2c (mbus/attr) / +0x30 (fps).
# Verified directly from gc1084_probe & os02n10_probe disassembly:
#   client=0xd4, mbus=0x268 (w=0x268,h=0x26c,code=0x270), attr=0x29c, fps=0x2ac, mclk=0x2c4.
DOUBLE_SENSOR_CORE_ANCHOR = """#define REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET 0x23cU
#define REGTRACE_T23_SENSOR_VIDEO_WIDTH_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x00U)
#define REGTRACE_T23_SENSOR_VIDEO_HEIGHT_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x04U)
#define REGTRACE_T23_SENSOR_VIDEO_CODE_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x08U)
#define REGTRACE_T23_SENSOR_VIDEO_ATTR_OFFSET 0x270U
/* struct tx_isp_video_in.fps (packed num << 16 | den) without
 * CONFIG_MULTI_SENSOR; sensor_sc2336_t23.ko stores it at sd + 0x27c. */
#define REGTRACE_T23_SENSOR_VIDEO_FPS_OFFSET 0x27cU"""

DOUBLE_SENSOR_CORE_REPLACEMENT = """/* CONFIG_MULTI_SENSOR (*_t23_double.ko) offsets verified from gc1084_probe/os02n10_probe */
#define REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET 0x268U
#define REGTRACE_T23_SENSOR_VIDEO_WIDTH_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x00U)
#define REGTRACE_T23_SENSOR_VIDEO_HEIGHT_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x04U)
#define REGTRACE_T23_SENSOR_VIDEO_CODE_OFFSET \\
    (REGTRACE_T23_SENSOR_VIDEO_MBUS_OFFSET + 0x08U)
#define REGTRACE_T23_SENSOR_VIDEO_ATTR_OFFSET 0x29cU
#define REGTRACE_T23_SENSOR_VIDEO_FPS_OFFSET 0x2acU"""

DOUBLE_SENSOR_SINFO_ANCHOR = """\t.attr_offset = 0x270,
\t.width_offset = 0x23c,
\t.height_offset = 0x240,
\t.fps_offset = 0x27c,"""

DOUBLE_SENSOR_SINFO_REPLACEMENT = """\t.attr_offset = 0x29c,
\t.width_offset = 0x268,
\t.height_offset = 0x26c,
\t.fps_offset = 0x2ac,"""

# Stock mtd1 kernel keeps cgu_isp/isp gated until enabled; enable ISP clocks before
# TX_ISP_SET_BUF writes MDNS MMIO registers (0x7820..0x7868) to prevent AHB bus hang.
SETBUF_CLK_ANCHOR = """    used = tisp_mdns_set_malloc_cfg(info.mode & 0xffU,
                                    regtrace_t23_source_sensor_width,
                                    regtrace_t23_source_sensor_height,
                                    info.paddr);"""

SETBUF_CLK_REPLACEMENT = """    regtrace_t23_enable_stream_clks();
    used = tisp_mdns_set_malloc_cfg(info.mode & 0xffU,
                                    regtrace_t23_source_sensor_width,
                                    regtrace_t23_source_sensor_height,
                                    info.paddr);"""

SEC_FPS_MIRROR_ANCHOR = """    ret = regtrace_t23_call_sensor_ioctl(REGTRACE_TX_ISP_EVENT_SENSOR_FPS,
                                         &value);
    if (ret) {
        printk(KERN_WARNING
               "t23: sensor rejected fps=%u/%u ret=%d reason=%s\\n",
               packed >> 16, packed & 0xffffU, ret, reason ? reason : "?");
        return ret;
    }"""

SEC_FPS_MIRROR_REPLACEMENT = SEC_FPS_MIRROR_ANCHOR + """
    if ((packed >> 16) < 25U) {
        t23_gc1084_vts_boost = 0;
    } else if (!t23_gc1084_vts_boost) {
        t23_gc1084_boost_25fps();
    }
    mutex_lock(&t23_sec_lock);
    if (t23_sec_streaming && regtrace_t23_valid_ptr((uintptr_t)t23_sec_sd)) {
        struct t23_subdev_view *s2 = (struct t23_subdev_view *)t23_sec_sd;
        if (regtrace_t23_valid_ptr((uintptr_t)s2->ops) &&
            regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor) &&
            regtrace_t23_valid_ptr((uintptr_t)s2->ops->sensor->ioctl)) {
            uint32_t sfps = packed;
            int sret = s2->ops->sensor->ioctl((void *)s2, REGTRACE_TX_ISP_EVENT_SENSOR_FPS, &sfps);
            printk(KERN_WARNING "t23: secondary sensor fps=%u/%u ret=%d\\n",
                   packed >> 16, packed & 0xffffU, sret);
        }
    }
    mutex_unlock(&t23_sec_lock);"""

# Clear t23_sec_sd inside tx_isp_subdev_deinit() to eliminate UAF if secondary sensor is unbound outside private_i2c_del_driver
SUBDEV_DEINIT_ANCHOR = """    /* A sensor's remove() frees the subdev right after this call. */
    if (sd && regtrace_t23_sensor_sd == sd)
        tx_isp_t23_sinfo_sensor_unbound(sd, NULL);
    return 0;"""

SUBDEV_DEINIT_REPLACEMENT = """    /* A sensor's remove() frees the subdev right after this call. */
    if (sd && regtrace_t23_sensor_sd == sd)
        tx_isp_t23_sinfo_sensor_unbound(sd, NULL);
    if (sd) {
        mutex_lock(&t23_sec_lock);
        if ((void *)sd == t23_sec_sd) {
            t23_sec_sd = NULL;
            t23_sec_streaming = false;
            t23_sec_identified = false;
            t23_sec_initialized = false;
        }
        mutex_unlock(&t23_sec_lock);
    }
    return 0;"""

# Neutralize three bogus decompiled writes in tisp_ae_param_array_set that corrupt clka_name, clk_name, and video_input_cmd_buf (&print_level + 4)
LIFTED_CORRUPT_ANCHOR = """    *(uint32_t *)((char *)((char *)&clka_name)) = 1;
    *(uint32_t *)((char *)((char *)&clk_name)) = 1;
    *(uint32_t *)((char *)((char *)&print_level + 0x4)) = 0;"""

LIFTED_CORRUPT_REPLACEMENT = """    /* open-t23-dual: neutralized 3 bogus lifted writes that corrupted clka_name/clk_name/video_input_cmd_buf */"""


def rep_once(src: str, old: str, new: str, label: str) -> str:
    cnt = src.count(old)
    if cnt != 1:
        raise SystemExit(f"ERROR: anchor '{label}' expected 1 match, got {cnt}")
    return src.replace(old, new, 1)


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: patch_open_tx_isp_t23.py <path/to/tx_isp_t23_core.c>")
    p = Path(sys.argv[1])
    sinfo_c = p.parent / "tx_isp_t23_sinfo.c"
    if not sinfo_c.is_file():
        raise SystemExit(f"ERROR: missing {sinfo_c}")

    src = p.read_text(encoding="utf-8", errors="surrogateescape")
    already_core = (
        "neutralized 3 bogus lifted writes" in src
        and "(void *)sd == t23_sec_sd" in src
        and "err_unpin:" in src
    )
    if not already_core:
        if "mipi_switch_gpio_owned" not in src:
            src = rep_once(src, PARAM_ANCHOR, PARAM_ADDITION, "print_level param")
            src = rep_once(src, INIT_ANCHOR, INIT_REPLACEMENT, "init_module hook")
            src = rep_once(src, EXIT_ANCHOR, EXIT_REPLACEMENT, "cleanup_module hook")
        if "preserving primary sensor driver" not in src:
            src = rep_once(src, SINFO_ADD_ANCHOR, SINFO_ADD_REPLACEMENT, "sinfo_driver_added secondary guard")
            src = rep_once(src, SINFO_BIND_ANCHOR, SINFO_BIND_REPLACEMENT, "sinfo_sensor_bound secondary guard")
        if "captured secondary lens subdev" not in src:
            src = rep_once(src, CAPTURE_SUBDEV_ANCHOR, CAPTURE_SUBDEV_REPLACEMENT, "capture_sensor_subdev secondary guard")
        if "t23_default_sensor_addr" not in src:
            src = rep_once(src, I2C_ADD_ANCHOR, I2C_ADD_REPLACEMENT, "private_i2c_add_driver stock sensor compat")
            src = rep_once(src, I2C_DEL_ANCHOR, I2C_DEL_REPLACEMENT, "private_i2c_del_driver secondary teardown")
        if "t23_sec_sensor_stream(" not in src:
            src = rep_once(src, SEC_EXPO_PRE_ANCHOR, SEC_EXPO_PRE_REPLACEMENT, "clamp integration for 25fps VTS boost")
            src = rep_once(src, SEC_EXPO_ANCHOR, SEC_EXPO_REPLACEMENT, "mirror exposure to secondary lens")
            src = rep_once(src, SEC_STREAM_ANCHOR, SEC_STREAM_PREFIX, "define t23_sec_sensor_stream")
            src = rep_once(src, SEC_STREAM_CALL_ANCHOR, SEC_STREAM_CALL_REPLACEMENT, "call t23_sec_sensor_stream on stream on/off")
        if "t23_vic_unlock_val = unlock_value" not in src:
            src = rep_once(src, CSI_BASE_ANCHOR, CSI_BASE_REPLACEMENT, "save t23_csi_mmio_base")
            src = rep_once(src, VIC_BASE_ANCHOR, VIC_BASE_REPLACEMENT, "save t23_vic_mmio_base + clean VIC/CSI switch")
            src = rep_once(src, VIC_STREAM_OFF_ANCHOR, VIC_STREAM_OFF_REPLACEMENT, "lock VIC stream off against PA07 switch")
            src = rep_once(src, REMOVE_CSI_ANCHOR, REMOVE_CSI_REPLACEMENT, "clear t23_csi_mmio_base on remove")
            src = rep_once(src, REMOVE_VIC_ANCHOR, REMOVE_VIC_REPLACEMENT, "clear t23_vic_mmio_base on remove")
        if "REGTRACE_T23_SENSOR_VIDEO_ATTR_OFFSET 0x29cU" not in src:
            src = rep_once(src, DOUBLE_SENSOR_CORE_ANCHOR, DOUBLE_SENSOR_CORE_REPLACEMENT, "CONFIG_MULTI_SENSOR core offsets")
        if "regtrace_t23_enable_stream_clks();\n    used = tisp_mdns_set_malloc_cfg(" not in src:
            src = rep_once(src, SETBUF_CLK_ANCHOR, SETBUF_CLK_REPLACEMENT, "enable ISP clocks before MDNS MMIO write in setbuf")
        if "secondary sensor fps=" not in src:
            src = rep_once(src, SEC_FPS_MIRROR_ANCHOR, SEC_FPS_MIRROR_REPLACEMENT, "mirror SENSOR_FPS ioctl to secondary lens")
        if "(void *)sd == t23_sec_sd" not in src:
            src = rep_once(src, SUBDEV_DEINIT_ANCHOR, SUBDEV_DEINIT_REPLACEMENT, "clear t23_sec_sd on tx_isp_subdev_deinit")
        if "neutralized 3 bogus lifted writes" not in src:
            src = rep_once(src, LIFTED_CORRUPT_ANCHOR, LIFTED_CORRUPT_REPLACEMENT, "neutralize bogus lifted data writes")
        p.write_text(src, encoding="utf-8", errors="surrogateescape")

    s_src = sinfo_c.read_text(encoding="utf-8", errors="surrogateescape")
    if ".attr_offset = 0x29c" not in s_src:
        s_src = rep_once(s_src, DOUBLE_SENSOR_SINFO_ANCHOR, DOUBLE_SENSOR_SINFO_REPLACEMENT, "CONFIG_MULTI_SENSOR sinfo offsets")
        sinfo_c.write_text(s_src, encoding="utf-8", errors="surrogateescape")
    print(f"[OK] Patched {p} + tx_isp_t23_sinfo.c (dual-lens mux, safe refcount/UAF/data guards, ABI, setbuf clk)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

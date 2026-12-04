"""Build a tiny ARM ELF with a deliberately different layout using an optional cross GCC."""

import importlib.util
from io import BytesIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pcb_doctor.firmware_sensor import check_linked_sensor


BUS = "/soc/i2c@40003000"
FW = {"bus": BUS, "node": BUS + "/imu@6a", "address": 106}
HEADER = f"""#define DT_N_COMPAT_MATCHES_seeed_xiao_ble_sense 1
#define DT_N_S_soc_COMPAT_MATCHES_nordic_nrf52840 1
#define DT_N_bus_PATH "{BUS}"
#define DT_N_bus_ORD 111
#define DT_N_bus_COMPAT_MATCHES_nordic_nrf_twim 1
#define DT_N_imu_PATH "{FW['node']}"
#define DT_N_imu_ORD 112
#define DT_N_imu_BUS_i2c 1
#define DT_N_imu_BUS DT_N_bus
#define DT_N_imu_COMPAT_MATCHES_st_lsm6dsl 1
#define DT_N_imu_REG_NUM 1
#define DT_N_imu_REG_IDX_0_VAL_ADDRESS 106 /* 0x6a */
#define DT_N_INST_2_st_lsm6dsl DT_N_imu
""".encode()

SOURCE = """
struct device { unsigned pad[2]; const void *config; };
struct i2c_dt_spec { unsigned short addr; const struct device *bus; };
struct lsm6dsl_config {
    unsigned pad;
    union { struct i2c_dt_spec i2c; } bus_cfg;
    int (*bus_init)(void);
};
int lsm6dsl_i2c_init(void) { return 0; }
const struct device __device_dts_ord_111 = {0};
static const struct lsm6dsl_config lsm6dsl_config_2 = {
    .bus_cfg.i2c = {106, &__device_dts_ord_111}, .bus_init = lsm6dsl_i2c_init
};
const struct device __device_dts_ord_112 = {.config = &lsm6dsl_config_2};
"""


class MissingDependencyTests(unittest.TestCase):
    def test_dependency_diagnostic(self):
        with patch.dict(sys.modules, {"elftools.elf.elffile": None}):
            result = check_linked_sensor(b"", HEADER, FW)
        self.assertEqual(result["status"], "unknown")
        self.assertIn("pyelftools", result["message"])


@unittest.skipUnless(importlib.util.find_spec("elftools"), "pyelftools is optional")
class HeaderTests(unittest.TestCase):
    def test_mapping_ambiguity(self):
        for macro in (b' DT_N_alias_PATH "/soc/i2c@40003000"', b" DT_N_alias_ORD 112",
                      b" DT_N_INST_3_st_lsm6dsl DT_N_imu", b" DT_N_imu_PATH \"/other\""):
            with self.subTest(macro=macro):
                result = check_linked_sensor(b"", HEADER + b"#define" + macro, FW)
                self.assertEqual(result["status"], "unknown")
                self.assertIn("唯一", result["message"])

    def test_header_address_disagreement(self):
        result = check_linked_sensor(b"", HEADER, {**FW, "address": 107})
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["evidence"]["headerAddress"], 106)


@unittest.skipUnless(importlib.util.find_spec("elftools"), "pyelftools is optional")
class LinkedSensorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from elftools.elf.elffile import ELFFile

        cc = os.environ.get("ARM_GCC") or shutil.which("arm-none-eabi-gcc") or shutil.which("arm-zephyr-eabi-gcc")
        if not cc:
            raise unittest.SkipTest("set ARM_GCC to an ARM cross GCC to build the DWARF fixture")
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "lsm6dsl.c"
            image = Path(folder) / "firmware.elf"
            source.write_text(SOURCE)
            subprocess.run([cc, "-mcpu=cortex-m4", "-mthumb", "-gdwarf-4", "-nostdlib",
                            "-Wl,-Ttext=0x10000,-e,lsm6dsl_i2c_init", str(source), "-o", str(image)],
                           check=True, capture_output=True)
            cls.raw = image.read_bytes()
        elf = ELFFile(BytesIO(cls.raw))
        cls.offsets = {}
        for name in ("lsm6dsl_config_2", "__device_dts_ord_112"):
            sym, = elf.get_section_by_name(".symtab").get_symbol_by_name(name)
            sec = elf.get_section(sym["st_shndx"])
            cls.offsets[name] = sec["sh_offset"] + sym["st_value"] - sec["sh_addr"]

    def test_reordered_layout(self):
        result = check_linked_sensor(self.raw, HEADER, FW)
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["evidence"]["actualAddress"], 106)

    def test_linked_field_disagreements(self):
        for name, delta, payload in [("lsm6dsl_config_2", 4, b"\x6b"),  # bus_cfg.i2c.addr
                                     ("lsm6dsl_config_2", 8, bytes(4)),  # bus_cfg.i2c.bus
                                     ("lsm6dsl_config_2", 12, bytes(4)),  # bus_init
                                     ("__device_dts_ord_112", 8, bytes(4))]:  # config
            with self.subTest(name=name, delta=delta):
                data = bytearray(self.raw)
                offset = self.offsets[name] + delta
                data[offset:offset + len(payload)] = payload
                result = check_linked_sensor(data, HEADER, FW)
                self.assertEqual(result["status"], "fail", result)
                if payload == b"\x6b":
                    self.assertEqual(result["evidence"]["actualAddress"], 107)

    def test_missing_debug_info_or_symbol(self):
        for key in (b".debug_info\0", b"lsm6dsl_config_2\0", b"lsm6dsl_i2c_init\0"):
            with self.subTest(key=key):
                data = self.raw.replace(key, b"X" + key[1:])
                self.assertEqual(check_linked_sensor(data, HEADER, FW)["status"], "unknown")

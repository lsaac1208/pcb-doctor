import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from pcb_doctor import EvidenceError
from pcb_doctor.firmware_dts import read_sense_i2c


DTS = """/dts-v1/;
/ {
    compatible = "seeed,xiao-ble", "seeed,xiao-ble-sense";
    soc {
        bus: i2c@40003000 {
            compatible = "nordic,nrf-twim";
            #address-cells = <1>;
            #size-cells = <0>;
            status = "okay";
            pinctrl-names = "sleep", "default";
            pinctrl-0 = <&sleep_cfg>;
            pinctrl-1 = <&active_cfg>;
            imu@6a {
                compatible = "st,lsm6dsl";
                reg = <0x6a>;
            };
            other@6b {
                compatible = "st,lsm6dsl";
                reg = <0x6b>;
                status = "disabled";
            };
        };
    };
    pin-controller {
        compatible = "nordic,nrf-pinctrl";
        sleep_cfg: sleep { idle { psels = <0x0c0001ff 0x0b0001ff>; }; };
        active_cfg: active {
            group1 { psels = <0x0c000007>; };
            group2 { psels = <0x0b00001b>; };
        };
    };
};
"""


class DependencyTests(unittest.TestCase):
    def test_missing_optional_dependency(self):
        with patch.dict(sys.modules, {"devicetree": None}):
            with self.assertRaisesRegex(EvidenceError, "devicetree==0.0.2"):
                read_sense_i2c("zephyr.dts")


@unittest.skipUnless(importlib.util.find_spec("devicetree"), "requires optional devicetree extra")
class FirmwareDTSTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.path = Path(scratch.name, "zephyr.dts")

    def read(self, source):
        self.path.write_text(source, encoding="utf-8")
        return read_sense_i2c(self.path)

    def assert_invalid_changes(self, changes):
        for old, new, error in changes:
            with self.subTest(change=new, error=error):
                self.assertIn(old, DTS)
                with self.assertRaisesRegex(EvidenceError, error):
                    self.read(DTS.replace(old, new))

    def test_named_default_reg_and_gpio_encoding(self):
        self.assertEqual(self.read(DTS), {
            "node": "/soc/i2c@40003000/imu@6a", "bus": "/soc/i2c@40003000",
            "address": 0x6a, "sda": "P0.07", "scl": "P0.27",
        })
        changed = DTS.replace("0x0c000007", "0x0c00002f").replace("0x6a>", "0x6b>")
        wiring = self.read(changed)
        self.assertEqual((wiring["sda"], wiring["address"]), ("P1.15", 0x6b))

    def test_multiple_groups_and_cells(self):
        source = DTS.replace("group2 { psels = <0x0b00001b>; };", "")
        for combined in ("<0xc000007>, <0xb00001b>", "<0xc000007 0xb00001b>"):
            with self.subTest(combined=combined):
                wiring = self.read(source.replace("<0x0c000007>", combined))
                self.assertEqual((wiring["sda"], wiring["scl"]), ("P0.07", "P0.27"))

    def test_sensor_selection_and_status(self):
        self.assert_invalid_changes([
            ("seeed,xiao-ble-sense", "other,board", "root compatible"),
            ("st,lsm6dsl", "other,imu", "found 0"),
            ('status = "disabled"', 'status = "okay"', "found 2"),
            ("imu@6a {", 'imu@6a { status = "disabled";', "status 'disabled'"),
            ('status = "okay"', 'status = "disabled"', "i2c@40003000 has status"),
            ("soc {", 'soc { status = "reserved";', "/soc has status"),
            ("nordic,nrf-twim", "nordic,nrf-spim", "direct child"),
        ])

    def test_reg_and_cell_structure(self):
        self.assert_invalid_changes([
            ("reg = <0x6a>;", "", "missing reg"),
            ("<0x6a>", "<0x6a 1>", "reg"),
            ("<0x6a>", '"106"', "reg"),
            ("<0x6a>", "<0x80>", "7-bit"),
            ("#size-cells = <0>", "#size-cells = <1>", "size cells"),
        ])

    def test_default_pinctrl_evidence(self):
        self.assert_invalid_changes([
            ('"sleep", "default"', '"idle", "sleep"', "one default"),
            ('"sleep", "default"', '"default", "default"', "one default"),
            ("pinctrl-1 =", "pinctrl-2 =", "pinctrl-1"),
            ("&active_cfg", "&missing", "missing"),
            ("group2 { psels = <0x0b00001b>; };", "", "lacks default SCL"),
            ("group1 { psels = <0x0c000007>; };", "", "lacks default SDA"),
            ("&active_cfg", "&active_cfg &sleep_cfg", "one Nordic default pinctrl phandle"),
            ("pinctrl-0 =", "pinctrl-3 =", "do not match"),
            ("0x0c000007", "0x0c000007 0x0c000007", "multiple default SDA"),
            ("nordic,nrf-pinctrl", "other,pinctrl", "under nordic,nrf-pinctrl"),
            ("active_cfg: active {", 'active_cfg: active { status = "disabled";', "Inactive"),
            ("group1 {", 'group1 { status = "disabled";', "Inactive"),
            ("psels = <0x0c000007>;", "", "missing psels"),
            ("0x0c000007", "0x0c0001ff", "disconnected SDA"),
            ("0x0c000007", "0x0b000007", "multiple default SCL"),
            ("0x0c000007", "0x0c00001b", "same GPIO"),
            ("0x0c000007", "0x0c000030", "outside nRF52840"),
            ("0x0c000007", "0x0d000007", "unsupported TWIM"),
            ("0x0c000007", "0x0c800007", "unsupported TWIM"),
            ("group1 {", "group1 { bias-pull-down;", "unsupported default pinctrl modifiers"),
            ("group1 {", "group1 { nordic,invert;", "unsupported default pinctrl modifiers"),
        ])

    def test_includes_and_incbin_cannot_open_other_files(self):
        from devicetree import dtlib
        real_open = open

        for source in (DTS + '/include/ "other.dts"', DTS.replace("soc {", 'payload = /incbin/ ("data"); soc {')):
            with self.subTest(source=source[-40:]):
                self.path.write_text(source, encoding="utf-8")
                with patch.object(dtlib, "open", wraps=real_open, create=True) as tracked:
                    with self.assertRaisesRegex(EvidenceError, "self-contained"):
                        read_sense_i2c(self.path)
                    tracked.assert_called_once_with(str(self.path), encoding="utf-8")

    def test_overlay_and_parse_failures(self):
        for source in ('&bus { status = "okay"; };', DTS + '&bus { pinctrl-1 = <&sleep_cfg>; };',
                       DTS + '/ { };', DTS.replace("soc {", "/delete-node/ soc; soc {"),
                       DTS.replace("/dts-v1/;", "/dts-v1/; /plugin/;"), "broken"):
            with self.subTest(source=source[-45:]):
                with self.assertRaises(EvidenceError):
                    self.read(source)
        self.path = self.path.with_suffix(".overlay")
        with self.assertRaisesRegex(EvidenceError, "overlay"):
            self.read(DTS)

    def test_missing_and_non_utf8_file(self):
        with self.assertRaisesRegex(EvidenceError, "Cannot read"):
            read_sense_i2c(self.path)
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(EvidenceError, "Cannot read"):
            read_sense_i2c(self.path)

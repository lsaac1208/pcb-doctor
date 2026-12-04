import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pcb_doctor import EvidenceError
from pcb_doctor.firmware_check import MAX_INPUT_BYTES, _bus_checks, _config, _image_check, _order_checks, _order_parts
from pcb_doctor.firmware_report import render_firmware_report


def sample_hardware():
    def pad(net, name, function):
        return {"net": net, "name": name, "function": function}

    gnd = pad(1, "GND", "GND")
    power = pad(5, "IMU_PWR", "VDDIO")
    sda, scl = pad(44, "DATA", "SDA"), pad(43, "CLOCK", "SCL")
    return {
        "U1": {"value": "NRF52840_QF", "footprint": "QF", "pads": {
            "M2": pad(44, "DATA", "P0.07@M2"), "H2": pad(43, "CLOCK", "P0.27@H2"),
            "J1": pad(57, "D4", "P0.04/AIN2@J1"), "K2": pad(70, "D5", "P0.05/AIN3@K2")}},
        "U3": {"value": "LSM6DS3TR-C", "footprint": "LGA", "pads": {
            "1": gnd, "5": power, "6": gnd, "7": gnd, "8": power, "12": power, "13": scl, "14": sda}},
        "R14": {"value": "10k", "footprint": "0201", "pads": {"1": power, "2": scl}},
        "R15": {"value": "10k", "footprint": "0201", "pads": {"1": power, "2": sda}},
    }


class FirmwareChecks(unittest.TestCase):
    def setUp(self):
        self.hw = sample_hardware()
        self.fw = {"sda": "P0.07", "scl": "P0.27", "address": 106}

    def results(self):
        return {i["id"]: i for i in _bus_checks(self.fw, self.hw)}

    def test_tracks_bus_by_pad_and_net_id(self):
        self.assertEqual({c["status"] for c in self.results().values()}, {"pass"})
        self.fw.update(sda="P0.04", scl="P0.05")
        bad = [c for c in self.results().values() if c["status"] == "fail"]
        self.assertEqual([c["evidence"]["hostPad"] for c in bad], ["U1.J1", "U1.K2"])
        self.assertEqual([c["evidence"]["sensorPad"] for c in bad], ["U3.14", "U3.13"])

    def test_lost_mapping_and_unknown_strap(self):
        self.fw["sda"] = "P1.10"
        self.hw["U3"]["pads"]["1"] = self.hw["U3"]["pads"]["14"]
        result = self.results()
        self.assertEqual(result["FW-SDA"]["status"], "unknown")
        self.assertEqual(result["FW-ADDRESS"]["status"], "unknown")

    def test_short_strap_pullup_and_i2c_mode(self):
        pads = self.hw["U3"]["pads"]
        pads["1"], pads["12"], pads["14"] = pads["5"], pads["6"], pads["13"]
        self.hw["R14"]["value"] = "0"
        result = self.results()
        for key in ("FW-ADDRESS", "FW-CS", "FW-LINES", "FW-PULL-SDA", "FW-PULL-SCL"):
            self.assertEqual(result[key]["status"], "fail", key)
        self.assertEqual(result["FW-ADDRESS"]["evidence"]["hardwareAddress"], 0x6b)

    def test_order_missing_substitute_and_duplicate(self):
        raw = b"Reference,Qty,Value,Footprint\nU1,1,NRF52840_QF,QF\nR14,1,10k,0201\nR15,1,10k,0402\n"
        result = {c["id"]: c for c in _order_checks(self.hw, _order_parts(raw))}
        self.assertEqual(result["FW-BOM-U3"]["status"], "fail")
        self.assertEqual(result["FW-BOM-R15"]["evidence"]["line"], 4)
        self.assertEqual(result["FW-BOM-U1"]["status"], "pass")
        with self.assertRaises(EvidenceError):
            _order_parts(raw + b"R15,1,10k,0201\n")

    def test_order_sensor_mpn_can_contradict_display_value(self):
        payload = (b"Designator,Quantity,Value,Footprint,Manufacturer Part,Supplier Part\n"
                   b"U3,1,LSM6DS3TR-C,LGA,LSM6DS33TR,C999\n")
        rows = _order_checks(self.hw, _order_parts(payload))
        imu = next(c for c in rows if c["id"] == "FW-BOM-U3")
        self.assertEqual(imu["status"], "fail")
        self.assertEqual(imu["evidence"]["expected"]["Manufacturer Part"], "LSM6DS3TR-C")

    def test_kconfig_explicit_disabled_vs_missing(self):
        raw = b'CONFIG_BOARD_TARGET="xiao_ble/nrf52840/sense"\n# CONFIG_SENSOR is not set\nCONFIG_I2C=y\n'
        items = {c["id"]: c for c in _config(raw)}
        self.assertEqual(items["FW-CONFIG_SENSOR"]["status"], "fail")
        self.assertEqual(items["FW-CONFIG_LSM6DSL"]["status"], "unknown")
        with self.assertRaises(EvidenceError):
            _config(raw + b"CONFIG_SENSOR=y\n")

    def test_images_report_positions_and_lengths(self):
        self.assertEqual(_image_check(b"ab", b"ab")["status"], "pass")
        result = _image_check(b"ab", b"acde")["evidence"]
        self.assertEqual(result["differentBytes"], 3)
        self.assertEqual(result["firstDifferences"][-1], {"offset": 3, "expected": None, "actual": 101})
        self.assertEqual([item["offset"] for item in result["firstDifferences"]], [1, 2, 3])
        self.assertEqual(_image_check(b"a", b"ab")["evidence"]["firstDifferences"],
                         [{"offset": 1, "expected": None, "actual": 98}])
        changed = _image_check(b"abc", b"xby")["evidence"]
        self.assertEqual([item["offset"] for item in changed["firstDifferences"]], [0, 2])
        with self.assertRaises(EvidenceError):
            _image_check(b"", b"")

    def test_cli_and_mcp_keep_confirmed_image_mismatch_with_missing_board(self):
        from pcb_doctor.mcp_server import handle_message

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "zephyr.bin").write_bytes(b"ab")
            shipment = root / "shipment.bin"
            shipment.write_bytes(b"ax")
            pcb = root / "board.kicad_pcb"
            sch = root / "board.kicad_sch"
            cli = subprocess.run([sys.executable, "-m", "pcb_doctor", "firmware-check", tmp,
                                  "--pcb", str(pcb), "--schematic", str(sch), "--image", str(shipment)],
                                 capture_output=True, text=True)
            self.assertEqual(cli.returncode, 1, cli.stderr or cli.stdout)
            report = json.loads(cli.stdout)
            self.assertEqual(report["status"], "fail")
            self.assertEqual(report["completeness"], "partial")
            self.assertIn("FW-IMAGE", [r["id"] for r in report["checks"] if r["status"] == "fail"])
            self.assertTrue(any(r["status"] == "unknown" for r in report["checks"]))
            mcp = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "pcb_doctor_firmware_check",
                "arguments": {"build_dir": tmp, "pcb_path": str(pcb), "schematic_path": str(sch),
                              "image_path": str(shipment)}}})
            self.assertEqual(mcp["result"]["structuredContent"], report)
            self.assertFalse(mcp["result"]["isError"])

    def test_report_escapes_untrusted_input_and_shows_omitted_stages(self):
        self.hw["U1"]["pads"]["M2"]["name"] = "<img src=x>"
        report = {"scope": "test", "orderBom": "not-supplied", "releaseImage": "not-supplied",
                  "files": {}, "status": "pass", "checks": list(self.results().values())}
        html = render_firmware_report(report)
        self.assertNotIn("<img", html)
        self.assertIn("&lt;img", html)
        self.assertIn("待烧录 BIN 未提供", html)
        self.assertIn("U3.14", html)

    def test_fitted_none_reports_unknown_instead_of_fail(self):
        from unittest.mock import patch
        from pcb_doctor.firmware_check import check_firmware

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pcb = root / "board.kicad_pcb"
            sch = root / "board.kicad_sch"
            pcb.write_text("(kicad_pcb)", encoding="utf-8")
            sch.write_text("(kicad_sch)", encoding="utf-8")
            hw = sample_hardware()
            for part in hw.values():
                part.setdefault("fitted", True)
                part.setdefault("footprint", "PKG")
            hw["U3"]["fitted"] = None
            hw["R14"]["fitted"] = False
            with patch("pcb_doctor.firmware_hardware.read_sense_hardware_with_files", return_value=(hw, [sch])):
                report = check_firmware(root, pcb, sch)
            by_id = {c["id"]: c for c in report["checks"]}
            self.assertEqual(by_id["FW-FIT-U1"]["status"], "pass")
            self.assertEqual(by_id["FW-FIT-U3"]["status"], "unknown")
            self.assertEqual(by_id["FW-FIT-R14"]["status"], "fail")

    def test_oversized_inputs_are_unknown_and_completeness_tracks_supplied_files(self):
        from pcb_doctor.firmware_check import check_firmware

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = {"config": ".config", "dts": "zephyr.dts", "pcb": "board.kicad_pcb",
                     "schematic": "board.kicad_sch", "bom": "bom.csv", "referenceBin": "zephyr.bin",
                     "image": "release.bin", "elf": "zephyr.elf",
                     "header": "include/generated/zephyr/devicetree_generated.h"}
            for name in names.values():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("wb") as stream:
                    stream.truncate(MAX_INPUT_BYTES + 1)
            report = check_firmware(root, *(root / names[name] for name in ("pcb", "schematic", "bom", "image")))
            self.assertEqual((report["status"], report["completeness"], report["files"]), ("unknown", "full", {}))
            self.assertEqual({c["evidence"]["stage"] for c in report["checks"]}, set(names))
            self.assertTrue(all("大小上限" in c["message"] for c in report["checks"]))

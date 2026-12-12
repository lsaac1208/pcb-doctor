"""Chip-database policies and the external .eprj3 audit harness."""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from pcb_doctor import EvidenceError
from pcb_doctor.chip_db import is_fuse_or_bead, protection_kind
from pcb_doctor.pcb_sync import parse_epcb2
from test_pcb_sync import pad_record_id, record
from test_rules_ext import component, i2c_chip, mcu, passive, run_checks


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples"
FIXTURE = EXAMPLES / "pcb-sync" / "project"
_AUDIT_PATH = ROOT / "tools" / "audit_external_projects.py"
_SPEC = importlib.util.spec_from_file_location("audit_external_projects", _AUDIT_PATH)
audit = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(audit)


def wide(ref, terminals, **props):
    pads = list(terminals) + [(f"P{index}", "") for index in range(12)]
    return component(ref, pads, **props)


def spi_host(ref, prefix):
    return component(ref, [
        ("CS", f"{prefix}CS"),
        ("SCK", f"{prefix}SCK"),
        ("MOSI", f"{prefix}MOSI"),
        ("MISO", f"{prefix}MISO"),
    ] + [(f"P{index}", "") for index in range(8)])


def bme280():
    return component("U5", [
        ("GND", "GND"),
        ("CSB", "SPI_CS"),
        ("SDI/SDA", "SPI_MOSI"),
        ("SCK", "SPI_SCK"),
        ("SDO", "SPI_MISO"),
        ("VDDIO", "3V3"),
        ("GND", "GND"),
        ("VDD", "3V3"),
    ], **{"Manufacturer Part": "BME280"})


def lsm6(part):
    pins = [("NC", "")] * 14
    pins[0] = ("SDO/SA0", "IMU_MISO")
    pins[11] = ("CS", "IMU_CS")
    pins[12] = ("SCL", "IMU_SCK")
    pins[13] = ("SDA", "IMU_MOSI")
    return component("U5", pins, **{"Manufacturer Part": part})


class ChipDbTests(unittest.TestCase):
    def test_fuse_and_bead_recognition_skips_plain_jumpers(self):
        self.assertEqual(protection_kind("F1", {}), "ptc")
        self.assertEqual(protection_kind("F12A", {"Value": "0R"}), "ptc")
        self.assertEqual(protection_kind("R1", {"Manufacturer Part": "MF-MSMF050-2"}), "ptc")
        self.assertEqual(protection_kind("R2", {"Value": "JK-SMD0805"}), "ptc")
        self.assertEqual(protection_kind("R3", {"Name": "PTC resettable fuse"}), "ptc")
        self.assertEqual(protection_kind("FB1", {}), "ferrite")
        self.assertEqual(protection_kind("FB100", {"Value": "600R"}), "ferrite")
        self.assertEqual(protection_kind("R4", {"Manufacturer Part": "BLM18PG121SN1D"}), "ferrite")
        self.assertFalse(is_fuse_or_bead("R1", {"Value": "0R", "Manufacturer Part": "RC0402JR-070RL"}))
        self.assertFalse(is_fuse_or_bead("R1", {"Name": "jumper"}))
        self.assertFalse(is_fuse_or_bead("U1", {"Manufacturer Part": "CH340B"}))
        self.assertFalse(is_fuse_or_bead("C1", {"Value": "100nF"}))

    def test_external_rc_families_do_not_pass_when_reset_floats(self):
        cases = (
            ("STM32F103C8T6", "NRST", "STM32F103", "100 nF"),
            ("STM32F407VGT6", "NRST", "STM32F4", "100 nF"),
            ("CH32V203C8T6", "NRST", "CH32V203", "10 kΩ"),
            ("CH32V003F4P6", "NRST", "CH32V003", "100 nF"),
            ("ESP32-WROOM-32E", "EN", "ESP32-WROOM-32E", "不可悬空"),
            ("ESP32-S3-WROOM-1", "CHIP_PU", "ESP32-S3", "CHIP_PU"),
            ("nRF52840-QIAA", "NRST", "nRF52840", "nRESET"),
            ("RP2040", "RUN", "RP2040", "RUN"),
        )
        for part, pin, family, note in cases:
            with self.subTest(part=part, pin=pin):
                result, = run_checks(wide("U1", [(pin, "")], **{"Manufacturer Part": part}))
                self.assertEqual((result["ruleId"], result["status"], result["severity"]),
                                 ("R-MCU-RESET", "fail", "warning"))
                self.assertEqual(result["evidence"]["matchedPartFamily"], family)
                self.assertEqual(result["evidence"]["resetPolicy"], "external-rc")
                self.assertNotIn("internalResetPullup", result["evidence"])
                self.assertIn(note, result["fixHint"])
                self.assertNotEqual(result["status"], "pass")

    def test_plain_esp32_and_unrelated_run_pin_stay_generic(self):
        generic, = run_checks(wide("U1", [("NRST", "")], **{"Manufacturer Part": "ESP32"}))
        self.assertEqual(generic["status"], "fail")
        self.assertNotIn("matchedPartFamily", generic["evidence"])
        self.assertNotIn("internalResetPullup", generic["evidence"])
        self.assertEqual(run_checks(wide("U1", [("RUN", "")], **{"Manufacturer Part": "STM32G030"})), [])

    def test_external_rc_family_passes_with_a_real_pullup(self):
        result, = run_checks(
            wide("U1", [("NRST", "RESET")], **{"Manufacturer Part": "STM32F103C8T6"}),
            passive("R1", "3V3", "RESET", "10k"),
        )
        self.assertEqual(result["status"], "pass")
        self.assertNotIn("internalResetPullup", result["evidence"])
        self.assertNotIn("matchedPartFamily", result["evidence"])

    def test_tied_rp2040_run_pins_are_not_an_external_reset(self):
        first = wide("U1", [("RUN", "RESET")], **{"Manufacturer Part": "RP2040"})
        second = wide("U2", [("RUN", "RESET")], **{"Manufacturer Part": "RP2040"})
        self.assertFalse(any(item["status"] == "pass" for item in run_checks(first, second)))

    def test_spi_mux_table_covers_lsm6_and_bosch_parts(self):
        for part in ("LSM6DSL", "LSM6DSO"):
            with self.subTest(part=part):
                mode, = run_checks(lsm6(part), spi_host("U1", "IMU_"))
                self.assertEqual(mode["ruleId"], "R-BUS-MODE")
                self.assertEqual(mode["evidence"]["peer"], "U1")
                self.assertEqual(mode["status"], "pass")
        mode, = run_checks(bme280(), spi_host("U1", "SPI_"))
        self.assertEqual((mode["ruleId"], mode["evidence"]["peer"], mode["status"]),
                         ("R-BUS-MODE", "U1", "pass"))
        self.assertNotIn("I2C-PULLUP-SPI_MOSI", {item["id"] for item in run_checks(bme280(), spi_host("U1", "SPI_"))})

        broken = bme280()
        broken["pinInfoMap"]["2"]["net"] = "3V3"
        results = run_checks(broken, spi_host("U1", "SPI_"))
        self.assertNotIn("R-BUS-MODE", {item["ruleId"] for item in results})
        i2c = next(item for item in results if item["id"] == "I2C-PULLUP-SPI_MOSI")
        self.assertEqual(i2c["evidence"]["knownI2cPart"], "BME280")

        drifted = run_checks(bme280(), spi_host("U1", "SPI_"), drift=("U5", {"Manufacturer Part": "OTHER"}))
        self.assertNotIn("R-BUS-MODE", {item["ruleId"] for item in drifted})
        two_peers = run_checks(bme280(), spi_host("U1", "SPI_"), spi_host("U2", "SPI_"))
        self.assertNotIn("R-BUS-MODE", {item["ruleId"] for item in two_peers})

    def test_protection_parts_are_not_reported_as_zero_ohm_shorts(self):
        bead, = run_checks(
            i2c_chip(),
            passive("R1", "BUS_DATA", "3V3", "0R", **{"Manufacturer Part": "BLM18PG121SN1D"}),
        )
        self.assertEqual(bead["severity"], "warning")
        self.assertIn("磁珠", bead["message"])
        self.assertNotIn("直接短接", bead["message"])

        short, = run_checks(i2c_chip(), passive("R1", "BUS_DATA", "3V3", "0R"))
        self.assertEqual((short["status"], short["severity"]), ("fail", "critical"))

        fuse, = run_checks(
            mcu("RESET"),
            passive("R1", "RESET", "GND", "0R", **{"Name": "PTC resettable fuse"}),
        )
        self.assertEqual(fuse["severity"], "warning")
        self.assertIn("PTC", fuse["message"])
        self.assertNotIn("短接", fuse["message"])

        led, = run_checks(
            component("LED1", [("A", "LED_A"), ("K", "GND")]),
            passive("R1", "3V3", "LED_A", "0R", **{"Manufacturer Part": "BLM18PG600SN1D"}),
        )
        self.assertEqual(led["severity"], "warning")
        self.assertIn("磁珠", led["message"])
        self.assertNotIn("无法限制", led["message"])


class PublicEpcb2RegressionTests(unittest.TestCase):
    def _write(self, name, lines):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / name
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_layer_number_may_live_only_in_the_record_id(self):
        path = self._write("board.epcb2", [
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "board"}),
            record("LAYER", '["LAYER",9]', {"layerType": "SIGNAL", "layerName": "Inner1", "use": True}),
            record("COMPONENT", "c", {"layerId": 9, "x": 0, "y": 0, "angle": 0}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "U1"}),
        ])
        parsed = parse_epcb2(path)
        self.assertEqual(parsed["layers"][9], {"type": "SIGNAL", "name": "Inner1"})
        self.assertEqual(parsed["innerCopperLayers"], [9])
        self.assertEqual(parsed["components"]["U1"]["layerType"], "SIGNAL")

    def test_self_id_pad_net_does_not_reject_the_board_or_prove_a_pin(self):
        path = self._write("board.epcb2", [
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "board"}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 10, "y": 20, "angle": 0}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "U5"}),
            record("PAD", "e1", {"parentId": "c", "num": "1", "centerX": 0, "centerY": 0}),
            record("PAD_NET", pad_record_id("c", "1", "e1"), {"padNet": "VCC"}),
            record("PAD_NET", pad_record_id("c", "e58", "e58"), {"padNet": "GHOST"}),
        ])
        parsed = parse_epcb2(path)
        pads = parsed["components"]["U5"]["pads"]
        self.assertEqual(pads, {"1": ["VCC"]})
        self.assertNotIn("e58", pads)
        path.write_text(path.read_text(encoding="utf-8") + record(
            "PAD_NET", pad_record_id("c", "2", "missing"), {"padNet": "NET"},
        ) + "\n", encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "PAD_NET"):
            parse_epcb2(path)

    def test_three_part_pad_net_is_a_logical_pin_without_a_pad_element(self):
        path = self._write("board.epcb2", [
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "board"}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 0, "y": 0, "angle": 0}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "U9"}),
            record("PAD", "e1", {"parentId": "c", "num": "1", "centerX": 0, "centerY": 0}),
            record("PAD_NET", pad_record_id("c", "1", "e1"), {"padNet": "VCC"}),
            record("PAD_NET", '["PAD_NET","c","2"]', {"padNet": "SDA"}),
        ])
        parsed = parse_epcb2(path)
        self.assertEqual(parsed["components"]["U9"]["pads"], {"1": ["VCC"], "2": ["SDA"]})
        self.assertEqual(parsed["padNetCount"], 2)


class AuditHarnessTests(unittest.TestCase):
    def test_examples_audit_reports_metrics(self):
        rows = audit.audit_paths([EXAMPLES])
        self.assertGreaterEqual(len(rows), 3)
        self.assertTrue(all(row["ok"] for row in rows))
        for row in rows:
            self.assertEqual(set(audit.METRIC_FIELDS).issubset(row), True)
            self.assertIsInstance(row["componentCount"], int)
            self.assertGreaterEqual(row["componentCount"], 0)
            self.assertIsInstance(row["epcb2ParseSeconds"], float)
            self.assertIsInstance(row["outlinePresent"], bool)
        self.assertGreaterEqual(max(row["componentCount"] for row in rows), 1)
        markdown = audit.render_markdown(rows)
        self.assertIn("componentCount", markdown)
        self.assertIn("indexedComponents", markdown)
        document = json.loads(audit.render_json(rows))
        self.assertEqual(document["summary"]["failed"], 0)

    def test_skeleton_and_missing_path_do_not_abort_the_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = root / "empty" / "empty.eprj3"
            project.parent.mkdir()
            project.write_text('{"profile":{"pcbs":{}}}', encoding="utf-8")
            rows = audit.audit_paths([project, FIXTURE / "PCB Sync Fixture.eprj3", root / "missing.eprj3"])
        self.assertEqual(len(rows), 3)
        by_ok = {row["ok"]: row for row in rows}
        self.assertIn(False, {row["ok"] for row in rows})
        self.assertTrue(any(row["ok"] and row["componentCount"] == 3 for row in rows))
        self.assertTrue(any(row["error"] and "epcb2" in row["error"] for row in rows))
        self.assertTrue(any(row["error"] == "路径不存在" for row in rows))
        self.assertEqual(len(by_ok), 2)

    def test_multi_board_index_is_split_per_title(self):
        with tempfile.TemporaryDirectory() as tmp:
            project_root = Path(tmp) / "project"
            shutil.copytree(FIXTURE, project_root)
            project = project_root / "PCB Sync Fixture.eprj3"
            board = project_root / "pcb" / "PCB1.epcb2"
            shutil.copyfile(board, project_root / "pcb" / "PCB2.epcb2")
            index = json.loads(project.read_text(encoding="utf-8"))
            uuid = parse_epcb2(board)["pcbUuid"]
            index["profile"]["pcbs"]["second"] = {
                "uuid": uuid, "title": "PCB2", "board": "1331afba2dc9f351",
            }
            project.write_text(json.dumps(index), encoding="utf-8")
            rows = audit.audit_paths([project])
        self.assertEqual(sorted(row["project"].rsplit("#", 1)[-1] for row in rows), ["PCB1", "PCB2"])
        self.assertTrue(all(row["ok"] and row["componentCount"] == 3 for row in rows))

    def test_cli_markdown_on_repo_examples(self):
        completed = subprocess.run(
            [sys.executable, "-B", str(_AUDIT_PATH), str(FIXTURE), "--md"],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertIn("componentCount", completed.stdout)
        self.assertIn("PCB Sync Fixture.eprj3", completed.stdout)
        self.assertEqual(completed.stderr, "")


if __name__ == "__main__":
    unittest.main()

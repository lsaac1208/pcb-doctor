import copy
import json
from pathlib import Path
import tempfile
import unittest

from pcb_doctor import SCHEMA
from pcb_doctor.firmware_easyeda import (
    MANIFEST_SCHEMA, REPORT_SCHEMA, RULE_ID, check_easyeda_firmware,
)
from pcb_doctor.report_html import render_html_report


EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "badge-firmware"
HEADER = "Designator,Quantity,Value,Footprint,Manufacturer Part,Supplier Part\n"


def load(filename):
    return json.loads((EXAMPLE / filename).read_text(encoding="utf-8"))


def part(ref, *terminals):
    return {
        "props": {"Designator": ref},
        "pinInfoMap": {str(i): {"number": str(i), "name": name, "net": net}
                       for i, (name, net) in enumerate(terminals, 1)},
    }


def bom(values, identities=None):
    identities = identities or {}
    rows = []
    for ref, value in values.items():
        manufacturer, supplier = identities.get(ref, ("", ""))
        rows.append(f"{ref},1,{value},,{manufacturer},{supplier}\n")
    return HEADER + "".join(rows)


def findings(report):
    return {check["id"]: check for check in report["checks"]}


def pcb_project(root, components):
    """Write minimal native index and record logs for the real PCB reader."""
    def record(kind, identifier, value):
        return json.dumps({"type": kind, "id": identifier}) + "||" + json.dumps(value) + "|\n"

    project = root / "Test.eprj3"
    project.write_text(json.dumps({"profile": {"pcbs": {"a": {"title": "PCB1"}, "b": {"title": "PCB2"}}}}),
                       encoding="utf-8")
    folder = root / "pcb"
    folder.mkdir()
    rows = [record("DOCHEAD", "pcb", {"docType": "PCB", "uuid": "a"})]
    for ref, component in components.items():
        rows.extend((record("COMPONENT", ref, {}),
                     record("ATTR", f"{ref}-d", {"parentId": ref, "key": "Designator", "value": ref})))
        for pin in component["pinInfoMap"].values():
            identifier = json.dumps(["PAD_NET", ref, pin["number"], "element"])
            rows.append(record("PAD_NET", identifier, {"padNet": pin["net"]}))
    board = folder / "PCB1.epcb2"
    board.write_text("".join(rows), encoding="utf-8")
    return project


class EasyEDAFirmwareTests(unittest.TestCase):
    def setUp(self):
        self.components = {
            "MCU": part("MCU", ("PB7/I2C1_SDA", "data"), ("PB6/I2C1_SCL", "clock")),
            "S1": part("S1", ("SDA", "data"), ("SCL/SPC", "clock"), ("SA0", "GND"), ("CS", "3V3")),
            "R1": part("R1", ("1", "data"), ("2", "3V3")),
            "R2": part("R2", ("1", "clock"), ("2", "3V3")),
        }
        self.values = {"MCU": "", "S1": "", "R1": "4k7", "R2": "4.7kΩ"}
        self.identities = {}
        self.evidence = {
            "schema": SCHEMA, "project": "Test", "schematic": "Sheet",
            "variant": {"text": "Target"},
            "netlist": {"version": "2.0.0", "components": self.components}, "omittedRefs": [],
        }
        self.manifest = {
            "schema": MANIFEST_SCHEMA, "mcu": {"designator": "MCU"},
            "buses": {"primary": {"type": "i2c", "mcuPins": {"sda": "PB7", "scl": 2}}},
            "devices": [{"designator": "S1", "bus": "primary", "protocol": "i2c",
                         "pins": {"sda": "1", "scl": "SPC"}, "address": "0x6a",
                         "addressStrap": {"baseAddress": "0x6a", "bits": [{"pin": "SA0", "bit": 0}]},
                         "modeStrap": {"pin": "CS", "expect": "rail"}}],
        }

    def check(self, **kwargs):
        self.evidence["basisBom"] = bom(self.values, self.identities)
        self.evidence["effectiveBom"] = bom({ref: value for ref, value in self.values.items()
                                            if ref not in self.evidence["omittedRefs"]}, self.identities)
        return check_easyeda_firmware(self.evidence, self.manifest, **kwargs)

    def test_address_strap_requires_at_least_one_bit(self):
        self.manifest["devices"][0]["addressStrap"]["bits"] = []
        report = self.check()
        self.assertEqual(report["status"], "unknown")
        self.assertIn("addressStrap.bits", findings(report)["FW-EEDA-INPUT"]["message"])

    def test_declared_parts_require_manufacturer_identity(self):
        self.manifest["mcu"]["part"] = "MCU-1"
        self.manifest["devices"][0]["part"] = "SENSOR-1"
        for source in ("blank", "netlist", "both"):
            if source == "netlist":
                self.components["MCU"]["props"]["Manufacturer Part"] = "MCU-1"
                self.components["S1"]["props"]["Manufacturer Part"] = "SENSOR-1"
            if source == "both":
                self.identities.update(MCU=("MCU-1", ""), S1=("SENSOR-1", ""))
            checks = findings(self.check())
            for ref in ("MCU", "S1"):
                with self.subTest(source=source, ref=ref):
                    self.assertEqual(checks[f"FW-EEDA-FIT-{ref}"]["status"] == "pass", source == "both")

    def test_spi_pin_alias_across_independent_buses_is_shared(self):
        self.components.clear()
        self.values = {"MCU": "", "U5": "", "U6": ""}
        self.components["MCU"] = part("MCU", ("GPIO/CS0", "select"),
                                      *((name, name) for name in ("K1", "I1", "O1", "K2", "I2", "O2")))
        self.manifest.update(buses={}, devices=[])
        for i, ref in enumerate(("U5", "U6"), 1):
            bus = f"spi{i}"
            pins = dict(sck=f"K{i}", miso=f"I{i}", mosi=f"O{i}")
            self.components[ref] = part(ref, *((n, n) for n in pins.values()), ("CS", "select"))
            self.manifest["buses"][bus] = {"type": "spi", "mcuPins": pins}
            self.manifest["devices"].append(dict(designator=ref, bus=bus, protocol="spi",
                                                 mcuCsPin="CS0" if i == 1 else 1, pins=dict(pins, cs="CS")))
        report = self.check()
        self.assertEqual(report["status"], "unknown")
        shared = findings(report)["FW-EEDA-CS-SHARED-U5"]["evidence"]
        self.assertEqual(shared["devices"], ["U5", "U6"])
        self.assertEqual(shared["mcuPins"], ["1"])
        self.evidence["omittedRefs"] = ["U6"]
        self.assertNotIn("FW-EEDA-CS-SHARED-U5", findings(self.check()))

    def test_healthy_formats_and_pin_selectors(self):
        report = self.check()
        self.assertEqual((report["schema"], report["status"], report["healthScore"]), (REPORT_SCHEMA, "pass", 100))
        self.assertEqual(report["variant"], "Target")
        self.assertTrue(all(check["ruleId"] == RULE_ID for check in report["checks"]))
        self.assertFalse(report["repairPlan"]["applicable"])
        self.assertEqual(findings(report)["FW-EEDA-PULLUP-primary-sda"]["evidence"]["equivalentOhms"], 4700)

    def test_external_module_is_not_the_header_manufacturer_part(self):
        self.components["S1"]["props"].update({"Manufacturer Part": "HDR-4", "FootprintName": "HDR-TH_4P"})
        self.manifest["devices"][0]["part"] = "Temperature sensor (External)"
        self.identities["S1"] = ("HDR-4", "C42")
        self.check()
        for key in ("basisBom", "effectiveBom"):
            self.evidence[key] = self.evidence[key].replace(",,HDR-4,", ",HDR-TH_4P,HDR-4,")
        item = findings(check_easyeda_firmware(self.evidence, self.manifest))["FW-EEDA-FIT-S1"]
        self.assertEqual(item["status"], "unknown")
        self.assertTrue(item["evidence"]["externalModule"])
        # A true socket substitution is still caught even on a module header.
        self.evidence["effectiveBom"] = self.evidence["effectiveBom"].replace("HDR-4", "OTHER")
        self.assertEqual(findings(check_easyeda_firmware(self.evidence, self.manifest))["FW-EEDA-FIT-S1"]["status"], "fail")

    def test_ground_and_rail_address_straps(self):
        self.components["S1"]["pinInfoMap"]["3"]["net"] = "3V3_IO"
        check = findings(self.check())["FW-EEDA-ADDR-S1"]
        self.assertEqual((check["status"], check["severity"]), ("fail", "critical"))
        self.assertEqual(check["evidence"]["firmwareAddress"], "0x6a")
        self.assertEqual(check["evidence"]["hardwareAddress"], "0x6b")
        self.assertEqual(check["evidence"]["strapPins"][0]["level"], 1)
        self.components["S1"]["pinInfoMap"]["3"]["net"] = "RETURN"
        self.assertEqual(self.check(ground="RETURN")["status"], "pass")

    def test_regulator_output_on_arbitrary_net(self):
        regulator = part("U9", ("VIN", "5V"), ("OUT", "digital-supply"))
        regulator["props"]["Description"] = "LDO voltage regulator"
        self.components["U9"] = regulator
        self.values["U9"] = ""
        for ref, number in (("R1", "2"), ("R2", "2"), ("S1", "4")):
            self.components[ref]["pinInfoMap"][number]["net"] = "digital-supply"
        self.assertEqual(self.check()["status"], "pass")

    def test_hardware_address_collision_on_physically_identical_bus(self):
        self.components["S2"] = part("S2", ("SDA", "data"), ("SCL", "clock"), ("SA0", "GND"), ("CS", "3V3"))
        self.values["S2"] = ""
        self.manifest["buses"]["secondary"] = copy.deepcopy(self.manifest["buses"]["primary"])
        second = copy.deepcopy(self.manifest["devices"][0])
        second.update(designator="S2", bus="secondary", pins={"sda": "SDA", "scl": "SCL"}, address="0x6b")
        self.manifest["devices"].append(second)
        collision = findings(self.check())["FW-EEDA-ADDR-CONFLICT-primary"]
        self.assertEqual((collision["status"], collision["severity"]), ("fail", "critical"))
        self.assertEqual(collision["evidence"]["conflicts"], {"0x6a": ["S1", "S2"]})
        self.components["S2"]["pinInfoMap"]["3"]["net"] = "3V3"
        self.assertEqual(self.check()["status"], "pass")

    def test_dnp_external_device_and_pullup(self):
        self.evidence["omittedRefs"] = ["S1", "R1"]
        checks = findings(self.check())
        self.assertEqual(checks["FW-EEDA-FIT-S1"]["status"], "fail")
        self.assertEqual(checks["FW-EEDA-FIT-S1"]["severity"], "critical")
        self.assertIn("DNP", checks["FW-EEDA-FIT-S1"]["message"])
        self.assertEqual(checks["FW-EEDA-PULLUP-primary-sda"]["status"], "fail")

    def test_library_pullups_record_evidence_for_each_resistor(self):
        name = "4.7KΩ(4701) ±1% 编带"
        self.values.update(R1="", R2="", R3="")
        self.components["R3"] = part("R3", ("1", "3V3"), ("2", "data"))
        self.components["R1"]["props"].update(Value="", **{
            "LCSC Part Name": name, "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162",
        })
        self.identities["R1"] = ("0603WAF4701T5E", "C23162")
        self.components["R2"]["props"].update(Description="额定电压:75V;阻值：4.7kΩ；")
        self.components["R3"]["props"].update(**{"LCSC Part Name": name})
        checks = findings(self.check())
        for signal, expected_ohms, sources in (
            ("sda", 2350, [("R1", "LCSC Part Name", name), ("R3", "LCSC Part Name", name)]),
            ("scl", 4700, [("R2", "Description", "")]),
        ):
            with self.subTest(signal=signal):
                check = checks[f"FW-EEDA-PULLUP-primary-{signal}"]
                self.assertEqual(check["status"], "pass")
                self.assertEqual(check["evidence"]["equivalentOhms"], expected_ohms)
                resistors = check["evidence"]["resistors"]
                self.assertEqual([(r["designator"], r["valueSource"], r["lcscPartName"]) for r in resistors], sources)
        self.evidence["omittedRefs"] = ["R1", "R3"]
        check = findings(self.check())["FW-EEDA-PULLUP-primary-sda"]
        self.assertEqual(check["status"], "fail")
        self.assertEqual(check["evidence"]["resistors"], [])

    def test_library_pullup_blocks_ambiguity_explicit_markers_and_identity_drift(self):
        props = self.components["R1"]["props"]
        props.update(Description="阻值:4.7kΩ;", **{"Manufacturer Part": "4701", "Supplier Part": "C23162"})
        for value, name, identity in (
            ("TBD", "4.7kΩ", ("4701", "C23162")), ("DNP", "4.7kΩ", ("4701", "C23162")),
            ("", "1kΩ/10kΩ", ("4701", "C23162")),
            ("", "4.7kΩ", ("4701", "C21190")), ("", "4.7kΩ", ("1001", "C23162")),
        ):
            with self.subTest(value=value, name=name, identity=identity):
                props["LCSC Part Name"] = name
                self.values["R1"] = value
                self.identities["R1"] = identity
                check = findings(self.check())["FW-EEDA-PULLUP-primary-sda"]
                self.assertEqual(check["status"], "unknown")
                resistor, = check["evidence"]["resistors"]
                self.assertIsNone(resistor["ohms"])
                self.assertNotIn("valueSource", resistor)

    def test_zero_missing_bad_and_parallel_pullups(self):
        for value, expected in (("0Ω", ("fail", "critical")), ("unreadable", ("unknown", "critical"))):
            with self.subTest(value=value):
                self.values["R1"] = value
                check = findings(self.check())["FW-EEDA-PULLUP-primary-sda"]
                self.assertEqual((check["status"], check["severity"]), expected)
        self.components["R3"] = part("R3", ("1", "3V3"), ("2", "data"))
        self.values.update(R1="1k", R3="1k")
        check = findings(self.check())["FW-EEDA-PULLUP-primary-sda"]
        self.assertEqual((check["status"], check["severity"]), ("fail", "warning"))
        self.assertEqual(check["evidence"]["equivalentOhms"], 500)
        self.components["R3"]["pinInfoMap"]["1"]["net"] = "5V"
        self.assertEqual(findings(self.check())["FW-EEDA-PULLUP-primary-sda"]["status"], "unknown")
        for ref in ("R1", "R3"):
            del self.components[ref]
            del self.values[ref]
        check = findings(self.check())["FW-EEDA-PULLUP-primary-sda"]
        self.assertEqual((check["status"], check["severity"]), ("fail", "critical"))

    def test_floating_signal_and_duplicate_pin_are_unknown(self):
        for net in ("", "SENSOR_IRQ"):
            with self.subTest(net=net):
                self.components["S1"]["pinInfoMap"]["3"]["net"] = net
                report = self.check()
                self.assertEqual(report["status"], "unknown")
                self.assertIsNone(findings(report)["FW-EEDA-ADDR-S1"]["evidence"]["hardwareAddress"])
        self.components["S1"]["pinInfoMap"]["5"] = {"number": "5", "name": "ALT/SPC", "net": "clock"}
        self.assertEqual(findings(self.check())["FW-EEDA-BUS-S1-scl"]["status"], "unknown")

    def test_input_validation(self):
        self.assertEqual(check_easyeda_firmware({}, {})["status"], "unknown")
        self.check()
        for key, value in (("basisBom", None), ("omittedRefs", ["S1"]), ("netlist", {"version": "1"})):
            with self.subTest(key=key):
                evidence = dict(self.evidence, **{key: value})
                self.assertEqual(check_easyeda_firmware(evidence, self.manifest)["status"], "unknown")
        self.components["duplicate"] = self.components["MCU"]
        self.assertEqual(self.check()["status"], "unknown")
        del self.components["duplicate"]
        self.manifest["devices"].append(self.manifest["devices"][0])
        self.assertEqual(self.check()["status"], "unknown")

    def test_native_project_cross_checks_pads(self):
        with tempfile.TemporaryDirectory() as directory:
            pcb_components = copy.deepcopy(self.components)
            project = pcb_project(Path(directory), pcb_components)
            self.assertEqual(self.check(project_path=project)["status"], "unknown")
            self.assertEqual(self.check(project_path=project, pcb_name="PCB1")["status"], "pass")
            board = project.parent / "pcb" / "PCB1.epcb2"
            original = board.read_text(encoding="utf-8")
            for net, altered, identifier, status in (
                ("clock", "other", "BUS-S1-scl", "fail"),
                ("data", "$auto", "BUS-S1-sda", "unknown"),
                ("GND", "3V3", "ADDR-S1", "fail"),
                ("3V3", "GND", "MODE-S1", "fail"),
                ("3V3", "GND", "PULLUP-primary-sda", "fail"),
            ):
                with self.subTest(identifier=identifier):
                    lines = original.splitlines(keepends=True)
                    ref = "R1" if identifier.startswith("PULLUP") else "S1"
                    for i, line in enumerate(lines):
                        if f'\\"{ref}\\"' in line and f'"padNet": "{net}"' in line:
                            lines[i] = line.replace(f'"padNet": "{net}"', f'"padNet": "{altered}"')
                    board.write_text("".join(lines), encoding="utf-8")
                    selected = findings(self.check(project_path=project, pcb_name="a"))
                    self.assertEqual(selected[f"FW-EEDA-{identifier}"]["status"], status)

    def test_html_escapes_finding_and_serializes_report(self):
        payload = "<script>alert(123456789)</script>"
        self.evidence["project"] = payload
        self.manifest["devices"][0]["designator"] = payload
        report = json.loads(json.dumps(self.check()))
        html = render_html_report(report)
        self.assertIn("&lt;script&gt;alert(123456789)&lt;/script&gt;", html)
        self.assertNotIn(payload, html)

    def test_spi_cs_shorted_to_another_bus_signal_fails(self):
        self.manifest["buses"]["aux"] = {"type": "spi", "mcuPins": {"sck": "PB7", "miso": "PB6", "mosi": "3"}}
        self.components["S2"] = part("S2", ("SCK", "clock"), ("MISO", "other"), ("MOSI", "aux_mosi"), ("CS", "data"))
        self.components["MCU"]["pinInfoMap"]["3"] = {"number": "3", "name": "PB5", "net": "aux_mosi"}
        self.components["MCU"]["pinInfoMap"]["4"] = {"number": "4", "name": "PA4", "net": "data"}
        self.values["S2"] = ""
        self.manifest["devices"].append({
            "designator": "S2", "bus": "aux", "protocol": "spi",
            "pins": {"sck": "SCK", "miso": "MISO", "mosi": "MOSI", "cs": "CS"},
            "mcuCsPin": "4",
        })
        cs = findings(self.check())["FW-EEDA-BUS-S2-cs"]
        self.assertEqual((cs["status"], cs["severity"]), ("fail", "critical"))


class BadgeFirmwareReplayTests(unittest.TestCase):
    def test_swapped_bom_and_manifest_part_are_not_fitted_matches(self):
        evidence = load("badge-snapshot.json")
        manifest = load("manifest-healthy.json")
        wrong = evidence["effectiveBom"].replace("LSM6DS3TR-C,C967633", "HT16K33A-28SOP,C5444737")
        report = check_easyeda_firmware(dict(evidence, effectiveBom=wrong), manifest)
        item = findings(report)["FW-EEDA-FIT-U5"]
        self.assertEqual(item["status"], "fail")
        self.assertIn("Manufacturer Part", item["evidence"]["conflicts"])
        manifest["devices"][-1]["part"] = "HT16K33A-28SOP"
        report = check_easyeda_firmware(evidence, manifest)
        self.assertEqual(findings(report)["FW-EEDA-FIT-U5"]["status"], "fail")
        manifest = load("manifest-healthy.json")
        manifest["mcu"]["part"] = "different-mcu"
        self.assertEqual(findings(check_easyeda_firmware(evidence, manifest))["FW-EEDA-FIT-U1"]["status"], "fail")

    def test_empty_or_ambiguous_spi_manifest_cannot_pass(self):
        evidence = load("badge-snapshot.json")
        manifest = load("manifest-healthy.json")
        for change in ({"buses": {}}, {"devices": []}):
            self.assertEqual(check_easyeda_firmware(evidence, dict(manifest, **change))["status"], "unknown")
        components = evidence["netlist"]["components"]
        other = copy.deepcopy(next(row for row in components.values() if row["props"]["Designator"] == "U5"))
        other["props"]["Designator"] = "U9"
        components["duplicate-sensor"] = other
        for key in ("basisBom", "effectiveBom"):
            evidence[key] = evidence[key].replace("U5,1,", '"U5,U9",2,')
        manifest["buses"]["alias"] = manifest["buses"]["spi2"]
        manifest["devices"].append(dict(manifest["devices"][-1], designator="U9", bus="alias"))
        report = check_easyeda_firmware(evidence, manifest)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(findings(report)["FW-EEDA-CS-SHARED-U5"]["evidence"]["devices"], ["U5", "U9"])

    def test_reference_and_regressions(self):
        evidence = load("badge-snapshot.json")
        for name, status, score in (("healthy", "pass", 100), ("wrong-addr", "fail", 75), ("wrong-bus", "fail", 10)):
            with self.subTest(case=name):
                report = check_easyeda_firmware(evidence, load(f"manifest-{name}.json"))
                self.assertEqual((report["status"], report["healthScore"]), (status, score))
                checks = findings(report)
                if name == "wrong-addr":
                    self.assertEqual(checks["FW-EEDA-ADDR-U2"]["status"], "fail")
                if name == "wrong-bus":
                    for identifier in ("MODE-U5", "BUS-U5-sda", "BUS-U5-scl"):
                        self.assertEqual(checks[f"FW-EEDA-{identifier}"]["status"], "fail")
                self.assertTrue(render_html_report(report).startswith("<!DOCTYPE html>"))

    def test_matrix_address_depends_on_complete_load_topology(self):
        evidence = load("badge-snapshot.json")
        led = next(row for row in evidence["netlist"]["components"].values()
                   if row["props"]["Designator"] == "LED1")
        led["pinInfoMap"]["1"]["net"] = "5V"
        report = check_easyeda_firmware(evidence, load("manifest-healthy.json"))
        self.assertEqual(report["status"], "unknown")
        self.assertEqual(findings(report)["FW-EEDA-ADDR-U2"]["status"], "unknown")
        self.assertEqual(findings(report)["FW-EEDA-ADDR-U3"]["status"], "pass")

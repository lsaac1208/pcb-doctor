import contextlib
import copy
from decimal import Decimal, Inexact, localcontext
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

from pcb_doctor import bom_items, parse_ohms, read_ohms, resolve_resistor_ohms
from pcb_doctor.diff import compare
from pcb_doctor.repair import fix, project_digest
from pcb_doctor.rules import audit, between
from scripts import pcb_doctor as cli


ROOT = Path(__file__).resolve().parents[1]
USB = ROOT / "examples" / "usb-c-cc"
POWER = ROOT / "examples" / "power-mcu"
SOURCE = USB / "project" / "PCB Doctor USB-C CC Assembly Fixture.eprj3"
EVAR = Path("sch/Schematic1/Schematic1.evar")
PAGE = Path("sch/Schematic1/P1.esch2")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def components(data):
    return {item["props"]["Designator"]: item for item in data["netlist"]["components"].values()}


def findings(report, rule, status=None):
    return [item for item in report["checks"] if item["ruleId"] == rule
            and (not status or item["status"] == status)]


def run_cli(*args, code=0):
    run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "pcb_doctor.py"), *map(str, args)],
                         capture_output=True, text=True, cwd=ROOT.parent)
    if run.returncode != code:
        raise AssertionError(f"Expected exit {code}, got {run.returncode}\n{run.stdout}\n{run.stderr}")
    return json.loads(run.stdout)


class ResistorValueTests(unittest.TestCase):
    def test_parse_complete_resistance_and_preserve_legacy_reader(self):
        for value, expected in ((" 4.7 kΩ ", "4700"), ("4k7", "4700"), ("4K7", "4700"),
                                ("0R", "0"), ("22R", "22"), ("1M5", "1500000"),
                                ("1m5", "0.0015"), ("1 mΩ", "0.001"), ("1 Mohms", "1000000"),
                                ("330 OHMS", "330"), ("100 ohm", "100"), ("0", "0")):
            with self.subTest(value=value):
                self.assertEqual(parse_ohms(value), Decimal(expected))
        for value in (None, "", "TBD", "DNP", "unmarked", "1kΩ/10kΩ", "1kΩ ±1%", "100mW", "75V", "1 00"):
            with self.subTest(value=value):
                self.assertIsNone(parse_ohms(value))
        with localcontext() as context:
            context.prec = 2
            context.traps[Inexact] = True
            self.assertEqual(parse_ohms("123.45MΩ"), Decimal("123450000"))
        self.assertEqual(read_ohms("4.7KΩ"), Decimal(4700))
        self.assertIsNone(read_ohms("4K7"))

    def test_resolver_uses_unique_resistance_from_identical_parts(self):
        row = {"Value": " ", "Supplier Part": " C23162", "Manufacturer Part": "0603WAF4701T5E "}
        props = {"Value": "", "Supplier Part": "C23162", "Manufacturer Part": "0603WAF4701T5E"}
        for name, description, expected in (
            ("0603 4.7KΩ(4701) ±1% 100mW 75V", "阻值:10kΩ;", (Decimal(4700), "LCSC Part Name")),
            ("4.7KΩ(4701) / 4700 ohms", "", (Decimal(4700), "LCSC Part Name")),
            ("贴片电阻,4.7kΩ,±1%", "", (Decimal(4700), "LCSC Part Name")),
            ("4.7kΩ/4k7", "", (Decimal(4700), "LCSC Part Name")),
            ("4.7kΩ/0603", "", (Decimal(4700), "LCSC Part Name")),
            ("10kΩ ±1% 1/10W", "", (Decimal(10000), "LCSC Part Name")),
            ("0603 (4701) ±1% 75V", "阻值：4.7kΩ；额定电压:75V", (Decimal(4700), "Description")),
            ("1kΩ/10kΩ", "阻值:4.7kΩ;", (None, None)),
            ("5.1kΩ/51k", "", (None, None)),
            ("51k/5.1kΩ", "", (None, None)),
            ("1kΩ/4k7", "", (None, None)),
            ("22,1kΩ", "", (None, None)),
            ("0,47Ω", "", (None, None)),
            ("10,0kΩ", "", (None, None)),
            ("1,0kΩ", "", (None, None)),
            ("", "阻值:22,1kΩ;精度:1%", (None, None)),
            ("", "阻值:5.1kΩ/51k;", (None, None)),
            ("", "阻值:1kΩ/10kΩ;", (None, None)),
            ("", "阻值:4701;备注: 1kΩ", (None, None)),
            ("", "精度:1%; 阻值:4.7k; 备注: 1kΩ", (None, None)),
            ("", "阻值:\n备注:1kΩ", (None, None)),
        ):
            with self.subTest(name=name, description=description):
                self.assertEqual(resolve_resistor_ohms(row, dict(props, **{
                    "LCSC Part Name": name, "Description": description,
                })), expected)
        props["LCSC Part Name"] = "4.7KΩ(4701) ±1% 编带"
        for value, ohms in (("TBD", None), ("DNP", None), ("unmarked", None), ("10k", Decimal(10000))):
            with self.subTest(value=value):
                self.assertEqual(resolve_resistor_ohms(dict(row, Value=value), props), (ohms, None))
        for drift in ({"Value": "4.7k"}, {"Supplier Part": "C21190"}, {"Manufacturer Part": "different"}):
            with self.subTest(drift=drift):
                self.assertEqual(resolve_resistor_ohms(row, dict(props, **drift)), (None, None))
        self.assertEqual(resolve_resistor_ohms(row), (None, None))
        self.assertEqual(resolve_resistor_ohms({}, {"LCSC Part Name": "4.7kΩ"}), (None, None))


class AuditTests(unittest.TestCase):
    def test_usb_auto_detection_and_gated_plan(self):
        report = audit(load(USB / "r2-dnp.json"))
        self.assertEqual((report["schema"], report["status"], report["healthScore"]),
                         ("pcb-doctor/report/v2", "fail", 75))
        cc = findings(report, "R-USBC-CC")
        self.assertEqual([(item["id"], item["status"]) for item in cc],
                         [("USBC-CC-A5", "pass"), ("USBC-CC-B5", "fail")])
        self.assertEqual(cc[1]["target"], {"designator": "R2", "pin": "J1.B5", "net": "CC2"})
        self.assertEqual((cc[1]["evidence"]["basisPresent"], cc[1]["evidence"]["effectivePresent"]), (True, False))
        self.assertEqual(report["summary"]["fixableCount"], 1)
        plan = report["repairPlan"]
        self.assertTrue(plan["applicable"])
        self.assertEqual(plan["variant"], "R2-DNP")
        action, = plan["actions"]
        self.assertEqual((action["actionId"], action["kind"], action["designator"]),
                         ("FIX-001", "restore-variant-assembly", "R2"))
        self.assertEqual(action["preconditions"],
                         {"inBasisBom": True, "inEffectiveBom": False, "evarOverride": {"Add into BOM": "no"}})
        self.assertFalse(findings(report, "R-PWR-DECOUP"))

    def test_usb_short_missing_resistor_and_mismatched_parts(self):
        data = load(USB / "basis.json")
        parts = components(data)
        parts["J1"]["pinInfoMap"]["B5"]["net"] = "CC1"
        self.assertEqual(len(findings(audit(data), "R-USBC-CC", "fail")), 2)
        parts["J1"]["pinInfoMap"]["B5"]["net"] = "CC2"
        parts["R2"]["pinInfoMap"]["1"]["net"] = ""
        self.assertEqual(len(findings(audit(data), "R-USBC-CC", "fail")), 1)
        parts["R2"]["pinInfoMap"]["1"]["net"] = "CC2"
        parts["R2"]["props"]["Supplier Part"] = "C1"
        self.assertEqual(len(findings(audit(data), "R-USBC-CC", "fail")), 1)
        parts["R2"]["props"]["Supplier Part"] = "C23186"
        data["basisBom"] = data["basisBom"].replace("5.1kΩ", "10kΩ")
        data["effectiveBom"] = data["basisBom"]
        for ref in ("R1", "R2"):
            parts[ref]["props"]["Value"] = "10kΩ"
        self.assertEqual(len(findings(audit(data), "R-USBC-CC", "fail")), 2)

    def test_usb_zero_ohm_bridge(self):
        data = load(USB / "basis.json")
        bridge = copy.deepcopy(components(data)["R1"])
        bridge["props"].update(Designator="R3", Value="0R")
        bridge["pinInfoMap"]["2"]["net"] = "CC2"
        data["netlist"]["components"]["bridge"] = bridge
        data["basisBom"] += "3\t1\t0Ω\tR3\tR0603\t0R\t0R\tUNI-ROYAL\tC23186\tLCSC\n"
        data["effectiveBom"] = data["basisBom"]
        self.assertEqual(len(findings(audit(data), "R-USBC-CC", "fail")), 2)

        bridge["props"].update(Value="", **{"Manufacturer Part": "0R", "LCSC Part Name": "0Ω ±5% 100mW"})
        data["basisBom"] = data["basisBom"].replace("\tR3\tR0603\t0R\t", "\tR3\tR0603\t\t")
        data["effectiveBom"] = data["basisBom"]
        failures = findings(audit(data), "R-USBC-CC", "fail")
        self.assertEqual(len(failures), 2)
        for failure in failures:
            self.assertEqual(failure["evidence"]["bridgeResistor"], "R3")
            self.assertEqual(failure["evidence"]["valueSource"], "LCSC Part Name")
            self.assertEqual(failure["evidence"]["lcscPartName"], "0Ω ±5% 100mW")

    def test_usb_fallback_preserves_dnp_repair_and_blocks_drift(self):
        data = load(USB / "r2-dnp.json")
        for component in (components(data)[ref] for ref in ("R1", "R2")):
            component["props"]["Value"] = ""
        for bom in ("basisBom", "effectiveBom"):
            data[bom] = data[bom].replace("\tR0603\t5.1kΩ\t", "\tR0603\t\t")
        passed, missing = findings(audit(data), "R-USBC-CC")
        self.assertEqual((passed["status"], missing["status"], missing["fixable"]), ("pass", "fail", True))
        for check in (passed, missing):
            self.assertEqual(check["evidence"]["valueSource"], "LCSC Part Name")
            self.assertEqual(check["evidence"]["lcscPartName"], "厚膜电阻 5.1kΩ ±1%")

        for original, changed in (("C23186", "C999"), ("0603WAF5101T5E", "another-part")):
            with self.subTest(changed=changed):
                drift = {bom: data[bom].replace(original, changed) for bom in ("basisBom", "effectiveBom")}
                fitted, dnp = findings(audit(dict(data, **drift)), "R-USBC-CC")
                self.assertEqual((fitted["status"], dnp["status"], dnp["fixable"]), ("unknown", "fail", False))
                self.assertNotIn("valueSource", fitted["evidence"])
                self.assertNotIn("valueSource", dnp["evidence"])

    def test_easyeda_voltage_rated_in_power_audit(self):
        for ref, rating, status, nominal in (("C1", "6.3V", "fail", 5), ("C2", "6.3V", "pass", 3.3),
                                             ("C1", "10V", "pass", 5), ("C1", "50V", "pass", 5),
                                             ("C1", "16VDC", "pass", 5), ("C1", "TBD", "unknown", 5)):
            with self.subTest(ref=ref, rating=rating):
                data = load(POWER / "healthy.json")
                props = components(data)[ref]["props"]
                del props["Voltage Rating"]
                props["Voltage Rated"] = rating
                check, = [item for item in findings(audit(data), "R-PWR-DECOUP")
                          if item["id"].endswith(f"-VOLTAGE-{ref}")]
                self.assertEqual((check["status"], check["severity"]), (status, "warning"))
                self.assertEqual(check["evidence"]["ratings"], {"Voltage Rated": rating})
                self.assertEqual(check["evidence"]["nominalVoltage"], nominal)
                self.assertAlmostEqual(check["evidence"]["minimumVoltage"], 1.5 * nominal)

    def test_power_dnp_low_voltage_and_bom_drift(self):
        healthy = audit(load(POWER / "healthy.json"))
        self.assertEqual((healthy["status"], healthy["healthScore"]), ("pass", 100))
        self.assertFalse(findings(healthy, "R-USBC-CC"))
        self.assertFalse(healthy["repairPlan"]["applicable"])
        report = audit(load(POWER / "faulty.json"))
        self.assertEqual((report["status"], report["healthScore"]), ("fail", 55))
        low, absent = findings(report, "R-PWR-DECOUP", "fail")
        self.assertEqual((low["target"]["designator"], low["evidence"]["minimumVoltage"]), ("C1", 7.5))
        self.assertEqual((absent["target"]["designator"], absent["evidence"]["effectivePresent"]), ("C3", False))
        action, = report["repairPlan"]["actions"]
        self.assertEqual(action["designator"], "C3")
        drift, = findings(report, "R-BOM-SYNC", "fail")
        self.assertEqual(set(drift["evidence"]["discrepancies"]["effectiveBom"]),
                         {"Footprint", "Supplier Part", "Manufacturer Part"})

    def test_power_capacitor_not_drawn(self):
        data = load(POWER / "healthy.json")
        data["netlist"]["components"] = {
            key: value for key, value in data["netlist"]["components"].items()
            if value["props"]["Designator"] != "C3"
        }
        data["basisBom"] = "\n".join(line for line in data["basisBom"].splitlines() if "\tC3\t" not in line)
        data["effectiveBom"] = data["basisBom"]
        report = audit(data)
        absent, = findings(report, "R-PWR-DECOUP", "fail")
        self.assertEqual(absent["evidence"]["capacitors"], [])
        self.assertFalse(absent["fixable"])

    def test_bom_trace_datasheet_is_informational_with_valid_part_number(self):
        for missing_part, missing_datasheet in ((False, True), (True, False), (True, True)):
            with self.subTest(missing_part=missing_part, missing_datasheet=missing_datasheet):
                data = load(POWER / "healthy.json")
                props = components(data)["U2"]["props"]
                if missing_part:
                    props["Supplier Part"] = ""
                if missing_datasheet:
                    props.pop("Datasheet")
                report = audit(data)
                trace = next(check for check in report["checks"] if check["id"] == "BOM-TRACE-U2")
                if missing_part:
                    self.assertEqual((trace["status"], trace["severity"]), ("fail", "warning"))
                    self.assertIn("缺少有效的立创料号", trace["message"])
                    self.assertIn("、Datasheet" if missing_datasheet else "已记录 Datasheet", trace["message"])
                else:
                    self.assertEqual((trace["status"], trace["severity"], trace["fixHint"]), ("pass", "info", ""))
                    self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))

    def test_two_pin_power_header_does_not_supply_decoupling(self):
        data = load(POWER / "healthy.json")
        part = components(data)["C1"]
        part["props"]["Designator"] = "CN1"
        data["basisBom"] = data["basisBom"].replace("C1,C2", "CN1,C2")
        data["effectiveBom"] = data["basisBom"]
        missing, = findings(audit(data), "R-PWR-DECOUP", "fail")
        self.assertEqual(missing["target"]["net"], "5V")

    def test_bom_without_dnp_and_unknown_blocks_plan(self):
        data = load(USB / "r2-dnp.json")
        data["omittedRefs"] = []
        report = audit(data)
        self.assertEqual((report["status"], report["healthScore"]), ("unknown", 50))
        self.assertTrue(findings(report, "R-EVAR-DIFF", "unknown"))
        self.assertTrue(findings(report, "R-BOM-SYNC", "fail"))
        self.assertFalse(report["repairPlan"]["applicable"])

    def test_wrong_variant_duplicate_and_empty_boms_are_unknown(self):
        for case in ("wrong variant", "duplicate BOM", "duplicate declared", "empty BOM", "extra ref"):
            with self.subTest(case=case):
                data = load(USB / "r2-dnp.json")
                if case == "wrong variant":
                    data["effectiveBom"] = data["basisBom"]
                elif case == "duplicate BOM":
                    data["effectiveBom"] += data["effectiveBom"].splitlines()[1] + "\n"
                elif case == "duplicate declared":
                    data["omittedRefs"].append("R2")
                elif case == "empty BOM":
                    data["effectiveBom"] = data["effectiveBom"].splitlines()[0] + "\n"
                else:
                    data["effectiveBom"] += data["effectiveBom"].splitlines()[2].replace("\tR1\t", "\tR3\t") + "\n"
                report = audit(data)
                self.assertEqual(report["status"], "unknown")
                self.assertFalse(report["repairPlan"]["applicable"])

    def test_unmatched_connector_and_voltage_without_nominal(self):
        data = load(POWER / "healthy.json")
        self.assertTrue(findings(audit(data, "J42"), "R-USBC-CC", "unknown"))
        for net in ("UNNAMED_INPUT", "VBUS"):
            with self.subTest(net=net):
                renamed = copy.deepcopy(data)
                for part in components(renamed).values():
                    for pin in part["pinInfoMap"].values():
                        if pin["net"] == "5V":
                            pin["net"] = net
                rating, = findings(audit(renamed), "R-PWR-DECOUP", "unknown")
                self.assertEqual(rating["target"]["designator"], "C1")
                self.assertNotIn("voltageSource", rating["evidence"])

    def test_functional_passive_designators_still_require_two_pins(self):
        refs = ("R_CC1", "R_CC2", "R_LED1", "R_ESD1", "C_LIGHT", "C_LED1", "R1", "R2",
                "F_USB", "FB_3V3", "RT1", "RV1", "R_FUSE1", "R_PTC_A", "R_BEAD", "R_NTC",
                "R_THERM9", "R_VARISTOR_2", "R_TVS", "C_FUSE", "C_PTC1", "C_BEAD_A",
                "C_NTC", "C_VARISTOR2", "C_TVS_2", "R_MULTI")
        template = components(load(USB / "basis.json"))["R1"]
        parts = {ref: copy.deepcopy(template) for ref in refs}
        parts["R1"]["props"]["Manufacturer Part"] = "BLM18"
        parts["R2"]["props"]["Manufacturer Part"] = "PTC"
        parts["R_MULTI"]["pinInfoMap"]["3"] = {"name": "3", "number": "3", "net": "CC1"}
        nets = frozenset(("CC1", "GND"))
        self.assertEqual(between(parts, "R"), {nets: ["R_CC1", "R_CC2", "R_LED1", "R_ESD1", "R1", "R2"]})
        self.assertEqual(between(parts, "C"), {nets: ["C_LIGHT", "C_LED1"]})

    def test_vbus_inference_requires_isolated_fitted_rd_and_no_hv_parts(self):
        data = load(ROOT / "examples/demo-board/basis.json")
        for ref, part in components(data).items():
            for pin in part["pinInfoMap"].values():
                if pin["net"] == "VBUS_5V":
                    pin["net"] = "PORT-VBUS-IN"
                if ref == "J2" and pin["net"] in {"CC1", "CC2"}:
                    pin["net"] = ""
        for old, new in (("R1", "R_CC1"), ("R2", "R_CC2"), ("C1", "C_LIGHT")):
            components(data)[old]["props"]["Designator"] = new
        data["basisBom"] = data["basisBom"].replace("R1,R2", "R_CC1,R_CC2").replace("C1,C3", "C_LIGHT,C3")
        data["effectiveBom"] = data["basisBom"]

        def rating(snapshot):
            return next(check for check in audit(snapshot)["checks"] if check["id"].endswith("-VOLTAGE-C_LIGHT"))

        for voltage, status in (("7.5V", "pass"), ("7.49V", "fail")):
            components(data)["C_LIGHT"]["props"]["Voltage Rating"] = voltage
            check = rating(data)
            self.assertEqual((check["status"], check["evidence"]["voltageSource"],
                              check["evidence"]["minimumVoltage"]), (status, "usb-c-5v-only-topology", 7.5))
        self.assertTrue(all(c["status"] == "pass" for c in findings(audit(data), "R-USBC-CC")))
        for case in ("extra CC", "same CC", "ungrounded", "DNP Rd", "DNP connector", "bad Rd",
                     "PD part", "QC value", "non-U charger"):
            with self.subTest(case=case):
                bad = copy.deepcopy(data)
                parts = components(bad)
                if case == "extra CC":
                    parts["J2"]["pinInfoMap"]["3"]["net"] = "CC1"
                elif case == "same CC":
                    next(pin for pin in parts["J1"]["pinInfoMap"].values() if pin["name"] == "CC2")["net"] = "CC1"
                elif case == "ungrounded":
                    for pin in parts["J1"]["pinInfoMap"].values():
                        if pin["name"] == "GND":
                            pin["net"] = "OTHER_GND"
                elif case == "DNP Rd":
                    bad["effectiveBom"] = bad["effectiveBom"].replace("2\t5.1kΩ\tR_CC1,R_CC2", "1\t5.1kΩ\tR_CC1")
                    bad.update(omittedRefs=["R_CC2"], variant={"value": "dnp", "text": "DNP"})
                elif case == "DNP connector":
                    bad["effectiveBom"] = "\n".join(line for line in bad["effectiveBom"].splitlines()
                                                     if "\tJ1\t" not in line)
                    bad.update(omittedRefs=["J1"], variant={"value": "dnp", "text": "DNP"})
                elif case == "bad Rd":
                    bad["effectiveBom"] = bad["effectiveBom"].replace("5.1kΩ", "4.7kΩ")
                    parts["R_CC1"]["props"]["Value"] = "4.7kΩ"
                elif case == "PD part":
                    parts["U1"]["props"]["LCSC Part Name"] = "FUSB302BMPX"
                elif case == "QC value":
                    parts["U1"]["props"]["Value"] = "fast charge QC3.0"
                else:
                    parts["J2"]["props"]["DeviceName"] = "CH224K"
                check = rating(bad)
                self.assertEqual(check["status"], "unknown")
                self.assertNotIn("voltageSource", check["evidence"])

    def test_voltage_contract_conflict_blocks_dnp_capacitor_repair(self):
        data = load(POWER / "faulty.json")
        check, = [item for item in findings(audit(data, rail_voltages={"3V3_MCU": "5V"}), "R-PWR-DECOUP", "unknown")
                  if item["target"]["net"] == "3V3_MCU"]
        self.assertEqual(check["evidence"]["voltageSource"], "order-intent-conflict")
        self.assertEqual(check["message"], "声明轨压与网络名称标称电压冲突。")
        self.assertFalse(audit(data, rail_voltages={"3V3_MCU": "5V"})["repairPlan"]["applicable"])

    def test_vbus_hyphen_nominal_and_low_intent_conflict_and_multi_connector_guard(self):
        data = load(ROOT / "examples/demo-board/basis.json")
        # 1. VBUS-12V and VBUS-PORT1-12V parse as 12 V (not inferred as 5 V), failing a 10 V cap.
        for rail_name in ("VBUS-12V", "VBUS-PORT1-12V"):
            high = copy.deepcopy(data)
            for ref, part in components(high).items():
                for pin in part["pinInfoMap"].values():
                    if pin["net"] == "VBUS_5V":
                        pin["net"] = rail_name
                    if ref == "J2" and pin["net"] in {"CC1", "CC2"}:
                        pin["net"] = ""
            components(high)["C1"]["props"]["Voltage Rating"] = "10V"
            v12, = [c for c in audit(high)["checks"] if c["id"].endswith("-VOLTAGE-C1")]
            self.assertEqual((v12["status"], v12["evidence"]["nominalVoltage"]), ("fail", 12.0))

        # 2. Neither explicit 1V override nor VBUS-1V naming can lower verified passive-sink 5V USB-C VBUS.
        passive_5v = copy.deepcopy(data)
        for ref, part in components(passive_5v).items():
            for pin in part["pinInfoMap"].values():
                if pin["net"] == "VBUS_5V":
                    pin["net"] = "USB_VBUS"
                if ref == "J2" and pin["net"] in {"CC1", "CC2"}:
                    pin["net"] = ""
        components(passive_5v)["C1"]["props"]["Voltage Rating"] = "6.3V"
        conflict_rep = audit(passive_5v, rail_voltages={"USB_VBUS": "1V"})
        conflict, = [c for c in conflict_rep["checks"] if c["id"].endswith("-VOLTAGE-CONFLICT")]
        self.assertEqual((conflict["status"], conflict["evidence"]["voltageSource"]),
                         ("unknown", "order-intent-conflict"))
        vbus_1v = copy.deepcopy(passive_5v)
        for part in components(vbus_1v).values():
            for pin in part["pinInfoMap"].values():
                if pin["net"] == "USB_VBUS":
                    pin["net"] = "VBUS-1V"
        conflict_1v, = [c for c in audit(vbus_1v, rail_voltages={"VBUS-1V": "1V"})["checks"]
                        if c["id"].endswith("-VOLTAGE-CONFLICT")]
        self.assertEqual(conflict_1v["status"], "unknown")
        self.assertFalse(any(c["id"].endswith("-VOLTAGE-C1") and c["status"] == "pass"
                             for c in audit(vbus_1v)["checks"]))

        # 3. Passing --connector J1 cannot blind VBUS inference to another port (J2 or CON2) on the same net.
        for second_ref in ("J2", "CON2"):
            multi = copy.deepcopy(passive_5v)
            if second_ref != "J2":
                components(multi)["J2"]["props"]["Designator"] = second_ref
                multi["basisBom"] = multi["basisBom"].replace("\tJ2\t", f"\t{second_ref}\t")
                multi["effectiveBom"] = multi["effectiveBom"].replace("\tJ2\t", f"\t{second_ref}\t")
            components(multi)[second_ref]["props"]["DeviceName"] = "CH224K"
            next(p for p in components(multi)[second_ref]["pinInfoMap"].values())["net"] = "USB_VBUS"
            c1_chk = next(c for c in audit(multi, connector="J1")["checks"] if c["id"].endswith("-VOLTAGE-C1"))
            self.assertEqual(c1_chk["status"], "unknown")
            self.assertNotIn("voltageSource", c1_chk["evidence"])


class RepairTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.project = self.root / "source" / SOURCE.name
        shutil.copytree(SOURCE.parent, self.project.parent)
        self.output = self.root / "output"
        self.plan = audit(load(USB / "r2-dnp.json"))["repairPlan"]
        self.plan_path = self.root / "plan.json"
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")

    def test_preview_and_patch_preserve_the_source_and_other_records(self):
        evar = self.project.parent / EVAR
        unrelated = b'\n{"type":"OTHER","id":"keep"}||{"content":"preserve||exactly"}|'
        evar.write_bytes(evar.read_bytes() + unrelated)
        original = project_digest(self.project.parent)
        raw = evar.read_bytes()
        args = ("fix", self.project, "--plan", self.plan_path, "--out", self.output)
        self.assertEqual(run_cli(*args, "--dry-run")["status"], "dry-run")
        preview = run_cli(*args)
        action, = preview["actions"]
        self.assertTrue(action["valid"])
        self.assertEqual(len(action["records"]), 2)
        self.assertFalse(self.output.exists())
        self.output.mkdir()
        result = run_cli(*args, "--approve")
        self.assertTrue(result["sourceUnchanged"])
        self.assertEqual(project_digest(self.project.parent), original)
        self.assertEqual(result["sourceSha256Before"], result["sourceSha256After"])
        self.assertEqual(result["outputSha256"], project_digest(self.output)["sha256"])
        self.assertEqual((result["verification"], result["changedFiles"]), ("offline", [EVAR.as_posix()]))
        patched = (self.output / EVAR).read_bytes()
        drops = {record["line"] for record in action["records"]}
        self.assertEqual(patched, b"".join(line for number, line in enumerate(
            raw.splitlines(keepends=True), 1) if number not in drops))
        self.assertTrue(patched.endswith(unrelated))
        replay = fix(self.output / SOURCE.name, self.plan, self.root / "second", approve=True)
        self.assertEqual(replay["status"], "rejected")
        self.assertTrue(replay["actions"][0]["preconditions"]["uniqueDesignator"])
        self.assertFalse(replay["actions"][0]["preconditions"]["evarOverride"])

        # Simulate Windows os.rename FileExistsError when publishing into an empty existing dir.
        win_out = self.root / "win-empty-out"
        win_out.mkdir()
        real_rename = Path.rename
        calls = {"count": 0}

        def win_like_rename(src_path, target):
            calls["count"] += 1
            if calls["count"] == 1 and Path(target).exists():
                raise FileExistsError("WinError 183 simulated")
            return real_rename(src_path, target)

        with patch.object(Path, "rename", win_like_rename):
            win_result = fix(self.project, self.plan, win_out, approve=True)
        self.assertEqual(win_result["status"], "pass")
        self.assertTrue((win_out / SOURCE.name).is_file())
        self.assertGreaterEqual(calls["count"], 2)

    def test_reject_mismatched_preconditions_without_writing(self):
        for mismatch in ("designator", "schematic", "override", "basis evidence"):
            with self.subTest(mismatch=mismatch):
                plan = copy.deepcopy(self.plan)
                if mismatch == "designator":
                    plan["actions"][0]["designator"] = "R9"
                elif mismatch == "schematic":
                    plan["schematic"] = "Schematic1_1"
                elif mismatch == "override":
                    plan["actions"][0]["preconditions"]["evarOverride"] = {"Add into BOM": "yes"}
                else:
                    plan["actions"][0]["preconditions"]["inBasisBom"] = 1
                result = fix(self.project, plan, self.output, approve=True)
                self.assertEqual(result["status"], "rejected")
                self.assertFalse(self.output.exists())
        self.plan["actions"][0]["designator"] = "R9"
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")
        result = run_cli("fix", self.project, "--plan", self.plan_path, "--out", self.output, "--approve", code=2)
        self.assertFalse(result["preconditionsPassed"])

    def test_dry_run_exits_2_when_preconditions_fail_or_inputs_missing(self):
        self.plan["actions"][0]["designator"] = "R9"
        self.plan_path.write_text(json.dumps(self.plan), encoding="utf-8")
        dry = run_cli("fix", self.project, "--plan", self.plan_path, "--out", self.output, "--dry-run", code=2)
        self.assertEqual(dry["status"], "dry-run")
        self.assertFalse(dry["preconditionsPassed"])
        missing_dry = run_cli("fix", self.root / "missing.eprj3", "--plan", self.root / "missing.json",
                              "--out", self.output, "--dry-run", code=2)
        self.assertEqual(missing_dry["status"], "dry-run")

    def test_reject_ambiguous_ref_and_groups_shared_with_other_variants(self):
        page = self.project.parent / PAGE
        original = page.read_bytes()
        page.write_bytes(original.replace(b'"value":"R1","keyVisible"', b'"value":"R2","keyVisible"'))
        result = fix(self.project, self.plan, self.output, approve=True)
        self.assertFalse(result["actions"][0]["preconditions"]["uniqueDesignator"])
        self.assertFalse(self.output.exists())
        page.write_bytes(original)
        evar = self.project.parent / EVAR
        index = b'{"type":"GROUP_INDEX","ticket":393,"id":"d800fced380302d4"}||{"zIndex":1}|'
        evar.write_bytes(evar.read_bytes().replace(index, index +
                         b'\n{"type":"GROUP_INDEX","id":"shared-variant"}||{"zIndex":2}|'))
        result = fix(self.project, self.plan, self.output, approve=True)
        self.assertFalse(result["actions"][0]["preconditions"]["exclusiveToVariant"])
        self.assertEqual(result["status"], "rejected")
        self.assertFalse(self.output.exists())

    def test_verify_collects_before_and_after_and_rejects_out_of_scope_changes(self):
        captures = []

        def collect_evidence(path, schematic, variant, executable):
            capture = load(USB / "r2-dnp.json")
            page_id = "37b3d8ca8f4b0850"
            raw = {"schematic": schematic, "schematicId": "7b8a9999ffc2462b", "pageId": page_id,
                   "refs": {"64441e980b7b28fa": "R2"}}
            omissions = cli.variant_omissions(path, raw, variant)
            capture["omittedRefs"] = sorted(omissions.values())
            if not omissions:
                capture["effectiveBom"] = capture["basisBom"]
            captures.append(path)
            return capture

        result = fix(self.project, self.plan, self.output, approve=True, verify=True, collector=collect_evidence)
        self.assertEqual((result["status"], result["verification"]), ("pass", "eda"))
        self.assertEqual(result["report"]["healthScore"], 100)
        self.assertEqual(result["evidence"]["omittedRefs"], [])
        self.assertTrue(result["diff"]["verifiedClean"])
        self.assertEqual(captures[0], self.project.resolve())
        self.assertNotEqual(captures[1], captures[0])
        self.assertEqual(captures[1].name, self.project.name)

        def collect_changed_netlist(*args):
            data = collect_evidence(*args)
            if not data["omittedRefs"]:
                components(data)["R1"]["pinInfoMap"]["1"]["net"] = "UNRELATED_NET"
            return data

        other = self.root / "must-not-publish"
        rejected = fix(self.project, self.plan, other, approve=True, verify=True, collector=collect_changed_netlist)
        self.assertEqual(rejected["status"], "rejected")
        self.assertFalse(other.exists())


class DiffAndCliTests(unittest.TestCase):
    def test_clean_diff_and_detection_of_unrelated_changes(self):
        before, after = load(USB / "r2-dnp.json"), load(USB / "basis.json")
        result = compare(before, after, "J1")
        self.assertEqual(result["schema"], "pcb-doctor/diff/v1")
        self.assertTrue(result["verifiedClean"])
        self.assertTrue(result["netlistUnchanged"])
        self.assertEqual(result["bomDiff"], {"added": ["R2"], "removed": [], "changed": []})
        self.assertEqual(result["scoreDelta"], 25)
        transition, = result["checkTransitions"]
        self.assertEqual((transition["id"], transition["from"], transition["to"]), ("USBC-CC-B5", "fail", "pass"))
        after["effectiveBom"] = after["effectiveBom"].replace("C165948", "C1")
        drift = compare(before, after)
        self.assertIn("bom-changed:J1", drift["unrelatedChanges"])
        self.assertFalse(drift["verifiedClean"])
        components(after)["J1"]["pinInfoMap"]["A5"]["net"] = "CHANGED"
        self.assertFalse(compare(before, after)["netlistUnchanged"])

    def test_report_only_diff_cannot_prove_netlist_and_bom(self):
        before, after = [audit(load(USB / name)) for name in ("r2-dnp.json", "basis.json")]
        result = compare(before, after)
        self.assertEqual(result["before"]["omittedRefs"], ["R2"])
        self.assertEqual(result["scoreDelta"], 25)
        self.assertFalse(result["netlistUnchanged"])
        self.assertFalse(result["verifiedClean"])

    def test_cli_audit_plan_and_diff(self):
        bad_usb = run_cli("audit", USB / "r2-dnp.json", "--connector", "J1", code=1)
        self.assertEqual(bad_usb["healthScore"], 75)
        self.assertEqual(run_cli("audit", POWER / "faulty.json", code=1)["healthScore"], 55)
        self.assertEqual(run_cli("audit", POWER / "healthy.json")["healthScore"], 100)
        self.assertEqual(run_cli("audit", USB / "basis.json", "--connector", "J9", code=2)["status"], "unknown")
        self.assertEqual(run_cli("plan", USB / "r2-dnp.json", "--connector", "J1"), bad_usb["repairPlan"])
        diff = run_cli("diff", USB / "r2-dnp.json", USB / "basis.json", "--connector", "J1")
        self.assertTrue(diff["verifiedClean"])
        self.assertIn("R2", bom_items(load(USB / "basis.json")["effectiveBom"]))

    def test_report_soft_import_receives_audit_and_optional_diff(self):
        module = ModuleType("pcb_doctor.report_html")
        received = []

        def render(report, *, diff_data):
            received.append((report, diff_data))
            return "<html>PCB Doctor</html>"

        module.render_html_report = render
        with tempfile.TemporaryDirectory() as folder, patch.dict(sys.modules, {module.__name__: module}):
            out = Path(folder) / "report.html"
            diff_path = Path(folder) / "diff.json"
            diff = compare(load(USB / "r2-dnp.json"), load(USB / "basis.json"))
            diff_path.write_text(json.dumps(diff), encoding="utf-8")
            args = ["pcb_doctor", "report", str(USB / "basis.json"), "--out", str(out), "--diff", str(diff_path)]
            with patch.object(sys, "argv", args), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(), 0)
            self.assertEqual(out.read_text(), "<html>PCB Doctor</html>")
            self.assertEqual(received[0][0]["healthScore"], 100)
            self.assertEqual(received[0][1], diff)

    def test_cli_pcb_sync_pack_check_and_mcp(self):
        sync_proj = ROOT / "examples" / "pcb-sync" / "project" / "PCB Sync Fixture.eprj3"
        ok_sync = run_cli("pcb-sync", ROOT / "examples" / "pcb-sync" / "synced.json", sync_proj)
        self.assertEqual((ok_sync["status"], ok_sync["healthScore"]), ("pass", 100))
        bad_sync = run_cli("pcb-sync", ROOT / "examples" / "pcb-sync" / "drifted.json", sync_proj, code=1)
        self.assertEqual((bad_sync["status"], bad_sync["healthScore"]), ("fail", 75))
        empty_sync = run_cli("pcb-sync", USB / "basis.json", SOURCE, code=2)
        self.assertEqual(empty_sync["status"], "unknown")

        ok_pack = run_cli("pack-check", USB / "basis.json", ROOT / "examples" / "pack-cpl" / "usbc-basis-utf16.csv")
        self.assertEqual((ok_pack["status"], ok_pack["healthScore"]), ("pass", 100))
        bad_pack = run_cli("pack-check", USB / "r2-dnp.json", ROOT / "examples" / "pack-cpl" / "usbc-dnp-leaked.csv", code=1)
        self.assertEqual(bad_pack["status"], "fail")

        mcp_in = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n"
        mcp_run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "pcb_doctor.py"), "mcp"],
            input=mcp_in, capture_output=True, text=True, cwd=ROOT.parent,
        )
        self.assertEqual(mcp_run.returncode, 0, mcp_run.stderr)
        self.assertEqual(json.loads(mcp_run.stdout.strip()), {"jsonrpc": "2.0", "id": 1, "result": {}})

        # Simulate Windows legacy CP1252 stdout encoding -> CLI must still emit valid UTF-8 JSON without UnicodeEncodeError
        cp1252_env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
        cp1252_env["PYTHONIOENCODING"] = "cp1252"
        cp1252_run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "pcb_doctor.py"), "pack-check",
             str(USB / "r2-dnp.json"), str(ROOT / "examples" / "pack-cpl" / "usbc-dnp-leaked.csv")],
            capture_output=True, cwd=ROOT.parent, env=cp1252_env,
        )
        self.assertEqual(cp1252_run.returncode, 1, cp1252_run.stderr.decode("utf-8", "replace"))
        self.assertEqual(json.loads(cp1252_run.stdout.decode("utf-8"))["status"], "fail")

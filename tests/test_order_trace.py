import copy
import csv
from decimal import Decimal
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pcb_doctor import EvidenceError
from pcb_doctor.mcp_server import handle_message
from pcb_doctor.order_trace import parse_rail_voltage, validate_intent
from pcb_doctor.preorder import run_preorder
from pcb_doctor.report_html import render_html_report


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples/demo-board"
CPL = DEMO / "cpl-basis-utf16.csv"
INTENT = DEMO / "reversible-usbc.intent.json"


def snapshot(name):
    return json.loads((DEMO / (name + ".json")).read_text(encoding="utf-8"))


class OrderTraceTests(unittest.TestCase):
    def replay(self, bom="bom-basis.csv", candidate=None, **options):
        return run_preorder(snapshot("basis"), bom_path=DEMO / bom, cpl_path=CPL,
                            compare_variants=[snapshot("r2-dnp") if candidate is None else candidate],
                            intent=json.loads(INTENT.read_text(encoding="utf-8")), **options)

    def test_mixed_and_matching_orders(self):
        matched = self.replay()
        self.assertEqual((matched["status"], matched["orderTrace"]["classification"]), ("pass", "target"))
        mixed = self.replay("bom-r2-dnp.csv")
        self.assertEqual((mixed["status"], mixed["orderTrace"]["classification"]), ("fail", "mixed"))
        basis, dnp = mixed["orderTrace"]["candidates"]
        self.assertEqual((basis["filesToReview"], basis["intent"]["status"]), (["bom"], "pass"))
        self.assertEqual((dnp["filesToReview"], dnp["intent"]["status"]), (["cpl"], "fail"))
        self.assertIn("USBC-CC-B5", [c["id"] for c in dnp["designFindings"]])
        self.assertIn("R2", basis["bomFindings"][0]["message"])
        self.assertEqual(set(mixed["orderFiles"]), {"bom", "cpl"})
        self.assertEqual(mixed["intent"]["status"], "pass")
        self.assertEqual(mixed["orderIntent"]["status"], "fail")
        self.assertEqual(mixed["orderIntent"]["requirements"][1]["sources"]["bom"]["present"], False)
        self.assertIn("ORDER-TRACE", [c["id"] for c in mixed["checks"]])
        self.assertIn("holdReason", mixed["repairPlan"])
        self.assertEqual(matched["orderIntent"]["status"], "pass")
        self.assertEqual(matched["verificationScope"]["referencePlacement"], "not-requested")
        self.assertEqual(matched["verificationScope"]["pcbOrientation"], "not-requested")

    def test_ambiguity_unrelated_revision_and_unreadable_bom(self):
        alias = snapshot("basis")
        alias["variant"] = {"value": "same-population", "text": "Equivalent BOM"}
        rep = self.replay(candidate=alias)
        self.assertEqual((rep["status"], rep["orderTrace"]["classification"]), ("unknown", "ambiguous"))
        alias["netlist"]["version"] = "different"
        self.assertEqual(self.replay(candidate=alias)["orderTrace"]["classification"], "inconclusive")
        conflict = run_preorder(snapshot("basis"), compare_variants=[alias],
                                bom_path=DEMO / "bom-r2-dnp.csv", cpl_path=CPL)
        self.assertEqual((conflict["status"], conflict["orderTrace"]["status"]), ("fail", "unknown"))
        rep = self.replay("absent-file.csv")
        self.assertEqual(rep["status"], "unknown")
        self.assertIn("error", rep["orderFiles"]["bom"])
        self.assertEqual(rep["orderTrace"]["classification"], "inconclusive")

    def test_complete_other_variant_still_fails_required_function(self):
        with tempfile.TemporaryDirectory() as tmp:
            cpl = Path(tmp) / "dnp.csv"
            lines = CPL.read_bytes().decode("utf-16").splitlines(keepends=True)
            cpl.write_bytes("".join(l for l in lines if not l.startswith('"R2"')).encode("utf-16"))
            intent = json.loads(INTENT.read_text(encoding="utf-8"))
            for target, other, expected in [("basis", "r2-dnp", "other-variant"),
                                            ("r2-dnp", "basis", "target")]:
                rep = run_preorder(snapshot(target), compare_variants=[snapshot(other)], intent=intent,
                                   bom_path=DEMO / "bom-r2-dnp.csv", cpl_path=cpl)
                self.assertEqual(rep["orderTrace"]["classification"], expected)
                self.assertEqual(rep["status"], "fail")
                dnp = next(c for c in rep["orderTrace"]["candidates"] if c["name"] == "R2-DNP")
                self.assertEqual((dnp["bom"], dnp["cpl"], dnp["intent"]["status"]), ("pass", "pass", "fail"))
                self.assertEqual(rep["orderIntent"]["status"], "fail")
                functional = {r["key"]: r["status"] for r in rep["orderIntent"]["requirements"]}
                self.assertEqual(functional["USBC-CC-B5"], "fail")

    def test_coherent_other_order_holds_conflicting_repair_advice(self):
        report = run_preorder(snapshot("r2-dnp"), bom_path=DEMO / "bom-basis.csv", cpl_path=CPL,
                              compare_variants=[snapshot("basis")], intent=snapshot("reversible-usbc.intent"))
        self.assertEqual(report["orderTrace"]["classification"], "other-variant")
        self.assertEqual((report["intent"]["status"], report["orderIntent"]["status"]), ("fail", "pass"))
        self.assertFalse(report["repairPlan"]["applicable"])
        self.assertEqual(report["repairPlan"]["actions"], [])
        self.assertFalse(any(c["fixable"] for c in report["checks"]))
        leak = next(c for c in report["checks"] if c["id"] == "CPL-DNP-R2")
        self.assertEqual(leak["fixHint"], report["repairPlan"]["holdReason"])

    def test_removing_the_dnp_row_preserves_an_independent_u1_fault(self):
        with tempfile.TemporaryDirectory() as tmp:
            cpl = Path(tmp) / "dnp-with-placement-error.csv"
            lines = CPL.read_bytes().decode("utf-16").splitlines(keepends=True)
            adjusted = []
            for line in lines:
                if line.startswith('"R2"'):
                    continue
                if line.startswith('"U1"'):
                    line = line.replace('"T"\t"0"', '"T"\t"90"')
                adjusted.append(line)
            cpl.write_bytes("".join(adjusted).encode("utf-16"))
            rep = run_preorder(snapshot("r2-dnp"), compare_variants=[snapshot("basis")],
                               project_path=next((DEMO / "project").glob("*.eprj3")),
                               bom_path=DEMO / "bom-r2-dnp.csv", cpl_path=cpl)
            self.assertEqual(rep["orderTrace"]["classification"], "target")
            self.assertEqual({c["id"] for c in rep["checks"] if c["status"] == "fail"},
                             {"USBC-CC-B5", "CPL-PLACE-U1"})

    def test_locked_omission_and_missing_check(self):
        intent = {"schema": "pcb-doctor/order-intent/v1", "name": "调试装配", "mustOmit": ["R2"]}
        report = run_preorder(snapshot("r2-dnp"), intent=intent)
        self.assertEqual(report["intent"]["status"], "pass")
        self.assertEqual(report["intent"]["blockedRepairs"][0]["designator"], "R2")
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["repairPlan"]["actions"], [])
        self.assertFalse(report["repairPlan"]["applicable"])
        intent["requiredChecks"] = ["unknown-check"]
        self.assertEqual(run_preorder(snapshot("basis"), intent=intent)["status"], "unknown")

    def test_intent_voltage_formats_and_invalid_contracts(self):
        for value, expected in (("5V", "5"), ("3.3V", "3.3"), ("3V3", "3.3"), ("5 V", "5"),
                                ("12V", "12"), ("24V", "24"), (1000, "1000"), (2.5, "2.5")):
            with self.subTest(value=value):
                self.assertEqual(parse_rail_voltage(value), Decimal(expected))
        for value in (0, -1, 1001, True, None, float("nan"), float("inf"), "NaN", "Inf", "over 5 V",
                      "5 VDC", "5 V / 12 V", "1000V1", "-12V"):
            with self.subTest(value=value), self.assertRaises(EvidenceError):
                parse_rail_voltage(value)
        base = {"schema": "pcb-doctor/order-intent/v1", "name": "场景"}
        for fields in (
            {}, {"railVoltages": {}, "externalPullups": {}}, {"railVoltages": []},
            {"railVoltages": {" VBUS": 5}}, {"railVoltages": {None: 5}}, {"railVoltages": {"VBUS": True}},
            {"externalPullups": None}, {"externalPullups": {"": {"connector": "J1", "rail": "5V"}}},
            {"externalPullups": {"SDA": {"connector": " J1", "rail": "5V"}}},
            {"externalPullups": {"SDA": {"connector": "J1", "rail": " "}}},
            {"externalPullups": {"SDA": {"connector": "J1"}}},
            {"externalPullups": {"SDA": {"connector": "J1", "rail": "5V", "ohms": 4700}}},
        ):
            with self.subTest(fields=fields), self.assertRaises(EvidenceError):
                validate_intent(dict(base, **fields))
        validate_intent(dict(base, railVoltages={"VBUS": "5 V"}))
        validate_intent(dict(base, externalPullups={"SDA": {"connector": "J1", "rail": "5V"}}))

    def test_voltage_intent_applies_to_audit_and_requires_matching_shipment(self):
        target = snapshot("basis")
        for part in target["netlist"]["components"].values():
            for pin in part["pinInfoMap"].values():
                if pin["net"] == "VBUS_5V":
                    pin["net"] = "BOARD_INPUT"
        base = {"schema": "pcb-doctor/order-intent/v1", "name": "外部电源", "mustFit": ["J1"]}
        for value, status in (("12V", "pass"), ("24V", "fail"), ("16.6666666666666666666666666667V", "fail")):
            with self.subTest(value=value):
                intent = dict(base, railVoltages={"BOARD_INPUT": value})
                report = run_preorder(target, intent=intent, bom_path=DEMO / "bom-basis.csv", cpl_path=CPL)
                for scope in ("intent", "orderIntent"):
                    population, voltage = report[scope]["requirements"]
                    self.assertEqual((population["requirement"], population["key"]), ("mustFit", "J1"))
                    self.assertEqual((voltage["requirement"], voltage["key"], voltage["status"]),
                                     ("railVoltages", "BOARD_INPUT", status))
                mismatch = run_preorder(target, intent=intent, bom_path=DEMO / "bom-r2-dnp.csv", cpl_path=CPL)
                self.assertEqual(mismatch["orderIntent"]["requirements"][1]["status"], "unknown")

        report = run_preorder(target, intent=dict(base, railVoltages={"3V3": "5V", "ABSENT": "5V"}))
        conflict, missing = report["intent"]["requirements"][1:]
        self.assertEqual((conflict["status"], missing["status"]), ("unknown", "unknown"))
        self.assertIn("冲突", conflict["reason"])

        # Removing rated voltage from capacitors on BOARD_INPUT prevents railVoltages from returning pass.
        unrated = copy.deepcopy(target)
        for part in unrated["netlist"]["components"].values():
            for field in ("Voltage-Supply(Max)", "Rated Voltage", "Voltage Rated", "Voltage Rating"):
                part["props"].pop(field, None)
        no_rating_rep = run_preorder(unrated, intent={"schema": "pcb-doctor/order-intent/v1", "name": "缺耐压",
                                                      "railVoltages": {"BOARD_INPUT": "1000V"}})
        self.assertEqual(no_rating_rep["intent"]["requirements"][0]["status"], "unknown")

    def test_external_pullup_intent_uses_matched_variant_and_both_shipment_files(self):
        target = snapshot("basis")
        parts = {part["props"]["Designator"]: part for part in target["netlist"]["components"].values()}
        next(pin for pin in parts["U1"]["pinInfoMap"].values() if pin["name"] == "NC").update(
            name="SDA", net="BOARD_SDA")
        next(pin for pin in parts["J2"]["pinInfoMap"].values() if pin["net"] == "CC1")["net"] = "BOARD_SDA"
        alternative = copy.deepcopy(target)
        alternative.update(variant={"value": "j2-dnp", "text": "J2 DNP"}, omittedRefs=["J2"],
                           bomSource="easyeda-scratch-project",
                           effectiveBom="\n".join(line for line in target["basisBom"].splitlines() if "\tJ2\t" not in line))
        intent = {"schema": "pcb-doctor/order-intent/v1", "name": "底板上拉", "railVoltages": {"3V3": "3V3"},
                  "externalPullups": {"BOARD_SDA": {"connector": "J2", "rail": "3V3"}}}
        basis_bom = DEMO / "bom-basis.csv"
        rep = run_preorder(target, intent=intent, bom_path=basis_bom, cpl_path=CPL, compare_variants=[alternative])
        good, omitted = rep["orderTrace"]["candidates"]
        self.assertEqual([row["status"] for row in good["intent"]["requirements"]], ["pass", "pass"])
        self.assertEqual([row["status"] for row in omitted["intent"]["requirements"]], ["pass", "fail"])
        self.assertEqual([row["status"] for row in rep["orderIntent"]["requirements"]], ["pass", "pass"])
        with tempfile.TemporaryDirectory() as tmp:
            cpl = Path(tmp) / "dnp.csv"
            lines = CPL.read_bytes().decode("utf-16").splitlines(keepends=True)
            cpl.write_bytes("".join(line for line in lines if not line.startswith('"J2"')).encode("utf-16"))
            bom = Path(tmp) / "dnp-bom.csv"
            bom.write_text(alternative["effectiveBom"], encoding="utf-8")
            for sent_bom, sent_cpl, presence, classification in (
                (bom, CPL, (False, True), "mixed"),
                (basis_bom, cpl, (True, False), "mixed"),
                (bom, cpl, (False, False), "other-variant"),
            ):
                with self.subTest(presence=presence):
                    rep = run_preorder(target, intent=intent, bom_path=sent_bom, cpl_path=sent_cpl,
                                       compare_variants=[alternative])
                    self.assertEqual(rep["orderTrace"]["classification"], classification)
                    voltage, pullup = rep["orderIntent"]["requirements"]
                    self.assertEqual(voltage["status"], "pass" if classification == "other-variant" else "unknown")
                    self.assertEqual(pullup["status"], "fail")
                    self.assertEqual(tuple(pullup["sources"][key]["present"] for key in ("bom", "cpl")), presence)

    def test_cli_and_mcp_replay_the_same_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "report.html"
            bom = DEMO / "bom-r2-dnp.csv"
            target = DEMO / "basis.json"
            candidate = DEMO / "r2-dnp.json"
            cli = subprocess.run([sys.executable, "-B", "-m", "pcb_doctor", "pre-order", str(target),
                                  "--bom", str(bom), "--cpl", str(CPL), "--compare-variant", str(candidate),
                                  "--intent", str(INTENT), "--html-out", str(out)],
                                 cwd=ROOT, text=True, capture_output=True)
            self.assertEqual(cli.returncode, 1, cli.stderr)
            report = json.loads(cli.stdout)
            self.assertIn("ORDER-BOM-MISSING-R2", out.read_text(encoding="utf-8"))
            mcp = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                "name": "pcb_doctor_pre_order", "arguments": {"evidence_path": str(target), "bom_path": str(bom),
                "cpl_path": str(CPL), "compare_variants": [str(candidate)], "intent_path": str(INTENT)}}})
            self.assertEqual(mcp["result"]["structuredContent"]["orderTrace"], report["orderTrace"])
            untrusted = copy.deepcopy(report)
            untrusted["orderTrace"]["candidates"][0]["name"] = "<b>sample</b>"
            self.assertIn("&lt;b&gt;sample&lt;/b&gt;", render_html_report(untrusted))

    def test_coordinate_damage_survives_assembly_match(self):
        with tempfile.TemporaryDirectory() as tmp:
            shipped = Path(tmp) / "shipped.csv"
            raw = CPL.read_bytes().decode("utf-16")
            rows = [line.replace("13.716mm", "33.716mm") if line.startswith('"R2"') else line
                    for line in raw.splitlines(keepends=True)]
            shipped.write_bytes("".join(rows).encode("utf-16"))
            rep = run_preorder(snapshot("basis"), bom_path=DEMO / "bom-basis.csv", cpl_path=shipped,
                               reference_cpl=CPL, compare_variants=[snapshot("r2-dnp")])
            self.assertEqual((rep["orderTrace"]["classification"], rep["status"]), ("target", "fail"))
            fail = [c for c in rep["checks"] if c["status"] != "pass"]
            self.assertEqual([c["target"].get("designator") for c in fail], ["R2"])
            self.assertEqual(fail[0]["evidence"]["deltaMm"], [20.0, 0])

    def test_incomplete_reference_does_not_verify_whole_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            ref = Path(tmp) / "partial.csv"
            ref.write_bytes("".join(CPL.read_bytes().decode("utf-16").splitlines(keepends=True)[:2]).encode("utf-16"))
            report = self.replay(reference_cpl=ref)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(report["orderTrace"]["classification"], "target")
            self.assertEqual(len(report["stages"]["placement-centers"]["coverage"]["extraInActual"]), 12)

    def test_rotation_layer_and_reference_omission_without_pcb(self):
        with tempfile.TemporaryDirectory() as tmp:
            shipped = Path(tmp) / "shipped.csv"
            rows = list(csv.DictReader(io.StringIO(CPL.read_bytes().decode("utf-16")), delimiter="\t"))
            for fault in ("rotation", "side", "omit"):
                with self.subTest(fault=fault):
                    target = snapshot("basis")
                    altered = copy.deepcopy(rows)
                    if fault == "omit":
                        target.update(variant={"value": "without-c2", "text": "C2-DNP"}, omittedRefs=["C2"],
                                      bomSource="easyeda-scratch-project")
                        target["effectiveBom"] = target["effectiveBom"].replace("2\t2\t100nF\tC2,C4\t",
                                                                                "2\t1\t100nF\tC4\t")
                        altered = [r for r in altered if r["Designator"] != "C2"]
                    else:
                        for row in altered:
                            if fault == "rotation":
                                row["Rotation"] = str(float(row["Rotation"]) + 90)
                            else:
                                row["Layer"] = "Bottom"
                    out = io.StringIO()
                    writer = csv.DictWriter(out, fieldnames=rows[0].keys(), delimiter="\t")
                    writer.writeheader()
                    writer.writerows(altered)
                    shipped.write_bytes(out.getvalue().encode("utf-16"))
                    bom = Path(tmp) / "shipment-bom.csv"
                    bom.write_bytes(target["effectiveBom"].encode())
                    rep = run_preorder(target, bom_path=bom, cpl_path=shipped, reference_cpl=CPL)
                    self.assertEqual(rep["stages"]["audit"]["status"], "pass")
                    self.assertEqual(rep["stages"]["pack-check"]["status"], "pass")
                    self.assertEqual(rep["status"], "fail")
                    stage = rep["stages"]["placement-centers"]
                    self.assertEqual(stage["status"], "fail")
                    if fault == "omit":
                        self.assertEqual(stage["coverage"]["missingFromActual"], ["C2"])
                    else:
                        self.assertEqual(stage["summary"]["failed"], len(rows))

    def test_intent_distinguishes_electrically_clean_but_wrong_population(self):
        intent = {"schema": "pcb-doctor/order-intent/v1", "name": "暗室指示灯留空", "mustOmit": ["LED1"]}
        report = run_preorder(snapshot("basis"), intent=intent)
        self.assertEqual(report["stages"]["audit"]["status"], "pass")
        self.assertEqual(report["status"], "fail")
        self.assertLess(report["healthScore"], 100)
        for source in ("fixture-modeled", "expected", "", None):
            ev = dict(snapshot("basis"), bomSource=source)
            self.assertEqual(run_preorder(ev, intent=intent)["intent"]["status"], "unknown")

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from pcb_doctor.mcp_server import handle_message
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

    def test_ambiguity_unrelated_revision_and_unreadable_bom(self):
        alias = snapshot("basis")
        alias["variant"] = {"value": "same-population", "text": "Equivalent BOM"}
        rep = self.replay(candidate=alias)
        self.assertEqual((rep["status"], rep["orderTrace"]["classification"]), ("unknown", "ambiguous"))
        alias["netlist"]["version"] = "different"
        self.assertEqual(self.replay(candidate=alias)["orderTrace"]["classification"], "inconclusive")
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

    def test_intent_distinguishes_electrically_clean_but_wrong_population(self):
        intent = {"schema": "pcb-doctor/order-intent/v1", "name": "暗室指示灯留空", "mustOmit": ["LED1"]}
        report = run_preorder(snapshot("basis"), intent=intent)
        self.assertEqual(report["stages"]["audit"]["status"], "pass")
        self.assertEqual(report["status"], "fail")
        self.assertLess(report["healthScore"], 100)
        for source in ("fixture-modeled", "expected", "", None):
            ev = dict(snapshot("basis"), bomSource=source)
            self.assertEqual(run_preorder(ev, intent=intent)["intent"]["status"], "unknown")

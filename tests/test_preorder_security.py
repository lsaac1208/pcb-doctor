"""Preorder source binding, report grouping and strict input boundaries."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from pcb_doctor import EvidenceError
from pcb_doctor.preorder import _content_ok, run_preorder
from pcb_doctor.repair import fix, schematic_digest
from pcb_doctor.rules import audit


DEMO = Path(__file__).resolve().parents[1] / "examples/demo-board"
PROJECT = next((DEMO / "project").glob("*.eprj3"))
GERBER = b"G04 demo*%FSLAX46Y46*%%MOMM*%%ADD10C,0.25*%D10*X0Y0D02*X1000Y0D01*M02*"


def load(name):
    return json.loads((DEMO / name).read_text(encoding="utf-8"))


class PreorderSecurityTests(unittest.TestCase):
    def test_commands_are_sequential_and_comments_are_inert(self):
        for data in (GERBER, GERBER.replace(b"M02*", b"M00*"),
                     GERBER.replace(b"D10*", b"%LPD*%G90*G54D10*"),
                     b"G04 G91 M02 example*%TF.FileFunction,Copper,L1,Top*%" + GERBER):
            self.assertTrue(_content_ok(data, "gerber"))
        for command in (b"G91*", b"%LPC*%", b"M02*", b"M00*", b"%SR*%", b"D11*"):
            self.assertFalse(_content_ok(GERBER.replace(b"D10*", b"D10*" + command), "gerber"))
        for bad in (GERBER + b"X0Y0D03*", GERBER + b"D10*", GERBER + b"%ADD11C,1*%",
                    GERBER.replace(b"D10*", b""), GERBER.replace(b"D10*", b"D09*"),
                    GERBER.replace(b"M02*", b"G04 M02*"), GERBER.replace(b"X1000", b"G04 X1000"),
                    GERBER.replace(b"ADD10", b"ADD12"), GERBER.replace(b"FSLAX", b"FSLIX")):
            with self.subTest(data=bad):
                self.assertFalse(_content_ok(bad, "gerber"))

    def test_source_digest_controls_release_and_stage_status(self):
        evidence = load("basis.json")
        digest = schematic_digest(PROJECT.parent)
        self.assertIsNotNone(digest)
        for value, state in ((None, "unprovided"), (digest, "matched"), ("0" * 64, "mismatch")):
            if value:
                evidence["schematicSha256"] = value
            report = run_preorder(evidence, project_path=PROJECT, bom_path=DEMO / "bom-basis.csv",
                                  cpl_path=DEMO / "cpl-basis-utf16.csv", gerber_path=DEMO / "gerber.zip",
                                  require_full=True)
            self.assertEqual(report["verificationScope"]["schematicDigest"], state)
            self.assertEqual(report["orderVerified"], state != "mismatch")
            if state == "mismatch":
                self.assertEqual(report["stages"]["pcb-sync"]["status"], "fail")
                issue, = [c for c in report["checks"] if c["status"] != "pass"]
                self.assertEqual((issue["id"], issue["severity"]), ("SCH-SOURCE-DIGEST", "critical"))
                self.assertEqual(report["rootCauses"][0]["category"], "pcb-sync")
            else:
                self.assertEqual(report["rootCauses"], [])

    def test_easyeda_marker_beyond_2kb_still_enforces_copper_flashes(self):
        from pcb_doctor.preorder import _ROLE_ORDER, _role_check

        spec = next(s for s in _ROLE_ORDER if s[0] == "top-cu")
        padded = (b"G04 " + b"x" * 2500 + b"*\n"
                  + b"G04 Layer: TopLayer*\nG04 EasyEDA Pro v4.1.105*\n"
                  + b"%FSLAX45Y45*%\n%MOMM*%\n%ADD10C,0.25*%\nD10*\nX0Y0D02*\nX1000Y0D01*\nM02*\n")
        report = _role_check(spec, [{"name": "Gerber_TopLayer.GTL", "roles": {"top-cu"}, "data": padded}])
        self.assertEqual(report["status"], "fail")

    def test_root_causes_group_dnp_evidence_without_rescoring(self):
        report = run_preorder(load("r2-dnp.json"), project_path=PROJECT,
                              cpl_path=DEMO / "cpl-basis-utf16.csv", gerber_path=DEMO / "gerber.zip")
        self.assertEqual(report["healthScore"], 25)
        cause, = report["rootCauses"]
        self.assertEqual(cause["designator"], "R2")
        self.assertEqual(cause["stages"], ["audit", "pack-check"])
        self.assertTrue(cause["fixable"])
        self.assertEqual(cause["triggeredCheckIds"], ["USBC-CC-B5", "CPL-DNP-R2", "CPL-SYNC-GHOST-R2"])

    def test_duplicate_input_fields_and_bom_columns_are_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "input.json"
            path.write_text('{"nested":{"key":1,"key":2}}', encoding="utf-8")
            with self.assertRaisesRegex(EvidenceError, "重复 JSON"):
                run_preorder(load("basis.json"), intent=path)
            result = fix(PROJECT, path, path.parent / "out", approve=True)
            self.assertIn("重复 JSON", result["message"])
            path.write_bytes((DEMO / "bom-basis.csv").read_bytes().replace(b"Quantity", b"Quantity,Quantity", 1))
            report = run_preorder(load("basis.json"), bom_path=path)
            self.assertNotEqual(report["stages"]["order-bom"]["status"], "pass")

    def test_invalid_plan_bindings_cannot_start_eda_or_publish(self):
        evidence = load("r2-dnp.json")
        evidence["schematicSha256"] = schematic_digest(PROJECT.parent)
        plan = audit(evidence)["repairPlan"]
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "out"
            self.assertTrue(fix(PROJECT, plan, out)["preconditionsPassed"])
            for field, bad in (("variantId", []), ("variantId", " "), ("variantId", "other"),
                               ("schematicSha256", False), ("schematicSha256", "x" * 64),
                               ("schematicSha256", "0" * 64)):
                collector = Mock()
                result = fix(PROJECT, dict(plan, **{field: bad}), out, approve=True, verify=True, collector=collector)
                self.assertFalse(result["preconditionsPassed"])
                collector.assert_not_called()
                self.assertFalse(out.exists())

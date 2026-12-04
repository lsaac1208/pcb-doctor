import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from pcb_doctor.diff import compare
from pcb_doctor.pack_check import check_production_pack
from pcb_doctor.pcb_sync import check_pcb_sync, inspect_project_pcb
from pcb_doctor.repair import fix, project_digest
from pcb_doctor.rules import audit


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo-board"
PROJ = DEMO / "project" / "PCB Doctor USB-C Power Demo.eprj3"
BASIS = DEMO / "basis.json"
DNP = DEMO / "r2-dnp.json"
CPL = DEMO / "cpl-basis-utf16.csv"
GERBER = DEMO / "gerber.zip"


class DemoBoardFixtureTests(unittest.TestCase):
    def test_audit_passes_basis_and_flags_r2_dnp(self):
        basis_ev = json.loads(BASIS.read_text(encoding="utf-8"))
        dnp_ev = json.loads(DNP.read_text(encoding="utf-8"))

        basis_rep = audit(basis_ev)
        self.assertEqual((basis_rep["status"], basis_rep["healthScore"]), ("pass", 100))
        self.assertEqual(basis_rep["summary"]["failed"], 0)
        self.assertGreaterEqual(basis_rep["summary"]["totalChecks"], 30)

        dnp_rep = audit(dnp_ev)
        self.assertEqual((dnp_rep["status"], dnp_rep["healthScore"]), ("fail", 75))
        self.assertEqual(dnp_rep["summary"]["criticalFailures"], 1)
        self.assertEqual(dnp_rep["summary"]["fixableCount"], 1)
        failed = [c for c in dnp_rep["checks"] if c["status"] == "fail"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["target"].get("designator"), "R2")
        self.assertEqual(failed[0]["target"].get("pin"), "J1.B5")

    def test_pcb_sync_and_pack_check_match_real_exports(self):
        basis_ev = json.loads(BASIS.read_text(encoding="utf-8"))
        dnp_ev = json.loads(DNP.read_text(encoding="utf-8"))

        sync_rep = check_pcb_sync(basis_ev, PROJ)
        self.assertEqual((sync_rep["status"], sync_rep["healthScore"]), ("pass", 100))

        # CPL must preserve EasyEDA Pro UTF-16LE BOM + TAB format.
        raw_cpl = CPL.read_bytes()
        self.assertTrue(raw_cpl.startswith(b"\xff\xfe"))
        self.assertIn("\t", raw_cpl.decode("utf-16"))

        pcb_data = inspect_project_pcb(PROJ)
        pack_ok = check_production_pack(basis_ev, CPL, pcb_data=pcb_data)
        self.assertEqual((pack_ok["status"], pack_ok["healthScore"]), ("pass", 100))

        pack_leak = check_production_pack(dnp_ev, CPL, pcb_data=pcb_data)
        self.assertEqual((pack_leak["status"], pack_leak["healthScore"]), ("fail", 50))
        failed_rules = {c["ruleId"] for c in pack_leak["checks"] if c["status"] == "fail"}
        self.assertEqual(failed_rules, {"R-CPL-DNP", "R-CPL-SYNC"})

    def test_isolated_repair_diff_and_gerber_archive(self):
        basis_ev = json.loads(BASIS.read_text(encoding="utf-8"))
        dnp_ev = json.loads(DNP.read_text(encoding="utf-8"))
        plan = audit(dnp_ev)["repairPlan"]
        self.assertTrue(plan["applicable"])

        with tempfile.TemporaryDirectory() as td:
            src_copy = Path(td) / "src"
            shutil.copytree(PROJ.parent, src_copy)
            src_proj = src_copy / PROJ.name
            before_digest = project_digest(src_copy)
            out_dir = Path(td) / "repaired"

            res = fix(src_proj, plan, out_dir, schematic="Schematic1", approve=True)
            self.assertEqual(res["status"], "pass")
            self.assertTrue(res["sourceUnchanged"])
            self.assertEqual(project_digest(src_copy), before_digest)
            self.assertEqual(res["changedFiles"], ["sch/Schematic1/Schematic1.evar"])

        diff = compare(dnp_ev, basis_ev)
        self.assertTrue(diff["netlistUnchanged"])
        self.assertTrue(diff["verifiedClean"])
        self.assertEqual(diff["scoreDelta"], 25)
        self.assertEqual(diff["bomDiff"]["added"], ["R2"])

        with zipfile.ZipFile(GERBER) as zf:
            names = set(zf.namelist())
        for required in (
            "Gerber_TopLayer.GTL",
            "Gerber_BottomLayer.GBL",
            "Gerber_BoardOutlineLayer.GKO",
            "Drill_PTH_Through.DRL",
        ):
            self.assertIn(required, names)


if __name__ == "__main__":
    unittest.main()

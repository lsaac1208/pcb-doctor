import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "usb-c-cc"
CLI = ROOT / "scripts" / "pcb_doctor.py"


class AssemblyAcceptance(unittest.TestCase):
    def check_file(self, path):
        run = subprocess.run(
            [sys.executable, str(CLI), "check", str(path), "--connector", "J1"],
            capture_output=True, encoding="utf-8", check=False,
        )
        return run.returncode, json.loads(run.stdout)

    def check_modified(self, capture):
        with tempfile.TemporaryDirectory() as folder:
            evidence = Path(folder) / "check.json"
            evidence.write_text(json.dumps(capture), encoding="utf-8")
            return self.check_file(evidence)

    def test_basis_has_both_pulldowns(self):
        code, result = self.check_file(EXAMPLE / "basis.json")
        self.assertEqual((code, result["status"]), (0, "pass"))
        self.assertEqual([(item["pin"], item["resistor"]) for item in result["checks"]],
                         [("J1.A5", "R1"), ("J1.B5", "R2")])

    def test_dnp_identifies_cc2_pulldown(self):
        code, result = self.check_file(EXAMPLE / "r2-dnp.json")
        self.assertEqual((code, result["status"]), (1, "fail"))
        self.assertEqual([item["status"] for item in result["checks"]], ["pass", "fail"])
        self.assertEqual((result["checks"][1]["pin"], result["checks"][1]["resistor"]),
                         ("J1.B5", "R2"))

    def test_missing_target_bom_is_unknown(self):
        evidence = json.loads((EXAMPLE / "r2-dnp.json").read_text(encoding="utf-8"))
        evidence["effectiveBom"] = None
        code, result = self.check_modified(evidence)
        self.assertEqual((code, result["status"]), (2, "unknown"))
        self.assertEqual(result["message"], "缺少 BOM 导出证据")

    def test_basis_bom_cannot_stand_in_for_target_bom(self):
        evidence = json.loads((EXAMPLE / "r2-dnp.json").read_text(encoding="utf-8"))
        evidence["effectiveBom"] = evidence["basisBom"]
        code, result = self.check_modified(evidence)
        self.assertEqual((code, result["status"]), (2, "unknown"))
        self.assertEqual(result["message"], "重新导出的 BOM 与变体声明的装配差异不符")


if __name__ == "__main__":
    unittest.main()

"""Live-pipe coverage for scripts/demo_mcp_client.py.

The assertions below lock the three fixture walks this client always runs:
USB-C ``r2-dnp.json`` blocks on R2, ``drifted.json`` reports a PCB net drift,
and ``usbc-dnp-leaked.csv`` reports a DNP leak. They are not canned strings.
"""

import json
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "demo_mcp_client.py"
TOOLS = (
    "pcb_doctor_audit",
    "pcb_doctor_plan",
    "pcb_doctor_diff",
    "pcb_doctor_fix_preview",
    "pcb_doctor_report",
    "pcb_doctor_pcb_sync",
    "pcb_doctor_pack_check",
    "pcb_doctor_pre_order",
    "pcb_doctor_pack_fix_preview",
    "pcb_doctor_firmware_check",
    "pcb_doctor_firmware_easyeda",
)


def run_client(*args):
    return subprocess.run(
        [sys.executable, "-B", "-W", "always", str(SCRIPT), *args],
        cwd=str(ROOT),
        capture_output=True,
        timeout=60,
        check=False,
    )


class DemoMcpClientTests(unittest.TestCase):
    def assert_clean_success(self, completed):
        stderr = completed.stderr.decode("utf-8", "replace")
        stdout = completed.stdout.decode("utf-8")
        self.assertEqual(completed.returncode, 0, stderr or stdout)
        self.assertNotIn("ResourceWarning", stderr)
        self.assertNotIn("Traceback", stderr)
        self.assertNotIn("ResourceWarning", stdout)
        return stdout

    def assert_story(self, text):
        for name in TOOLS:
            self.assertIn(name, text)
        self.assertIn("共 11 个工具", text)
        self.assertIn("阻断 J1.B5 → R2", text)
        self.assertIn("漂移 J1.B5：原理图 GND，PCB CC2", text)
        self.assertIn("DNP 泄漏 R2", text)
        self.assertIn("健康度 75", text)
        self.assertIn("健康度 50", text)

    def test_ndjson_text_exits_zero(self):
        stdout = self.assert_clean_success(run_client())
        self.assertIn("帧协议 ndjson", stdout)
        self.assert_story(stdout)
        self.assertIn("演示完成", stdout)

    def test_content_length_text_exits_zero(self):
        stdout = self.assert_clean_success(run_client("--framing", "content-length"))
        self.assertIn("帧协议 content-length", stdout)
        self.assert_story(stdout)

    def test_json_ndjson_and_content_length_exit_zero(self):
        cases = (
            ("ndjson", ["--json"]),
            ("content-length", ["--framing", "content-length", "--json"]),
        )
        for framing, args in cases:
            with self.subTest(framing=framing):
                stdout = self.assert_clean_success(run_client(*args))
                payload = json.loads(stdout)
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["framing"], framing)
                self.assertEqual(payload["toolCount"], 11)
                self.assertEqual(payload["tools"], list(TOOLS))
                self.assertEqual(payload["server"]["name"], "pcb-doctor")
                steps = {step["name"]: step for step in payload["steps"]}
                self.assertEqual(set(steps), {
                    "initialize",
                    "notifications/initialized",
                    "tools/list",
                    "pcb_doctor_audit",
                    "pcb_doctor_pcb_sync",
                    "pcb_doctor_pack_check",
                })
                self.assertIsNone(steps["notifications/initialized"]["response"])

                audit = steps["pcb_doctor_audit"]
                self.assertEqual((audit["status"], audit["healthScore"], audit["isError"]), ("fail", 75, False))
                self.assertIn("阻断 J1.B5 → R2", "\n".join(audit["headlines"]))
                self.assertTrue(any(
                    item["designator"] == "R2" and item["pin"] == "J1.B5" and item["ruleId"] == "R-USBC-CC"
                    for item in audit["blockers"]
                ))

                sync = steps["pcb_doctor_pcb_sync"]
                self.assertEqual((sync["status"], sync["healthScore"]), ("fail", 75))
                self.assertIn("漂移 J1.B5：原理图 GND，PCB CC2", "\n".join(sync["headlines"]))
                self.assertTrue(any(
                    item["ruleId"] == "R-PCB-SYNC" and item["schematicNet"] == "GND" and item["pcbNets"] == ["CC2"]
                    for item in sync["blockers"]
                ))

                pack = steps["pcb_doctor_pack_check"]
                self.assertEqual((pack["status"], pack["healthScore"]), ("fail", 50))
                self.assertTrue(any("DNP 泄漏 R2" in line for line in pack["headlines"]))
                self.assertTrue(any(
                    item["ruleId"] == "R-CPL-DNP" and item["designator"] == "R2"
                    for item in pack["blockers"]
                ))


if __name__ == "__main__":
    unittest.main()

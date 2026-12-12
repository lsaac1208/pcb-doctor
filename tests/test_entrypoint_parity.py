"""Feed identical exported data to the editor extension, CLI, and MCP."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from pcb_doctor.mcp_server import handle_message
from pcb_doctor.rules import audit
from scripts.pcb_doctor import check

ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo-board"
JS = ROOT / "easyeda-extension" / "dist" / "index.js"


def basis():
    return json.loads((DEMO / "basis.json").read_text(encoding="utf-8"))


def parts(evidence):
    return {c["props"]["Designator"]: c for c in evidence["netlist"]["components"].values()}


def add_bridge(evidence, ref, left, right):
    part = copy.deepcopy(parts(evidence)["R1"])
    part["props"].update({"Designator": ref, "Value": "0R", "Manufacturer Part": "0R"})
    part["pinInfoMap"]["1"]["net"] = left
    part["pinInfoMap"]["2"]["net"] = right
    evidence["netlist"]["components"][ref] = part
    for key in ("basisBom", "effectiveBom"):
        evidence[key] = evidence[key].rstrip() + f"\n15\t1\t0R\t{ref}\tR0603\t0R\t0R\tM\tC23186\tLCSC\n"


def extension_reports(entry, data):
    script = """
        const api = require(process.argv[1]);
        const rows = JSON.parse(require('fs').readFileSync(0, 'utf8'));
        process.stdout.write(JSON.stringify(rows.map(x => api[process.argv[2]](x))));
    """
    return json.loads(subprocess.run(["node", "-e", script, str(JS), entry], input=json.dumps(data),
                                     capture_output=True, text=True, encoding="utf-8", check=True, timeout=15).stdout)


def cc_cases():
    for rail, expected in (("3V3", "fail"), ("VBUS_5V", "fail"), ("LED_5V_A", "pass")):
        source = basis()
        for part in parts(source).values():
            for pin in part["pinInfoMap"].values():
                if pin["net"] == "CC1":
                    pin["net"] = rail
        yield rail, source, expected
    for dest in ("CC2", "VBUS_5V", "GND"):
        source = basis()
        add_bridge(source, "R8", "CC1", "INTERMEDIATE")
        add_bridge(source, "R9", "INTERMEDIATE", dest)
        yield f"bridged-{dest}", source, "fail"
        source = copy.deepcopy(source)
        source["omittedRefs"] = ["R9"]
        source["variant"] = {"text": "Open", "value": "open"}
        source["effectiveBom"] = source["effectiveBom"].rstrip().rsplit("\n", 1)[0] + "\n"
        yield f"open-{dest}", source, "pass"


class EntrypointTests(unittest.TestCase):
    def test_legacy_and_v2_check_the_same_fitted_cc_path(self):
        for label, source, status in cc_cases():
            with self.subTest(case=label):
                self.assertEqual(check(source, "J1", "GND")["status"], status)
                cc = [i["status"] for i in audit(source)["checks"] if i["ruleId"] == "R-USBC-CC"]
                self.assertEqual(cc[0], status)

    @unittest.skipUnless(shutil.which("node"), "Node is required for the extension")
    def test_quick_check_and_v2_detect_cc_paths_and_bom_identity(self):
        cases = list(cc_cases())
        changed = basis()
        for key in ("basisBom", "effectiveBom"):
            changed[key] = changed[key].replace("0603WAF5101T5E", "WRONG")
        flagged = basis()
        parts(flagged)["C2"]["props"]["Add into BOM"] = "no"
        cases += [("wrong-mpn", changed, "fail"), ("flag", flagged, "fail")]
        reports = extension_reports("quickCheck", [source for _, source, _ in cases])
        for (label, source, expected), report in zip(cases, reports):
            with self.subTest(case=label):
                if label in ("wrong-mpn", "flag"):
                    self.assertEqual(audit(source)["status"], expected)
                    self.assertEqual(report["status"], expected)
                else:
                    checks = [i for i in report["checks"] if i["ruleId"] == "R-USBC-CC"]
                    self.assertEqual(checks[0]["status"], expected)

    @unittest.skipUnless(shutil.which("node"), "Node is required for the extension")
    def test_cli_mcp_and_extension_share_order_verdicts(self):
        evidence = basis()
        order = evidence["effectiveBom"]
        cpl = (DEMO / "cpl-basis-utf16.csv").read_text(encoding="utf-16")
        duplicate = "\n".join(row + "\t" + row.split("\t")[5] for row in order.splitlines())
        cases = (
            ("valid", order, cpl, "pass"),
            ("mixed", (DEMO / "bom-r2-dnp.csv").read_text(encoding="utf-8"), cpl, "fail"),
            ("duplicateValue", duplicate, cpl, "unknown"),
            ("refsOnly", order, "Designator\n" + "\n".join(parts(evidence)), "unknown"),
            ("invalidX", order, cpl.replace("18.288mm", "INVALID", 1), "fail"),
            ("invalidAngle", order, cpl.replace('"90"', '"nan"', 1), "fail"),
            ("invalidSide", order, cpl.replace('"T"', '"inner"', 1), "fail"),
            ("duplicateAxis", order, cpl.replace("Ref X", "Center X", 1), "unknown"),
            ("shiftedFootprint", order, cpl.replace('"C0805"', '"C0402"', 1), "fail"),
        )
        reports = extension_reports("checkOrderMixup", [dict(evidence, orderBom=b, cplText=p) for _, b, p, _ in cases])
        with tempfile.TemporaryDirectory() as folder:
            bom_file, cpl_file = (Path(folder) / name for name in ("order.csv", "cpl.csv"))
            for (label, bom, pos, expected), ext in zip(cases, reports):
                with self.subTest(case=label):
                    bom_file.write_text(bom, encoding="utf-8")
                    cpl_file.write_text(pos, encoding="utf-16")
                    source = str(DEMO / "basis.json")
                    proc = subprocess.run([sys.executable, "-B", "-m", "pcb_doctor", "pre-order", source,
                                           "--bom", str(bom_file), "--cpl", str(cpl_file)], cwd=ROOT,
                                          capture_output=True, text=True, encoding="utf-8", timeout=15)
                    args = {"evidence_path": source, "bom_path": str(bom_file), "cpl_path": str(cpl_file)}
                    reply = handle_message({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                            "params": {"name": "pcb_doctor_pre_order", "arguments": args}})
                    cli = json.loads(proc.stdout)
                    self.assertEqual(cli, reply["result"]["structuredContent"])
                    self.assertEqual(proc.returncode, {"pass": 0, "fail": 1, "unknown": 2}[expected])
                    self.assertEqual((cli["status"], ext["status"]), (expected, expected))
                    self.assertFalse(ext["orderVerified"] or cli["orderVerified"])

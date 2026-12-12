"""Feed identical exported data to the editor extension, CLI, and MCP."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

from pcb_doctor.local_bridge import LocalBridgeServer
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


def all_rules_board():
    """Add the badge SPI pair, an open I²C bus, a reset fault and a crystal to the demo."""
    source = basis()
    badge = parts(json.loads((ROOT / "examples/badge-firmware/badge-snapshot.json").read_text(encoding="utf-8")))
    mcu = badge["U1"]
    mcu["props"]["Designator"] = "U6"
    reset = next(pin for pin in mcu["pinInfoMap"].values() if pin["name"] == "NRST")
    reset["net"] = "GND"
    mcu["pinInfoMap"]["extra"] = {"number": "49", "name": "SDA", "net": "SDA"}
    source["netlist"]["components"].update(U6=mcu, U5=badge["U5"])
    for key in ("basisBom", "effectiveBom"):
        source[key] = source[key].rstrip() + (
            "\n13\t1\tMCU\tU6\tLQFP-48(7x7)\t\tCH32V203C8T6\tWCH\tC3001172\tLCSC"
            "\n14\t1\tIMU\tU5\tLGA-14(2.5x3)\t\tLSM6DS3TR-C\tST\tC967633\tLCSC\n"
        )
    add_bridge(source, "X1", "OSC_IN", "OSC_OUT")
    return source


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

    @unittest.skipUnless(shutil.which("node"), "Node is required for the extension")
    def test_live_bridge_matches_cli_across_all_nine_rules(self):
        script = """
            const api = require(process.argv[1]), fs = require('fs');
            const evidence = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
            const config = {bridgeUrl: process.argv[3], bridgeToken: process.argv[4]};
            const dialogs = [], saved = [];
            global.eda = {
              sys_Dialog: {showConfirmationMessage: (text, title, ok, cancel, done) => {
                dialogs.push(text); done(true);
              }},
              sys_FileSystem: {saveFile: async (file, name) => saved.push([name, await file.text()])}
            };
            (async () => {
              const audit = await api.quickAudit({...config, evidence});
              global.__pcbDoctorBridgeUrl = config.bridgeUrl;
              global.__pcbDoctorBridgeToken = config.bridgeToken;
              const order = await api.orderCheck({...evidence, orderBom: fs.readFileSync(process.argv[5]),
                cplText: fs.readFileSync(process.argv[6]), requireFull: true});
              const results = [audit, order];
              results.forEach((item, i) => {
                if (item.kernelSource !== 'python-local-bridge' || item.partialRules !== false ||
                    !Array.isArray(item.rootCauses) || !item.htmlReport.startsWith('<!DOCTYPE html>') ||
                    !dialogs[i].includes('本机 Python') || !dialogs[i].includes('9 类全规则') ||
                    saved[i][0] !== 'pcb-doctor-report.html' || saved[i][1] !== item.htmlReport)
                  throw new Error(JSON.stringify(item));
              });
              if (!dialogs[1].includes('orderVerified: false')) throw new Error(dialogs[1]);
              console.log(JSON.stringify(results));
            })().catch(e => {console.error(e); process.exit(1);});
        """
        bom = str(DEMO / "bom-basis.csv")
        cpl = str(DEMO / "cpl-basis-utf16.csv")
        with tempfile.TemporaryDirectory() as folder, LocalBridgeServer(port=0) as server:
            path = Path(folder) / "evidence.json"
            path.write_text(json.dumps(all_rules_board()), encoding="utf-8")
            thread = Thread(target=server.serve_forever, args=(0.02,))
            thread.start()
            try:
                proc = subprocess.run(["node", "-e", script, str(JS), str(path), server.url, server.token, bom, cpl],
                                      cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
                self.assertEqual(proc.returncode, 0, proc.stderr[:1000])
                reports = json.loads(proc.stdout)
            finally:
                server.shutdown()
                thread.join(5)
            rules = {"R-USBC-CC", "R-PWR-DECOUP", "R-BOM-SYNC", "R-EVAR-DIFF", "R-BUS-MODE",
                     "R-I2C-PULLUP", "R-XTAL-LOAD", "R-MCU-RESET", "R-LED-LIMIT"}
            for command, extra, report in (
                ("audit", [], reports[0]),
                ("pre-order", ["--bom", bom, "--cpl", cpl, "--require-full"], reports[1]),
            ):
                with self.subTest(command=command):
                    proc = subprocess.run([sys.executable, "-B", "-m", "pcb_doctor", command, str(path), *extra],
                                          cwd=ROOT, capture_output=True, encoding="utf-8", timeout=15)
                    cli = json.loads(proc.stdout)
                    self.assertEqual(report["exitCode"], proc.returncode)
                    self.assertEqual(report["checks"], cli["checks"])
                    self.assertTrue(rules.issubset({check["ruleId"] for check in report["checks"]}))
                    # CLI exposes blocking references through each failed check's target.
                    expected = {
                        "status": cli["status"], "healthScore": cli["healthScore"],
                        "orderVerified": cli.get("orderVerified", False),
                        "blockingDesignators": sorted({item["target"]["designator"] for item in cli["checks"]
                                                      if item["status"] == "fail" and item["target"].get("designator")}),
                    }
                    self.assertIn("U6", expected["blockingDesignators"])
                    self.assertEqual(json.dumps({k: report[k] for k in expected}), json.dumps(expected))
                    if command == "pre-order":
                        self.assertEqual(report["missingStages"], cli["missingStages"])
                        self.assertEqual(report["rootCauses"], cli["rootCauses"])

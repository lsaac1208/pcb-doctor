import json
import os
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_doctor.report_html import group_root_causes, render_html_report


PAYLOAD = "<script>alert(1)</script>"
BAD_URL = "javascript:alert(1)"
BAD_URL_MIXED = "JavaScript:alert(1)"


class _Balance(HTMLParser):
    VOID = {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.VOID:
            return
        if not self.stack or self.stack[-1] != tag:
            self.errors.append(f"unexpected </{tag}>; stack={self.stack[-6:]}")
            return
        self.stack.pop()

    def close(self):
        super().close()
        if self.stack:
            self.errors.append("unclosed:" + ",".join(self.stack))


def fail_report():
    return {
        "schema": "pcb-doctor/report/v2",
        "status": "fail",
        "healthScore": 42,
        "project": "PCB Doctor USB-C CC Assembly Fixture.eprj3",
        "schematic": "Schematic1",
        "variant": "R2-DNP",
        "edaVersion": "4.1.105",
        "bomSource": "evar-reexport",
        "summary": {
            "totalChecks": 2,
            "passed": 1,
            "failed": 1,
            "unknown": 0,
            "criticalFailures": 1,
            "warnings": 0,
            "fixableCount": 1,
        },
        "checks": [
            {
                "id": "chk-cc1",
                "ruleId": "USB_C_CC1_RD",
                "category": "usb-c",
                "title": "CC1 下拉电阻在装配",
                "severity": "critical",
                "status": "pass",
                "target": {"designator": "R1", "pin": "J1.A5", "net": "CC1"},
                "message": "J1.A5 经 R1 下拉到 GND，标称值符合 5.1 kΩ。",
                "evidence": {
                    "basisPresent": True,
                    "effectivePresent": True,
                    "value": "5.1kΩ",
                    "footprint": "R0402",
                    "supplierPart": "C23154",
                    "datasheet": "https://item.szlcsc.com/datasheet/R1/1.html",
                },
                "standardRef": "USB Type-C R2.2 §4.5.1.2.1",
                "fixable": False,
                "fixHint": "",
            },
            {
                "id": "chk-cc2",
                "ruleId": "USB_C_CC2_RD",
                "category": "usb-c",
                "title": "CC2 下拉电阻被变体排除",
                "severity": "critical",
                "status": "fail",
                "target": {"designator": "R2", "pin": "J1.B5", "net": "CC2"},
                "message": "J1.B5 的下拉电阻 R2 由装配变体 R2-DNP 排除，受电端无法识别。",
                "evidence": {
                    "basisPresent": True,
                    "effectivePresent": False,
                    "value": "5.1kΩ",
                    "footprint": "R0402",
                    "supplierPart": "C23154",
                    "datasheet": "https://item.szlcsc.com/datasheet/R2/2.html",
                },
                "standardRef": "USB Type-C R2.2 CC2 Rd",
                "fixable": True,
                "fixHint": "在变体 R2-DNP 中恢复 R2 的 Add into BOM。",
            },
        ],
        "repairPlan": {
            "schema": "pcb-doctor/repair/v1",
            "project": "examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3",
            "schematic": "Schematic1",
            "variant": "R2-DNP",
            "applicable": True,
            "actions": [
                {
                    "actionId": "act-restore-r2",
                    "kind": "restore-bom",
                    "designator": "R2",
                    "variant": "R2-DNP",
                    "reason": "CC2 缺少 Rd",
                    "preconditions": ["网表仍包含 R2", "变体文件可写"],
                    "effect": "R2 重新加入装配 BOM，CC2 恢复 5.1 kΩ 下拉",
                }
            ],
        },
    }


def pass_report():
    return {
        "schema": "pcb-doctor/report/v2",
        "status": "pass",
        "healthScore": 96,
        "project": "PCB Doctor USB-C CC Assembly Fixture.eprj3",
        "schematic": "Schematic1",
        "variant": "R2-DNP",
        "edaVersion": "4.1.105",
        "bomSource": "evar-reexport",
        "summary": {
            "totalChecks": 1,
            "passed": 1,
            "failed": 0,
            "unknown": 0,
            "criticalFailures": 0,
            "warnings": 0,
            "fixableCount": 0,
        },
        "checks": [
            {
                "id": "chk-cc1",
                "ruleId": "USB_C_CC1_RD",
                "title": "CC1 下拉电阻在装配",
                "severity": "critical",
                "status": "pass",
                "target": {"designator": "R1", "pin": "J1.A5", "net": "CC1"},
                "message": "CC1 下拉保持有效。",
                "evidence": {"value": "5.1kΩ"},
                "fixable": False,
            }
        ],
    }


def closed_loop_diff():
    return {
        "schema": "pcb-doctor/diff/v1",
        "before": {
            "status": "fail",
            "healthScore": 42,
            "variant": "R2-DNP",
            "omittedRefs": ["R2-OMITTED"],
        },
        "after": {
            "status": "pass",
            "healthScore": 96,
            "variant": "R2-DNP",
            "omittedRefs": [],
        },
        "scoreDelta": 54,
        "netlistUnchanged": True,
        "bomDiff": {
            "added": ["RESTORED-R2"],
            "removed": ["REMOVED-X"],
            "changed": ["CHANGED-J1"],
        },
        "checkTransitions": [
            {
                "id": "chk-cc2",
                "ruleId": "USB_C_CC2_RD",
                "from": "fail",
                "to": "pass",
                "title": "CC2 下拉恢复",
            }
        ],
        "unrelatedChanges": [],
        "verifiedClean": True,
    }


class ReportHtmlTests(unittest.TestCase):
    def assert_balanced(self, page):
        self.assertTrue(page.lower().startswith("<!doctype html>"))
        self.assertIn("</html>", page.lower())
        parser = _Balance()
        parser.feed(page)
        parser.close()
        self.assertEqual(parser.errors, [])
        self.assertEqual(parser.stack, [])

    def assert_offline(self, page):
        lowered = page.lower()
        self.assertNotIn('<link rel="stylesheet" href="http', lowered)
        self.assertNotIn('<script src="http', lowered)
        self.assertNotIn("cdn.jsdelivr", lowered)
        self.assertNotIn("unpkg.com", lowered)
        self.assertNotIn("fonts.googleapis", lowered)
        self.assertNotIn("cdnjs.cloudflare", lowered)
        self.assertEqual(page.count("<script"), 3)

    def test_fail_report_renders_dashboard(self):
        page = render_html_report(fail_report())
        self.assert_balanced(page)
        self.assert_offline(page)
        self.assertIn("PCB Doctor", page)
        self.assertIn(">FAIL<", page)
        self.assertIn('data-health="42"', page)
        self.assertIn('class="gauge-card tone-bad"', page)
        self.assertIn("严重阻断", page)
        self.assertIn("告警", page)
        self.assertIn("可自动修复 1", page)
        self.assertIn("R1", page)
        self.assertIn("R2", page)
        self.assertIn("J1.A5", page)
        self.assertIn("J1.B5", page)
        self.assertIn("CC1", page)
        self.assertIn("CC2", page)
        self.assertIn("USB_C_CC1_RD", page)
        self.assertIn("USB_C_CC2_RD", page)
        self.assertIn("Schematic1", page)
        self.assertIn("R2-DNP", page)
        self.assertIn("4.1.105", page)
        self.assertIn("evar-reexport", page)
        self.assertIn("USB Type-C R2.2 CC2 Rd", page)
        self.assertIn("在变体 R2-DNP 中恢复 R2 的 Add into BOM。", page)
        self.assertIn('href="https://item.szlcsc.com/datasheet/R2/2.html"', page)
        self.assertIn('rel="noopener noreferrer"', page)
        self.assertIn('target="_blank"', page)
        self.assertIn("<h2>可审核修复方案</h2>", page)
        self.assertIn("act-restore-r2", page)
        self.assertIn("网表仍包含 R2", page)
        self.assertIn("变体文件可写", page)
        self.assertIn("R2 重新加入装配 BOM，CC2 恢复 5.1 kΩ 下拉", page)
        self.assertIn("python3 scripts/pcb_doctor.py fix", page)
        self.assertIn("--plan", page)
        self.assertIn("--out", page)
        self.assertIn("--schematic", page)
        self.assertIn("--approve", page)
        self.assertIn("--verify", page)
        self.assertIn("examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3", page)
        self.assertIn("亮 / 暗色", page)
        self.assertIn("导出 Markdown 纪要", page)
        self.assertIn("打印 / 存 PDF", page)
        self.assertIn("严重失败", page)
        self.assertIn("无法判定", page)
        self.assertIn(">通过<", page)
        self.assertIn("搜索位号、网络、规则 ID 或描述", page)
        self.assertIn("确定性规则引擎本地验算，证据不足拒绝放行", page)
        self.assertIn("#嘉立创EDA AI生态热身赛", page)
        self.assertNotIn("<h2>修复前后闭环</h2>", page)
        self.assertIn("基础 BOM 在册", page)
        self.assertIn(">是<", page)
        self.assertIn(">否<", page)

    def test_diff_closed_loop(self):
        page = render_html_report(pass_report(), closed_loop_diff())
        self.assert_balanced(page)
        self.assert_offline(page)
        self.assertIn(">PASS<", page)
        self.assertIn('data-health="96"', page)
        self.assertIn('class="gauge-card tone-good"', page)
        self.assertIn("<h2>修复前后闭环</h2>", page)
        self.assertIn(">42<", page)
        self.assertIn(">96<", page)
        self.assertIn('data-delta="+54"', page)
        self.assertIn("+54", page)
        self.assertIn("网表拓扑零误改", page)
        self.assertIn("复核通过", page)
        self.assertIn("<h3>BOM 恢复项</h3>", page)
        self.assertIn("RESTORED-R2", page)
        self.assertIn("REMOVED-X", page)
        self.assertIn("CHANGED-J1", page)
        self.assertIn("<h3>检查项状态翻转</h3>", page)
        self.assertIn("USB_C_CC2_RD", page)
        self.assertIn("CC2 下拉恢复", page)
        self.assertIn("fail → pass", page)
        self.assertIn("R2-OMITTED", page)
        self.assertNotIn("<h2>可审核修复方案</h2>", page)

    def test_sparse_and_partial_inputs(self):
        empty = render_html_report({})
        self.assert_balanced(empty)
        self.assert_offline(empty)
        self.assertIn(">UNKNOWN<", empty)
        self.assertIn('class="gauge-card tone-unknown"', empty)
        self.assertIn('data-health=""', empty)
        self.assertIn("本次没有诊断项。", empty)
        self.assertNotIn("<h2>修复前后闭环</h2>", empty)
        self.assertNotIn("<h2>可审核修复方案</h2>", empty)

        weird = render_html_report(
            {
                "healthScore": True,
                "status": "PASS",
                "summary": None,
                "checks": [None, "bad", {"severity": "WARNING", "fixable": "yes"}],
                "variant": {"text": "Basis", "value": "basis"},
                "repairPlan": {"actions": None},
                "project": "   ",
            },
            {
                "before": None,
                "after": [],
                "scoreDelta": "nope",
                "netlistUnchanged": "yes",
                "verifiedClean": 1,
                "bomDiff": None,
                "checkTransitions": [None, "x", {}],
                "unrelatedChanges": "丝印移动",
            },
        )
        self.assert_balanced(weird)
        self.assert_offline(weird)
        self.assertIn(">PASS<", weird)
        self.assertIn("Basis", weird)
        self.assertIn('class="gauge-card tone-unknown"', weird)
        self.assertIn("<h2>修复前后闭环</h2>", weird)
        self.assertIn("网表未核验", weird)
        self.assertIn("丝印移动", weird)
        self.assertNotIn("<h2>可审核修复方案</h2>", weird)

        shaped = render_html_report(
            {
                "healthScore": "70",
                "status": "fail",
                "repairPlan": {
                    "applicable": False,
                    "project": "board.eprj3",
                    "actions": [
                        {
                            "actionId": "a-1",
                            "preconditions": {"writable": True, "note": "检查网表"},
                            "effect": {"net": "CC2"},
                        }
                    ],
                },
            },
            {
                "before": {"healthScore": 80, "status": "pass", "variant": {"text": "Basis"}},
                "after": {"healthScore": 70, "status": "fail"},
                "scoreDelta": -10,
                "netlistUnchanged": False,
                "verifiedClean": False,
                "bomDiff": {
                    "added": [{"designator": "C3", "value": "100nF"}],
                    "removed": "R9",
                    "changed": [{"designator": "J1", "before": "A", "after": "B"}],
                },
                "checkTransitions": [
                    {"ruleId": "REG-1", "from": "pass", "to": "fail", "title": "回归"}
                ],
            },
        )
        self.assert_balanced(shaped)
        self.assert_offline(shaped)
        self.assertIn('class="gauge-card tone-warn"', shaped)
        self.assertIn('data-health="70"', shaped)
        self.assertIn("网表已变化", shaped)
        self.assertIn("复核未通过", shaped)
        self.assertIn('data-delta="-10"', shaped)
        self.assertIn("C3 100nF", shaped)
        self.assertIn("R9", shaped)
        self.assertIn("J1 A → B", shaped)
        self.assertIn("REG-1", shaped)
        self.assertIn("pass → fail", shaped)
        self.assertIn("回归", shaped)
        self.assertIn("<h2>可审核修复方案</h2>", shaped)
        self.assertIn("当前不可直接套用", shaped)
        self.assertIn("writable：是", shaped)
        self.assertIn("检查网表", shaped)
        self.assertIn("python3 scripts/pcb_doctor.py fix", shaped)
        self.assertIn("board.eprj3", shaped)

    def test_score_color_bands(self):
        expected = {
            100: "tone-good",
            90: "tone-good",
            89: "tone-warn",
            60: "tone-warn",
            59: "tone-bad",
            0: "tone-bad",
        }
        for score, tone in expected.items():
            with self.subTest(score=score):
                page = render_html_report({"healthScore": score, "status": "unknown"})
                self.assert_balanced(page)
                self.assertIn(f'class="gauge-card {tone}"', page)
                self.assertIn(f'data-health="{score}"', page)
                self.assertIn('<p class="gauge-band">证据不足（拒绝放行）</p>', page)
                self.assertNotIn('<p class="gauge-band">通过区间</p>', page)

        fail_90 = render_html_report({"healthScore": 90, "status": "fail"})
        self.assert_balanced(fail_90)
        self.assertIn('<p class="gauge-band">存在未通过项（需复核）</p>', fail_90)
        self.assertNotIn('<p class="gauge-band">通过区间</p>', fail_90)

        pass_95 = render_html_report({"healthScore": 95, "status": "pass"})
        self.assert_balanced(pass_95)
        self.assertIn('<p class="gauge-band">通过区间</p>', pass_95)

    def test_xss_and_url_scheme(self):
        page = render_html_report(
            {
                "project": PAYLOAD,
                "schematic": PAYLOAD,
                "variant": PAYLOAD,
                "edaVersion": PAYLOAD,
                "bomSource": PAYLOAD,
                "status": "fail",
                "healthScore": 10,
                "checks": [
                    {
                        "id": PAYLOAD,
                        "ruleId": PAYLOAD,
                        "category": PAYLOAD,
                        "title": PAYLOAD,
                        "message": PAYLOAD,
                        "standardRef": PAYLOAD,
                        "fixHint": PAYLOAD,
                        "target": {
                            "designator": PAYLOAD,
                            "pin": '"><img src=x onerror=alert(1)>',
                            "net": PAYLOAD,
                        },
                        "evidence": {
                            "supplierPart": PAYLOAD,
                            "datasheet": BAD_URL,
                            "link": BAD_URL_MIXED,
                            "value": "5.1k",
                        },
                    },
                    {
                        "ruleId": "SAFE-URL",
                        "evidence": {"datasheet": "https://datasheet.example/safe.pdf"},
                    },
                ],
                "repairPlan": {
                    "project": PAYLOAD,
                    "actions": [
                        {
                            "actionId": PAYLOAD,
                            "kind": PAYLOAD,
                            "designator": PAYLOAD,
                            "reason": PAYLOAD,
                            "preconditions": [PAYLOAD],
                            "effect": PAYLOAD,
                        }
                    ],
                },
            },
            {
                "before": {"healthScore": 10, "status": "fail"},
                "after": {"healthScore": 10, "status": "fail"},
                "scoreDelta": 0,
                "bomDiff": {"added": [PAYLOAD], "removed": [], "changed": []},
                "checkTransitions": [
                    {"ruleId": PAYLOAD, "from": "fail", "to": "fail", "title": PAYLOAD}
                ],
                "unrelatedChanges": [PAYLOAD],
            },
        )
        self.assert_balanced(page)
        self.assert_offline(page)
        self.assertNotIn(PAYLOAD, page)
        self.assertNotIn("javascript:", page.lower())
        self.assertNotIn("<img", page.lower())
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&lt;img", page)
        self.assertIn("已拦截不安全链接", page)
        self.assertIn('href="https://datasheet.example/safe.pdf"', page)
        self.assertEqual(page.count("<script"), 3)
        self.assertEqual(page.count("</script>"), 3)

    def test_cli_writes_html(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            report_path = root / "report.json"
            diff_path = root / "diff.json"
            out_path = root / "nested" / "report.html"
            report_path.write_text(json.dumps(fail_report(), ensure_ascii=False), encoding="utf-8")
            diff_path.write_text(json.dumps(closed_loop_diff(), ensure_ascii=False), encoding="utf-8")
            run = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "pcb_doctor.report_html",
                    str(report_path),
                    "--out",
                    str(out_path),
                    "--diff",
                    str(diff_path),
                ],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertTrue(out_path.is_file())
            text = out_path.read_text(encoding="utf-8")
            self.assert_balanced(text)
            self.assert_offline(text)
            self.assertIn("PCB Doctor", text)
            self.assertIn("<h2>修复前后闭环</h2>", text)
            self.assertIn("RESTORED-R2", text)
            self.assertIn("确定性规则引擎本地验算，证据不足拒绝放行", text)

            missing = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "pcb_doctor.report_html",
                    str(root / "missing.json"),
                    "--out",
                    str(root / "should-not-exist.html"),
                ],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertNotEqual(missing.returncode, 0)
            self.assertFalse((root / "should-not-exist.html").exists())

    def test_main_cli_report_handles_real_fixtures_and_fix_bundle(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            out_faulty = root / "sub" / "power-faulty.html"
            run = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ROOT / "scripts" / "pcb_doctor.py"),
                    "report",
                    str(ROOT / "examples" / "power-mcu" / "faulty.json"),
                    "--out",
                    str(out_faulty),
                ],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(run.stdout)
            self.assertEqual((payload["status"], payload["reportStatus"]), ("pass", "fail"))
            text = out_faulty.read_text(encoding="utf-8")
            self.assert_balanced(text)
            self.assert_offline(text)
            self.assertIn("Content-Security-Policy", text)
            self.assertIn("default-src 'none'", text)
            self.assertIn('data-health="55"', text)
            self.assertIn("目标 BOM 缺失", text)
            self.assertIn("python3 scripts/pcb_doctor.py fix", text)
            self.assertIn("&lt;path/to/", text)
            self.assertIn("--plan", text)
            self.assertIn("--out", text)
            # Critical failure card should appear before passing cards.
            self.assertLess(text.index("U2 电源去耦"), text.index("U1 电源去耦"))

            bundle_path = root / "fix-bundle.json"
            bundle_path.write_text(
                json.dumps({"status": "pass", "report": pass_report(), "diff": closed_loop_diff()}, ensure_ascii=False),
                encoding="utf-8",
            )
            out_bundle = root / "bundle.html"
            run_bundle = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ROOT / "scripts" / "pcb_doctor.py"),
                    "report",
                    str(bundle_path),
                    "--out",
                    str(out_bundle),
                ],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(run_bundle.returncode, 0, run_bundle.stderr)
            bundle_html = out_bundle.read_text(encoding="utf-8")
            self.assert_balanced(bundle_html)
            self.assertIn("<h2>修复前后闭环</h2>", bundle_html)
            self.assertIn("RESTORED-R2", bundle_html)

    def test_report_rejects_offline_fix_without_verify(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            offline_fix = root / "offline-fix.json"
            offline_fix.write_text(
                json.dumps({"status": "pass", "verification": "offline", "changedFiles": ["a.evar"]}),
                encoding="utf-8",
            )
            bad_report = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ROOT / "scripts" / "pcb_doctor.py"),
                    "report",
                    str(offline_fix),
                    "--out",
                    str(root / "should-not-write.html"),
                ],
                cwd=str(ROOT),
                capture_output=True,
                encoding="utf-8",
                env=env,
                check=False,
            )
            self.assertEqual(bad_report.returncode, 2)
            self.assertFalse((root / "should-not-write.html").exists())

    def test_cross_layer_evidence_fields_render_chinese_labels(self):
        page = render_html_report({
            "status": "fail",
            "healthScore": 40,
            "checks": [{
                "id": "fw-evidence",
                "ruleId": "R-FW",
                "title": "固件证据字段",
                "severity": "warning",
                "status": "fail",
                "evidence": {
                    "valueSource": PAYLOAD,
                    "lcscPartName": "AMS1117-<3.3>",
                    "internalResetPullup": "10k & 5%",
                    "matchedPart": PAYLOAD,
                    "bridgeResistor": "R9<0>",
                    "resistorValueSources": {"R2": {"valueSource": "LCSC Part Name"}},
                },
            }],
        })
        self.assert_balanced(page)
        self.assert_offline(page)
        for label in ("阻值来源", "立创器件名", "内置复位上拉", "匹配型号", "桥接电阻", "各电阻阻值来源"):
            self.assertIn(f'<th scope="row">{label}</th>', page)
        for key in ("valueSource", "lcscPartName", "internalResetPullup", "matchedPart",
                    "bridgeResistor", "resistorValueSources"):
            self.assertNotIn(f'<th scope="row">{key}</th>', page)
        self.assertNotIn(PAYLOAD, page)
        self.assertGreaterEqual(page.count("&lt;script&gt;alert(1)&lt;/script&gt;"), 2)
        self.assertIn("AMS1117-&lt;3.3&gt;", page)
        self.assertIn("10k &amp; 5%", page)
        self.assertIn("R9&lt;0&gt;", page)

    def test_power_and_external_pullup_contract_labels(self):
        requirements = [
            {"requirement": "railVoltages", "key": "MAIN_IN", "status": "unknown", "reason": "轨压冲突"},
            {"requirement": "externalPullups", "key": "SDA", "status": "pass", "reason": "J2 已装配"},
        ]
        report = {
            "status": "unknown",
            "intent": {"name": "外接底板", "status": "unknown", "requirements": requirements},
            "checks": [{
                "id": "ORDER-INTENT",
                "ruleId": "R-ORDER-INTENT",
                "status": "unknown",
                "severity": "critical",
                "evidence": {
                    "requirements": requirements,
                    "railVoltages": {"MAIN_IN": "12V"},
                    "externalPullups": {"SDA": {"connector": "J2", "rail": "3V3"}},
                    "voltageSource": "order-intent-conflict",
                    "externalPullup": {"connector": "<J2>", "connectorFitted": True},
                },
            }],
        }
        page = render_html_report(report)
        self.assert_balanced(page)
        self.assert_offline(page)
        for label in ("自定义轨压", "跨板外部上拉", "轨压判定依据", "跨板连接器核验"):
            self.assertIn(f'<th scope="row">{label}</th>', page)
        self.assertIn("自定义轨压 · MAIN_IN · unknown · 轨压冲突", page)
        self.assertIn("跨板外部上拉 · SDA · pass · J2 已装配", page)
        self.assertIn("&lt;J2&gt;", page)

    def test_root_cause_dedup_partial_score_and_release_gate(self):
        page = render_html_report({
            "status": "fail",
            "healthScore": 25,
            "orderVerified": False,
            "orderFiles": {},
            "checks": [
                {
                    "id": "bom",
                    "ruleId": "R-ORDER-BOM-MISSING",
                    "status": "fail",
                    "severity": "critical",
                    "category": "order-bom",
                    "target": {"designator": "R2"},
                    "message": "待上传 BOM 缺少 R2。",
                },
                {
                    "id": "dnp",
                    "ruleId": "R-CPL-DNP",
                    "status": "fail",
                    "severity": "critical",
                    "category": "cpl",
                    "target": {"designator": "R2"},
                    "message": "R2 残留在贴片坐标。",
                },
                {
                    "id": "sync",
                    "ruleId": "R-CPL-SYNC",
                    "status": "fail",
                    "severity": "critical",
                    "category": "cpl",
                    "target": {"designator": "R2"},
                    "message": "贴片坐标含幽灵位号 R2。",
                },
                {
                    "id": "cc",
                    "ruleId": "R-USBC-CC",
                    "status": "fail",
                    "severity": "critical",
                    "category": "usb-c-power",
                    "target": {"designator": "R1"},
                    "message": "R1 下拉不一致。",
                },
            ],
        })
        self.assert_balanced(page)
        self.assertIn('id="root-cause-summary"', page)
        self.assertLess(page.index('id="root-cause-summary"'), page.index('id="overview"'))
        self.assertIn("禁止投板 · orderVerified: 否", page)
        self.assertEqual(page.count("触发 3 条互锁拦截"), 1)
        self.assertIn("位号 <code>R2</code>", page)
        self.assertIn("触发 1 条互锁拦截", page)
        self.assertIn("R-ORDER-BOM-MISSING", page)
        self.assertIn("R-CPL-DNP", page)
        self.assertIn("R-CPL-SYNC", page)
        self.assertIn("影响阶段：", page)
        self.assertIn("需人工改单", page)

        partial = render_html_report({
            "status": "pass",
            "healthScore": 100,
            "orderVerified": False,
            "orderFiles": {},
            "checks": [{
                "id": "ok",
                "ruleId": "R-BOM-SYNC",
                "status": "pass",
                "severity": "info",
                "target": {"designator": "R1"},
                "message": "一致。",
            }],
        })
        self.assertIn("100 (局部)", partial)
        self.assertIn('data-health="100"', partial)
        self.assertIn("局部核验 · 整单未核验", partial)
        self.assertIn('class="partial-caution"', partial)
        self.assertIn('class="badge badge-unknown">PARTIAL', partial)
        self.assertIn("局部通过，整单未核验", partial)
        self.assertNotIn('class="gauge-band">通过区间', partial)

        cleared = render_html_report({
            "status": "pass",
            "healthScore": 100,
            "orderVerified": True,
            "orderFiles": {},
            "checks": [{
                "id": "ok",
                "ruleId": "R-BOM-SYNC",
                "status": "pass",
                "severity": "info",
                "target": {"designator": "R1"},
                "message": "一致。",
            }],
        })
        self.assertIn("允许投板 · orderVerified: 是", cleared)
        self.assertIn("发单核验通过", cleared)
        self.assertNotIn("100 (局部)", cleared)
        self.assertNotIn('class="partial-caution"', cleared)

    def test_provided_root_causes_escape_html(self):
        page = render_html_report({
            "status": "fail",
            "healthScore": 10,
            "orderVerified": False,
            "rootCauses": [{
                "designator": PAYLOAD,
                "ruleIds": ["R-ORDER-BOM-MISSING", "R-CPL-DNP"],
                "stages": ["发单 BOM"],
                "explanation": "<img src=x onerror=alert(1)>",
                "repairable": False,
            }],
            "checks": [{
                "id": "ignored",
                "ruleId": "R-USBC-CC",
                "status": "fail",
                "severity": "critical",
                "target": {"designator": "R9"},
                "message": "这条检查不应再单独成卡。",
            }],
        })
        self.assert_balanced(page)
        self.assert_offline(page)
        self.assertNotIn(PAYLOAD, page)
        self.assertNotIn("<img", page.lower())
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)
        self.assertIn("&lt;img", page)
        self.assertEqual(page.count("触发 2 条互锁拦截"), 1)
        self.assertNotIn("位号 <code>R9</code>", page)
        self.assertEqual(page.count("<script"), 3)
        self.assertEqual(page.count("</script>"), 3)

    def test_preorder_triggered_check_ids_resolve_rules_and_stages(self):
        report = {
            "status": "fail",
            "healthScore": 25,
            "orderVerified": False,
            "rootCauses": [{
                "designator": "R2",
                "status": "fail",
                "severity": "critical",
                "triggeredCheckIds": ["ORDER-BOM-MISSING-R2", "CPL-DNP-R2"],
                "stages": ["order-bom", "pack-check"],
                "fixable": True,
                "summary": "发单 BOM 漏了 R2。",
            }],
            "checks": [
                {
                    "id": "ORDER-BOM-MISSING-R2",
                    "ruleId": "R-ORDER-BOM-MISSING",
                    "status": "fail",
                    "severity": "critical",
                    "target": {"designator": "R2"},
                    "message": "发单 BOM 漏了 R2。",
                },
                {
                    "id": "CPL-DNP-R2",
                    "ruleId": "R-CPL-DNP",
                    "status": "fail",
                    "severity": "critical",
                    "target": {"designator": "R2"},
                    "message": "CPL 残留 R2。",
                },
            ],
        }
        causes = group_root_causes(report)
        self.assertEqual(causes[0]["ruleIds"], ["R-ORDER-BOM-MISSING", "R-CPL-DNP"])
        self.assertEqual(causes[0]["stages"], ["发单 BOM", "贴片坐标"])
        self.assertEqual(causes[0]["count"], 2)
        page = render_html_report(report)
        self.assert_balanced(page)
        self.assertIn("发单 BOM、贴片坐标", page)
        self.assertIn("R-ORDER-BOM-MISSING", page)
        self.assertIn("触发 2 条互锁拦截", page)

    def test_other_variant_summary_partial_repair_and_coverage_stage_preserved(self):
        report = {
            "status": "fail",
            "healthScore": 25,
            "orderVerified": False,
            "checks": [
                {
                    "id": "USBC-CC-B5",
                    "ruleId": "R-USBC-CC",
                    "status": "fail",
                    "severity": "critical",
                    "fixable": True,
                    "target": {"designator": "R2"},
                    "message": "R2 未装配。",
                },
                {
                    "id": "PLACEMENT-OFFSET-R2",
                    "ruleId": "R-PLACEMENT-COMPARE",
                    "status": "fail",
                    "severity": "critical",
                    "fixable": False,
                    "target": {"designator": "R2"},
                    "message": "R2 坐标偏移 20 mm。",
                },
                {
                    "id": "ORDER-TRACE",
                    "ruleId": "R-ORDER-TRACE",
                    "category": "order-review",
                    "status": "fail",
                    "severity": "critical",
                    "fixable": False,
                    "target": {},
                    "message": "在给定候选中，两份文件共同符合 Basis，与所选目标不符。",
                },
                {
                    "id": "ORDER-COVERAGE",
                    "ruleId": "R-ORDER-COVERAGE",
                    "category": "order-review",
                    "status": "unknown",
                    "severity": "critical",
                    "fixable": False,
                    "target": {},
                    "message": "缺少 Gerber 归档。",
                },
            ],
        }
        causes = group_root_causes(report)
        r2_cause = next(c for c in causes if c["designator"] == "R2")
        self.assertEqual(r2_cause["repairScope"], "partial")
        self.assertIn("R2 坐标偏移 20 mm。", r2_cause["explanation"])
        order_cause = next(c for c in causes if c["kind"] == "order-conflict")
        self.assertIn("两份文件共同符合 Basis", order_cause["explanation"])
        self.assertEqual(order_cause["stages"], ["订单变体对照", "完整投板覆盖"])
        coverage_only = group_root_causes({
            "status": "unknown",
            "checks": [{
                "id": "ORDER-COVERAGE",
                "ruleId": "R-ORDER-COVERAGE",
                "category": "order-review",
                "status": "unknown",
                "severity": "critical",
                "target": {},
                "message": "缺少 Gerber 归档。",
            }],
        })
        self.assertEqual(coverage_only[0]["stages"], ["完整投板覆盖"])
        page = render_html_report(report)
        self.assert_balanced(page)
        self.assertIn("部分可自动修复（含需人工项）", page)
        self.assertIn("两份文件共同符合 Basis", page)
        self.assertIn("完整投板覆盖", page)


if __name__ == "__main__":
    unittest.main()

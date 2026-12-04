"""Cross-checks for pick-and-place files against assembly evidence."""

import copy
import json
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_doctor import EvidenceError
from pcb_doctor.pack_check import check_production_pack, parse_cpl_bytes, parse_cpl_file
from pcb_doctor.report_html import render_html_report


USB = ROOT / "examples" / "usb-c-cc"
PACK = ROOT / "examples" / "pack-cpl"
BASIS_CPL = PACK / "usbc-basis-utf16.csv"
LEAKED_CPL = PACK / "usbc-dnp-leaked.csv"
MISSING_CPL = PACK / "usbc-missing-part.csv"
DRIFT_CPL = PACK / "usbc-rotation-drift.csv"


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


def load_evidence(name):
    return json.loads((USB / name).read_text(encoding="utf-8"))


def checks(report, rule, status=None):
    return [
        item for item in report["checks"]
        if item["ruleId"] == rule and (status is None or item["status"] == status)
    ]


def write_cpl(directory, name, header, rows, *, encoding="utf-8", delimiter=","):
    path = Path(directory) / name
    lines = [delimiter.join(header)]
    lines.extend(delimiter.join(row) for row in rows)
    text = "\n".join(lines) + "\n"
    if encoding == "utf-16-le":
        path.write_bytes(b"\xff\xfe" + text.encode("utf-16-le"))
    elif encoding == "utf-16-be":
        path.write_bytes(b"\xfe\xff" + text.encode("utf-16-be"))
    elif encoding == "utf-8-sig":
        path.write_bytes(text.encode("utf-8-sig"))
    else:
        path.write_text(text, encoding="utf-8")
    return path


class ParseTests(unittest.TestCase):
    def test_utf16_tab_fixture_matches_easyeda_export(self):
        raw = BASIS_CPL.read_bytes()
        self.assertTrue(raw.startswith(b"\xff\xfe"))
        text = raw.decode("utf-16")
        self.assertIn("\t", text.splitlines()[0])
        self.assertIn("Mid X", text.splitlines()[0])
        parsed = parse_cpl_bytes(raw)
        self.assertEqual(parsed["encoding"], "utf-16-le")
        self.assertEqual(parsed["delimiter"], "\t")
        self.assertEqual(parsed["unit"], "mm")
        self.assertEqual(parsed["rowCount"], 3)
        self.assertEqual(parsed["duplicates"], [])
        self.assertEqual(parsed["malformed"], [])
        by_ref = {row["designator"]: row for row in parsed["placements"]}
        self.assertEqual(list(by_ref), ["J1", "R1", "R2"])
        self.assertEqual(by_ref["J1"]["midX"], 23.5)
        self.assertEqual(by_ref["J1"]["midY"], 12.0)
        self.assertNotEqual(by_ref["J1"]["midX"], 22.5)
        self.assertEqual(by_ref["J1"]["layer"], "TOP")
        self.assertEqual(by_ref["J1"]["rotation"], 180.0)
        self.assertEqual(by_ref["J1"]["footprint"], "USB-C_SMD-TYPE-C-31-M-12_1")
        self.assertEqual(by_ref["R1"]["rotation"], 90.0)
        self.assertEqual(by_ref["R1"]["comment"], "5.1kΩ")
        self.assertEqual(by_ref["R1"]["footprint"], "R0603")
        self.assertEqual(by_ref["R1"]["unit"], "mm")
        via_path = parse_cpl_file(BASIS_CPL)
        self.assertEqual(via_path["placements"][0]["designator"], "J1")

    def test_header_aliases_units_and_angle_normalization(self):
        raw = (
            "Designator,Ref X,Center-X(mm),Ref Y,Center-Y(mm),T/B,Rot\n"
            "R1,1.00,23.5,2.00,8.255,T,450\n"
            "J1,0,18,0,12,Bottom,-90\n"
        ).encode("utf-8")
        parsed = parse_cpl_bytes(raw)
        by_ref = {row["designator"]: row for row in parsed["placements"]}
        self.assertEqual(by_ref["R1"]["midX"], 23.5)
        self.assertEqual(by_ref["R1"]["midY"], 8.255)
        self.assertEqual(by_ref["R1"]["unit"], "mm")
        self.assertEqual(parsed["unit"], "mm")
        self.assertEqual(by_ref["R1"]["rotation"], 90.0)
        self.assertEqual(by_ref["R1"]["layer"], "TOP")
        self.assertEqual(by_ref["J1"]["rotation"], 270.0)
        self.assertEqual(by_ref["J1"]["layer"], "BOTTOM")

    def test_chinese_mil_tab_and_utf16be(self):
        text = "位号\t中心X\t中心Y\t图层\t旋转\nJ1\t925mil\t472mil\t顶层\t180\n"
        parsed = parse_cpl_bytes(b"\xfe\xff" + text.encode("utf-16-be"))
        self.assertEqual(parsed["encoding"], "utf-16-be")
        self.assertEqual(parsed["delimiter"], "\t")
        self.assertEqual(parsed["unit"], "mil")
        row = parsed["placements"][0]
        self.assertEqual(row["designator"], "J1")
        self.assertEqual(row["midX"], 925.0)
        self.assertEqual(row["layer"], "TOP")
        self.assertEqual(row["rotation"], 180.0)

    def test_utf8_sig_comma(self):
        raw = "Designator,Mid X,Mid Y,Layer,Rotation\nR1,1,2,Top,0\n".encode("utf-8-sig")
        self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
        parsed = parse_cpl_bytes(raw)
        self.assertEqual(parsed["encoding"], "utf-8-sig")
        self.assertEqual(parsed["delimiter"], ",")
        self.assertEqual(parsed["placements"][0]["rotation"], 0.0)

    def test_rotation_fixture_records_duplicates_and_bad_coordinates(self):
        parsed = parse_cpl_file(DRIFT_CPL)
        self.assertEqual(parsed["duplicates"], ["R2"])
        self.assertTrue(any(item["designator"] == "R9" and "坐标不是数值" in item["reason"]
                            for item in parsed["malformed"]))
        by_ref = {row["designator"]: row for row in parsed["placements"]}
        self.assertEqual(by_ref["J1"]["layer"], "BOTTOM")
        self.assertEqual(by_ref["R1"]["rotation"], 180.0)

    def test_empty_missing_columns_and_bad_encoding_raise(self):
        with self.assertRaises(EvidenceError):
            parse_cpl_bytes(b"")
        with self.assertRaises(EvidenceError):
            parse_cpl_bytes(b"\xff\xfe")
        with self.assertRaises(EvidenceError):
            parse_cpl_bytes("Designator,Footprint\nR1,R0603\n".encode("utf-8"))
        with self.assertRaises(EvidenceError):
            parse_cpl_bytes("只有一行没有分隔符\n".encode("utf-8"))
        with self.assertRaises(EvidenceError):
            parse_cpl_file(PACK / "missing-coordinate-file.csv")


class GateTests(unittest.TestCase):
    def test_basis_utf16_passes_with_full_score(self):
        report = check_production_pack(load_evidence("basis.json"), BASIS_CPL)
        self.assertEqual(report["schema"], "pcb-doctor/report/v2")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["healthScore"], 100)
        self.assertEqual(report["project"], "PCB Doctor USB-C CC Assembly Fixture.eprj3")
        self.assertEqual(report["schematic"], "Schematic1")
        self.assertEqual(report["variant"], "Basis")
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["summary"]["unknown"], 0)
        self.assertEqual(report["repairPlan"]["applicable"], False)
        self.assertEqual(report["repairPlan"]["actions"], [])
        self.assertEqual(report["cplSummary"]["encoding"], "utf-16-le")
        self.assertEqual(report["cplSummary"]["delimiter"], "tab")
        self.assertEqual(report["cplSummary"]["rowCount"], 3)
        self.assertEqual(report["cplSummary"]["unit"], "mm")
        self.assertTrue(str(report["cplSummary"]["file"]).endswith("usbc-basis-utf16.csv"))
        for rule in ("R-CPL-INTEGRITY", "R-CPL-DNP", "R-CPL-SYNC"):
            self.assertTrue(checks(report, rule, "pass"))
            self.assertFalse(checks(report, rule, "fail"))
        matched = check_production_pack(
            load_evidence("basis.json"), BASIS_CPL,
            pcb_data={
                "J1": {"angle": 180, "layerType": "TOP"},
                "R1": {"angle": 90, "layerType": "TOP"},
                "R2": {"angle": 90.5, "layerType": "TOP"},
            },
        )
        self.assertEqual((matched["status"], matched["healthScore"]), ("pass", 100))
        self.assertTrue(checks(matched, "R-CPL-PLACEMENT", "pass"))

    def test_dnp_leak_is_critical(self):
        report = check_production_pack(load_evidence("r2-dnp.json"), LEAKED_CPL)
        self.assertEqual(report["status"], "fail")
        self.assertLess(report["healthScore"], 100)
        leaked = checks(report, "R-CPL-DNP", "fail")
        self.assertEqual(len(leaked), 1)
        finding = leaked[0]
        self.assertEqual(finding["severity"], "critical")
        self.assertEqual(finding["category"], "production-pack")
        self.assertEqual(finding["target"]["designator"], "R2")
        self.assertIn("R2", finding["message"])
        self.assertIn("误贴", finding["message"])
        self.assertIn(4, finding["evidence"]["lines"])
        occurrence = finding["evidence"]["occurrences"][0]
        self.assertEqual(occurrence["line"], 4)
        self.assertEqual(occurrence["layer"], "TOP")
        self.assertEqual(occurrence["midX"], 10.16)
        self.assertEqual(occurrence["midY"], 15.24)
        ghosts = checks(report, "R-CPL-SYNC", "fail")
        self.assertTrue(any(item["target"].get("designator") == "R2" for item in ghosts))

    def test_pcb_evidence_distinguishes_zero_pad_mark_from_ghost(self):
        evidence = load_evidence("basis.json")
        placements = {
            "J1": {"angle": 180, "layerType": "TOP"},
            "R1": {"angle": 90, "layerType": "TOP"},
            "R2": {"angle": 90, "layerType": "TOP"},
        }
        mark = {"angle": 0, "layerType": "BOTTOM", "padCount": 0, "pads": {}, "uniqueId": ""}
        with tempfile.TemporaryDirectory() as directory:
            path = write_cpl(directory, "mark.csv", ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"], [
                ["J1", "23.5mm", "12mm", "Top", "180"],
                ["R1", "10.16mm", "8.255mm", "Top", "90"],
                ["R2", "10.16mm", "15.24mm", "Top", "90"],
                ["U6", "1mm", "2mm", "Bottom", "0"],
            ])
            for extra in (mark, dict(mark, padCount=1), dict(mark, pads={"1": []}), dict(mark, uniqueId="gge99"), None):
                with self.subTest(extra=extra):
                    components = dict(placements)
                    if extra is not None:
                        components["U6"] = extra
                    report = check_production_pack(evidence, path, pcb_data={"components": components})
                    item, = [c for c in checks(report, "R-CPL-SYNC") if c["target"].get("designator") == "U6"]
                    verdict = (item["id"], item["status"], item["severity"])
                    if extra is mark:
                        self.assertEqual(verdict, ("CPL-PROCESS-MARK-U6", "pass", "info"))
                        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
                    else:
                        self.assertEqual(verdict, ("CPL-SYNC-GHOST-U6", "fail", "critical"))

    def test_removed_dnp_part_still_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_cpl(
                directory, "dnp-clean.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.500mm", "12.000mm", "Top", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "10.160mm", "8.255mm", "Top", "90", "R0603"],
                ],
            )
            report = check_production_pack(load_evidence("r2-dnp.json"), path)
        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
        self.assertTrue(checks(report, "R-CPL-DNP", "pass"))

    def test_missing_r1_fails_sync(self):
        report = check_production_pack(load_evidence("basis.json"), MISSING_CPL)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["healthScore"], 75)
        missing = checks(report, "R-CPL-SYNC", "fail")
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0]["severity"], "critical")
        self.assertEqual(missing[0]["target"]["designator"], "R1")
        self.assertIn("R1", missing[0]["message"])
        self.assertFalse(checks(report, "R-CPL-DNP", "fail"))

    def test_rotation_and_layer_flip_are_blocked(self):
        report = check_production_pack(
            load_evidence("basis.json"), DRIFT_CPL,
            pcb_data={
                "J1": {"angle": 180, "layerType": "TOP"},
                "R1": {"angle": 90, "layerType": "TOP"},
                "R2": {"angle": 90, "layerType": "TOP"},
            },
        )
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["healthScore"], 0)
        placement = checks(report, "R-CPL-PLACEMENT", "fail")
        by_ref = {item["target"]["designator"]: item for item in placement}
        self.assertIn("90", by_ref["R1"]["message"])
        self.assertIn("旋转", by_ref["R1"]["message"])
        self.assertEqual(by_ref["R1"]["evidence"]["cplRotation"], 180.0)
        self.assertEqual(by_ref["R1"]["evidence"]["pcbRotation"], 90.0)
        self.assertIn("翻转", by_ref["J1"]["message"])
        self.assertEqual(by_ref["J1"]["evidence"]["cplLayer"], "BOTTOM")
        self.assertEqual(by_ref["J1"]["evidence"]["pcbLayer"], "TOP")
        self.assertNotIn("R2", by_ref)
        integrity = checks(report, "R-CPL-INTEGRITY", "fail")
        self.assertTrue(integrity)
        self.assertIn("R2", integrity[0]["message"])
        self.assertIn("坐标不是数值", integrity[0]["message"])

    def test_angle_tolerance_boundary(self):
        evidence = load_evidence("basis.json")
        inside = check_production_pack(
            evidence, BASIS_CPL,
            pcb_data={
                "J1": {"angle": 180, "layerType": "TOP"},
                "R1": {"angle": 90.5, "layerType": "TOP"},
                "R2": {"angle": 359.6, "layerType": "TOP"},
            },
        )
        # R2 in the fixture is 90°, which is far from 359.6°. Use a dedicated file for wrap.
        self.assertEqual(checks(inside, "R-CPL-PLACEMENT", "fail")[0]["target"]["designator"], "R2")
        with tempfile.TemporaryDirectory() as directory:
            path = write_cpl(
                directory, "wrap.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.5mm", "12mm", "T", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "10.16mm", "8.255mm", "T", "90.5", "R0603"],
                    ["R2", "10.16mm", "15.24mm", "T", "359.6", "R0603"],
                ],
            )
            passed = check_production_pack(
                evidence, path,
                pcb_data={
                    "J1": {"angle": "180deg", "layerType": "TOP"},
                    "R1": {"angle": 90, "layerType": "Top"},
                    "R2": {"angle": 0, "layerType": "T"},
                },
            )
            drifted = check_production_pack(
                evidence, path,
                pcb_data={
                    "J1": {"angle": 180, "layerType": "TOP"},
                    "R1": {"angle": 90, "layerType": "TOP"},
                    "R2": {"angle": 359.0, "layerType": "TOP"},
                },
            )
        self.assertEqual((passed["status"], passed["healthScore"]), ("pass", 100))
        self.assertEqual(drifted["status"], "fail")
        drift = checks(drifted, "R-CPL-PLACEMENT", "fail")
        self.assertEqual([item["target"]["designator"] for item in drift], ["R2"])
        self.assertGreater(drift[0]["evidence"]["delta"], 0.5)

    def test_duplicate_illegal_empty_and_impersonated_bom_do_not_pass(self):
        evidence = load_evidence("basis.json")
        with tempfile.TemporaryDirectory() as directory:
            duplicate = write_cpl(
                directory, "duplicate.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.5mm", "12mm", "Top", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "10.16mm", "8.255mm", "Top", "90", "R0603"],
                    ["R1", "11mm", "8.255mm", "Top", "90", "R0603"],
                    ["R2", "10.16mm", "15.24mm", "Top", "90", "R0603"],
                ],
            )
            illegal = write_cpl(
                directory, "illegal.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.5mm", "12mm", "Top", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "bad", "8.255mm", "Inner", "spin", "R0603"],
                    ["R2", "10.16mm", "15.24mm", "Top", "90", "R0603"],
                ],
            )
            empty = Path(directory) / "empty.csv"
            empty.write_bytes(b"")
            duplicate_report = check_production_pack(evidence, duplicate)
            illegal_report = check_production_pack(evidence, illegal)
            empty_report = check_production_pack(evidence, empty)
        self.assertEqual(duplicate_report["status"], "fail")
        self.assertIn("R1", checks(duplicate_report, "R-CPL-INTEGRITY", "fail")[0]["message"])
        self.assertEqual(duplicate_report["healthScore"], 75)
        self.assertEqual(illegal_report["status"], "fail")
        illegal_message = checks(illegal_report, "R-CPL-INTEGRITY", "fail")[0]["message"]
        self.assertIn("坐标不是数值", illegal_message)
        self.assertIn("旋转角非法", illegal_message)
        self.assertIn("图层非法", illegal_message)
        self.assertNotEqual(empty_report["status"], "pass")
        self.assertEqual(empty_report["status"], "unknown")
        self.assertLess(empty_report["healthScore"], 100)

        impersonated = copy.deepcopy(load_evidence("r2-dnp.json"))
        impersonated["effectiveBom"] = impersonated["basisBom"]
        impersonated_report = check_production_pack(impersonated, BASIS_CPL)
        self.assertEqual(impersonated_report["status"], "unknown")
        self.assertTrue(checks(impersonated_report, "R-CPL-INTEGRITY", "unknown"))
        self.assertNotEqual(impersonated_report["status"], "pass")

        bogus = check_production_pack("No.\tQuantity\tDesignator\n", BASIS_CPL)
        self.assertEqual(bogus["status"], "unknown")
        self.assertNotEqual(bogus["healthScore"], 100)

    def test_footprint_mismatch_is_warning(self):
        with tempfile.TemporaryDirectory() as directory:
            path = write_cpl(
                directory, "footprint.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.5mm", "12mm", "Top", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "10.16mm", "8.255mm", "Top", "90", "R0402"],
                    ["R2", "10.16mm", "15.24mm", "Top", "90", "R0603"],
                ],
            )
            report = check_production_pack(load_evidence("basis.json"), path)
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["healthScore"], 90)
        warning = checks(report, "R-CPL-SYNC", "fail")
        self.assertEqual(len(warning), 1)
        self.assertEqual(warning[0]["severity"], "warning")
        self.assertEqual(warning[0]["target"]["designator"], "R1")
        self.assertEqual(report["summary"]["warnings"], 1)
        self.assertEqual(report["summary"]["criticalFailures"], 0)

    def test_netlist_required_ref_missing_from_bom_and_cpl_is_blocked(self):
        evidence = copy.deepcopy(load_evidence("basis.json"))
        # Remove R2 from both BOMs AND use a CPL without R2 (while R2 stays in netlist with Convert to PCB=yes, Add into BOM=yes)
        for key in ("basisBom", "effectiveBom"):
            evidence[key] = evidence[key].replace("2\t2\t5.1kΩ\tR1,R2\t", "2\t1\t5.1kΩ\tR1\t")
        with tempfile.TemporaryDirectory() as directory:
            cpl = write_cpl(
                directory, "no-r2.csv",
                ["Designator", "Mid X", "Mid Y", "Layer", "Rotation", "Footprint"],
                [
                    ["J1", "23.5mm", "12mm", "Top", "180", "USB-C_SMD-TYPE-C-31-M-12_1"],
                    ["R1", "10.16mm", "8.255mm", "Top", "90", "R0603"],
                ],
            )
            report = check_production_pack(evidence, cpl)
        self.assertEqual(report["status"], "fail")
        self.assertTrue(any(c["id"] == "CPL-SYNC-NETLIST-MISSING-R2" for c in report["checks"]))

    def test_full_pcb_payload_missing_ref_duplicate_header_unclosed_quote_and_bom_only(self):
        evidence = load_evidence("basis.json")
        # Full inspect_project_pcb payload with only R1 -> missing J1 & R2 must fail!
        partial_pcb = {"pcbFile": "PCB1.epcb2", "duplicateDesignators": [], "components": {"R1": {"angle": 90, "layerType": "TOP"}}}
        partial_report = check_production_pack(evidence, BASIS_CPL, pcb_data=partial_pcb)
        self.assertEqual(partial_report["status"], "fail")
        missing_ids = {c["id"] for c in partial_report["checks"] if c["ruleId"] == "R-CPL-PLACEMENT" and c["status"] == "fail"}
        self.assertEqual(missing_ids, {"CPL-PLACE-MISSING-J1", "CPL-PLACE-MISSING-R2"})

        # Duplicate Layer header & unclosed quote must be rejected
        with tempfile.TemporaryDirectory() as directory:
            dup_col = Path(directory) / "dup-col.csv"
            dup_col.write_text("Designator,Mid X,Mid Y,Layer,Layer,Rotation\nJ1,1mm,2mm,Top,Bottom,0\n", encoding="utf-8")
            self.assertEqual(check_production_pack(evidence, dup_col)["status"], "unknown")
            unclosed = Path(directory) / "unclosed.csv"
            unclosed.write_text('Designator,Mid X,Mid Y,Layer,Rotation\n"J1,1mm,2mm,Top,0\n', encoding="utf-8")
            self.assertEqual(check_production_pack(evidence, unclosed)["status"], "unknown")

        # BOM-only string must return unknown cleanly (no IndexError)
        bom_only = copy.deepcopy(evidence)
        bom_only["effectiveBom"] = "\ufeff"
        self.assertEqual(check_production_pack(bom_only, BASIS_CPL)["status"], "unknown")


class ReportRenderTests(unittest.TestCase):
    def test_reports_render_to_html(self):
        passed = check_production_pack(load_evidence("basis.json"), BASIS_CPL)
        failed = check_production_pack(load_evidence("r2-dnp.json"), LEAKED_CPL)
        for report in (passed, failed):
            json.dumps(report, ensure_ascii=False)
            page = render_html_report(report)
            self.assertTrue(page.startswith("<!DOCTYPE html>"))
            self.assertIn("</html>", page)
            self.assertIn("pcb-doctor/report/v2", page)
            self.assertIn("production-pack", page)
            parser = _Balance()
            parser.feed(page)
            parser.close()
            self.assertEqual(parser.errors, [])
        self.assertIn("R-CPL-DNP", render_html_report(failed))
        self.assertIn("R2", render_html_report(failed))


if __name__ == "__main__":
    unittest.main()

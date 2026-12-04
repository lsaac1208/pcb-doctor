import copy
import unittest
from pathlib import Path

from pcb_doctor.pack_check import parse_cpl_bytes
from pcb_doctor.placement_compare import compare_placement_centers


def cpl(*rows, axes="Mid X(mm),Mid Y(mm)"):
    return parse_cpl_bytes((f"Designator,{axes},Layer,Rotation\n" +
                            "".join(row + ",Top,0\n" for row in rows)).encode())


class PlacementCompareTests(unittest.TestCase):
    def test_fixture_single_shift_with_physical_line_numbers(self):
        path = Path(__file__).resolve().parents[1] / "examples/pack-cpl/usbc-basis-utf16.csv"
        lines = path.read_text(encoding="utf-16").splitlines()
        reference = parse_cpl_bytes(path.read_bytes())
        self.assertEqual(compare_placement_centers(reference, reference)["status"], "pass")
        # Move all three X columns of R2 and reorder the shipment rows.
        moved = lines[3].replace("10.160mm", "30.160mm").replace("9.160mm", "29.160mm")
        actual = parse_cpl_bytes("\n".join([lines[0], moved, *lines[1:3]]).encode("utf-16"))
        snapshot = copy.deepcopy(actual)
        report = compare_placement_centers(actual, reference)
        self.assertEqual(actual, snapshot)
        self.assertEqual(report["status"], "fail")
        finding, = report["checks"]
        self.assertEqual(set(finding), {"id", "ruleId", "category", "title", "severity", "status",
                                        "target", "message", "evidence", "standardRef", "fixable", "fixHint"})
        self.assertFalse(finding["fixable"])
        self.assertEqual(finding["target"], {"designator": "R2"})
        self.assertEqual(finding["evidence"], {
            "designator": "R2", "actualLine": 2, "referenceLine": 4,
            "actualMm": [30.16, 15.24], "referenceMm": [10.16, 15.24], "deltaMm": [20, 0],
        })

    def test_units_are_local_to_each_coordinate_and_row(self):
        actual = cpl("R1,1000mil,-500mil", "R2,1in,2inch", axes="Mid X,Mid Y")
        reference = cpl("R2,25.4,50.8", "R1,25.4,-12.7")
        self.assertEqual(compare_placement_centers(actual, reference)["status"], "pass")

    def test_rounding_boundary_per_axis(self):
        reference = cpl("R1,10,10")
        for delta_y, status in (("9.999", "pass"), ("9.998999", "fail")):
            with self.subTest(delta_y=delta_y):
                report = compare_placement_centers(cpl(f"R1,10.001,{delta_y}"), reference)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["toleranceMm"], 0.001)

    def test_three_uniform_shifts_are_one_unknown(self):
        reference = cpl("R1,0,0", "R2,1,5", "J1,-1,2")
        actual = cpl("R1,20,-1", "J1,19,1", "R2,21.0005,4")
        report = compare_placement_centers(actual, reference)
        self.assertEqual(report["status"], "unknown")
        finding, = report["checks"]
        self.assertIn("原点", finding["message"])
        self.assertEqual(len(finding["evidence"]["changes"]), 3)

    def test_nonuniform_shifts_list_individual_coordinates(self):
        actual = cpl("R1,20,0", "R2,-20,0", "R3,0,20")
        report = compare_placement_centers(actual, cpl("R1,0,0", "R2,0,0", "R3,0,0"))
        self.assertEqual(report["status"], "fail")
        self.assertEqual([f["target"]["designator"] for f in report["checks"]], ["R1", "R2", "R3"])

    def test_common_convention_is_one_unresolved_finding(self):
        ref = cpl("R1,1,2", "R2,-3,4", "C1,9,7")
        for actual, baseline in (
                (cpl("R1,8,2", "R2,4,4"), cpl("R1,1,2", "R2,-3,4")),
                (cpl("R1,1,-2", "R2,-3,-4", "C1,9,-7"), ref),
                (cpl("R1,2,1", "R2,4,-3", "C1,7,9"), ref),
                (cpl("R1,1,2", "R2,-3,4", "C1,9,7", axes="Mid X(mil),Mid Y(mil)"), ref)):
            report = compare_placement_centers(actual, baseline)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual([c["id"] for c in report["checks"]], ["CPL-CENTER-FRAME"])

    def test_partial_coverage_and_disjoint_sets(self):
        actual = cpl("J1,0,0", "R7,-1,4")
        for reference, status, common, extra in [
            (cpl("J1,0,0", "R8,1,4"), "pass", ["J1"], ["R7"]),
            (cpl("R8,1,4"), "unknown", [], ["J1", "R7"]),
        ]:
            with self.subTest(status=status):
                report = compare_placement_centers(actual, reference)
                self.assertEqual(report["status"], status)
                self.assertEqual(report["coverage"], {"known": True, "common": common,
                                 "extraInActual": extra, "missingFromActual": ["R8"]})

    def test_unusable_or_ambiguous_export_on_either_side(self):
        good = cpl("R1,0,0")
        for bad in [
            cpl("R1,0,0", "R1,0,0"),
            cpl("R1,0,0", "R2,nan,0"),
            cpl("R1,0,0", axes="Mid X,Mid Y"),
            cpl("R1,0mm,0", axes="Mid X,Mid Y"),
            cpl("R1,0,0", axes="Mid X,Mid Y(mm)"),
            cpl("R1,0,0mil"),
            cpl("R1,0mil,0mil"),
            cpl("R1,0mm,0mm", axes="Mid X(cm),Mid Y"),
            cpl("R1,0mm,0mm", axes="Mid X(mm)(mil),Mid Y"),
            cpl("R1,1e308in,0in", axes="Mid X,Mid Y"),
            cpl(),
        ]:
            with self.subTest(rows=bad["rows"], headers=bad["headers"]):
                for left, right in ((bad, good), (good, bad)):
                    self.assertEqual(compare_placement_centers(left, right)["status"], "unknown")

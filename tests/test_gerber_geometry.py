"""Native board and drill geometry controls independent of the original project files."""
from itertools import permutations
from pathlib import Path
import unittest
import zipfile

from pcb_doctor import EvidenceError
from pcb_doctor.gerber_geometry import _compare, _drawn_edges, compare_outline, compare_plated, parse_gerber
from pcb_doctor.pcb_sync import inspect_project_pcb
from pcb_doctor.preorder import check_gerber_archive


DEMO = Path(__file__).resolve().parents[1] / "examples/demo-board"
HEADER = b"""G04 Layer: BoardOutlineLayer*
G04 EasyEDA Pro v4.1.105*
G04 Scale: 100 percent, Rotated: No, Reflected: No*
%FSLAX45Y45*%
%MOMM*%
%ADD10C,0.254*%
G75*
G54D10*
"""
# A 100 mil square with 10 mil corner radii. Coordinates are in units of 0.00001 mm.
ROUND_RECT = b"""G01X0Y-228600D02*
G01X0Y-25400D01*
G02X25400Y0I25400J0D01*
G01X228600Y0D01*
G02X254000Y-25400I0J-25400D01*
G01X254000Y-228600D01*
G02X228600Y-254000I-25400J0D01*
G01X25400Y-254000D01*
G02X0Y-228600I0J25400D01*
"""
CUTOUT = b"""G01X50800Y-50800D02*
G01X50800Y-76200D01*
G01X76200Y-76200D01*
G01X76200Y-50800D01*
G01X50800Y-50800D01*
"""
PCB = {"outlinePaths": [["R", 0, 0, 100, 100, 0, 10], ["R", 20, -20, 10, 10, 0, 0]]}


def outline(data, pcb=PCB):
    return compare_outline([{"roles": {"outline"}, "data": HEADER + data + b"M02*\n"}], pcb)


class NativeGeometryTests(unittest.TestCase):
    def test_overlapping_tolerance_windows_need_reassignment_in_any_order(self):
        # First row is closer to A, but the second row can only use A.
        expected = [(0, 0, 1, 1), (0.0001, -0.001, 1, 1)]
        actual = [(0, 0, 1, 1), (0, 0.0008, 1, 1)]
        for left in permutations(expected):
            for right in permutations(actual):
                result = _compare(left, right)
                self.assertEqual((result["missing"], result["extra"]), (0, 0))
                reversed_edges = [r[2:] + r[:2] for r in right]
                self.assertEqual(_compare(left, reversed_edges, reversible=True)["missing"], 0)
                self.assertEqual(_compare(left, [actual[1]] * 2)["missing"], 1)

    def test_reversed_cutout_and_reordered_contours(self):
        verdict, _, proof = outline(CUTOUT + ROUND_RECT)
        self.assertEqual((verdict, proof["expected"], proof["actual"]), ("pass", 12, 12))
        for data in (ROUND_RECT, ROUND_RECT + CUTOUT * 2,
                     ROUND_RECT.replace(b"G02", b"G03", 1) + CUTOUT,
                     ROUND_RECT.replace(b"I25400", b"I26400") + CUTOUT):
            with self.subTest(draw=data):
                self.assertEqual(outline(data)[0], "fail")

    def test_zero_length_lines_do_not_add_edges_to_cutouts(self):
        repeated = CUTOUT.replace(b"D02*\n", b"D02*\nG01X50800Y-50800D01*\n")
        repeated += b"G01X50800Y-50800D01*\n"
        verdict, _, proof = outline(ROUND_RECT + repeated)
        self.assertEqual((verdict, proof["actual"], proof["extra"]), ("pass", 12, 0))

    def test_gerber_zero_radius_rejected_but_full_circles_preserved(self):
        for mode, direction in ((b"G02", -1), (b"G03", 1)):
            with self.subTest(mode=mode):
                start = HEADER + b"G01X0Y0D02*\n" + mode + b"X0Y0"
                with self.assertRaisesRegex(EvidenceError, "Gerber 板框圆弧参数无效"):
                    list(_drawn_edges(start + b"I0J0D01*\nM02*\n"))
                self.assertEqual(list(_drawn_edges(start + b"I25400J0D01*\nM02*\n")),
                                 [(0, 0, 0, 0, 0.254, 0, direction)])

    def test_clockwise_poly_arcs_match_rounded_rectangle(self):
        path = [0, -90, "L", 0, -90, 0, -10, "ARC", -90, 10, 0,
                "L", 90, 0, "ARC", -90, 100, -10,
                "L", 100, -90, "ARC", -90, 90, -100,
                "L", 10, -100, "ARC", -90, 0, -90]
        pcb = {"outlinePaths": [path]}
        verdict, _, proof = outline(ROUND_RECT, pcb)
        self.assertEqual((verdict, proof["expected"], proof["actual"]), ("pass", 8, 8))
        path[path.index("ARC") + 1] = 90
        self.assertEqual(outline(ROUND_RECT, pcb)[0], "fail")

    def test_counterclockwise_semicircle_and_grouped_arcs(self):
        start = b"G01X0Y0D02*\n"
        arc = b"G03X0Y0I-127000J0D01*\n"
        path = [0, 0, "L", 100, 0, "ARC", 180, 0, 0]
        drawing = start + b"G01X254000Y0D01*\n" + arc
        self.assertEqual(outline(drawing, {"outlinePaths": [path]})[0], "pass")
        self.assertEqual(outline(drawing.replace(b"G03", b"G02"), {"outlinePaths": [path]})[0], "fail")
        circle = [0, 0, "ARC", 180, 100, 0, 180, 0, 0]
        drawing = start + b"G03X254000Y0I127000J0D01*\n" + arc
        self.assertEqual(outline(drawing, {"outlinePaths": [circle]})[0], "pass")

    def test_major_arc_uses_center_on_opposite_side_of_chord(self):
        path = [0, 0, "ARC", 270, 10, 10, "L", 0, 0]
        drawing = b"G01X0Y0D02*\nG03X25400Y25400I25400J0D01*\nG01X0Y0D01*\n"
        self.assertEqual(outline(drawing, {"outlinePaths": [path]})[0], "pass")
        path[3] = 90
        self.assertEqual(outline(drawing, {"outlinePaths": [path]})[0], "fail")

    def test_invalid_poly_segments_raise_evidence_errors(self):
        for path in ([], [0, 0], [0, 0, 10, 0, 0, 0], [0, 0, "Q", 10, 0, 0, 0],
                     [0, 0, "L"], [0, 0, "L", 0, 0], [0, 0, "L", 1],
                     [0, 0, "L", 10, 0, 0, 0, "ARC"], [0, 0, "ARC", "L", 10, 0, 0, 0],
                     [0, 0, "ARC", 90, 10], [0, 0, "ARC", 90, 10, "L", 0, 0],
                     [0, 0, "ARC", 90, 0, 0], [0, 0, "L", 10, 0, "ARC", 90, 0, 0, 1]):
            with self.subTest(path=path), self.assertRaises(EvidenceError):
                outline(ROUND_RECT, {"outlinePaths": [path]})
        for sweep in (0, 360, -360, 450, None, True, float("nan"), float("inf")):
            path = [0, 0, "L", 10, 0, "ARC", sweep, 0, 0]
            with self.subTest(sweep=sweep), self.assertRaises(EvidenceError):
                outline(ROUND_RECT, {"outlinePaths": [path]})
        for segment in (["L", 10, 0], ["ARC", 90, 10, 0]):
            with self.subTest(segment=segment), self.assertRaisesRegex(EvidenceError, "PCB 多边形板框未闭合"):
                outline(ROUND_RECT, {"outlinePaths": [[0, 0, *segment]]})

    def test_non_native_coordinates_do_not_prove_a_match(self):
        for drawing in (b"", ROUND_RECT.splitlines()[1] + b"\n", ROUND_RECT + b"G91*\n",
                        ROUND_RECT + b"%MOIN*%\n", ROUND_RECT.replace(b"G02", b"G01", 1)):
            with self.subTest(draw=drawing), self.assertRaises(EvidenceError):
                outline(drawing)
        for path in (None, ["R", 0, 0, 100, 100, 45, 10], [0, 0, "L", 1, 2, 3, 4, 5, 6]):
            with self.subTest(path=path), self.assertRaises(EvidenceError):
                outline(ROUND_RECT, {"outlinePaths": [path]})

    def test_real_vias_match_and_duplicate_drill_hits_are_not_reused(self):
        with zipfile.ZipFile(DEMO / "gerber.zip") as raw:
            via_file = raw.read("Drill_PTH_Through_Via.DRL").replace(b"PTH_Through_Via", b"PTH_Through")
        pcb = inspect_project_pcb(next((DEMO / "project").glob("*.eprj3")))

        def verdict(payload):
            return compare_plated([{"roles": {"drill"}, "data": payload}], pcb, [])[0]

        self.assertEqual(verdict(via_file), "pass")
        self.assertEqual(verdict(via_file.replace(b"M30", b"X17.45103Y-12.1714\nM30")), "fail")
        for data in (via_file.replace(b"T01C", b"T02C"), via_file.replace(b"G90", b"G91"),
                     via_file.replace(b"METRIC", b"INCH"), via_file.replace(b"G05", b"G00")):
            with self.subTest(data=data), self.assertRaises(EvidenceError):
                verdict(data)
        pcb["vias"][0]["viaType"] = "BLIND"
        with self.assertRaises(EvidenceError):
            verdict(via_file)
        report = check_gerber_archive(DEMO / "gerber.zip", pcb_data=pcb)
        self.assertEqual(report["status"], "unknown")
        self.assertEqual([c["id"] for c in report["checks"] if c["status"] != "pass"], ["GERBER-PTH"])

    def test_kicad_multiline_macro_and_region_without_aperture_pass_while_zero_area_fails(self):
        multiline = (b"%FSLAX46Y46*%\n%MOMM*%\n"
                     b"%AMRoundRect*\n0 RoundRect comment*\n4,1,4,-1,-1,1,-1,1,1,-1,1,-1,-1,0*\n%\n"
                     b"%ADD10RoundRect*%\nD10*\nX0Y0D03*\nM02*\n")
        self.assertEqual(parse_gerber(multiline, collect_flashes=True, require_flash=True), {(0, 0)})

        region_first = (b"%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.2*%\n"
                        b"G36*\nX0Y0D02*\nX1000Y0D01*\nX1000Y1000D01*\nG37*\nM02*\n")
        self.assertEqual(parse_gerber(region_first), set())

        # Zero-area macro and full-hole circular apertures cannot be flashed.
        for bad in (b"%FSLAX46Y46*%\n%MOMM*%\n%AMZ*1,1,0,0,0*%\n%ADD10Z*%\nD10*\nX0Y0D03*\nM02*\n",
                    b"%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.2X0.2*%\nD10*\nX0Y0D03*\nM02*\n"):
            with self.subTest(bad=bad), self.assertRaises(EvidenceError):
                parse_gerber(bad, collect_flashes=True, require_flash=True)

        # Verify demo-board paste and document layers parse cleanly with region outlines before D10.
        with zipfile.ZipFile(DEMO / "gerber.zip") as raw:
            for layer_name in ("Gerber_TopPasteMaskLayer.GTP", "Gerber_DocumentLayer.GDL"):
                self.assertEqual(parse_gerber(raw.read(layer_name)), set())

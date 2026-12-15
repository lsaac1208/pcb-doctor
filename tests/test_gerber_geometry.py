"""Native board and drill geometry controls independent of the original project files."""
from itertools import permutations
import math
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

    def test_rounded_slot_subgrid_mil_rounding_collapses_matching_gerber(self):
        # 0.8 mm wide vertical slot with R0.4 mm and 1.4 mm horizontal slot with R0.7 mm
        slot_08 = ["R", 3228.3465, -1732.2835, 31.4961, 255.9055, 0, 15.748]
        gko_08 = (b"G01X8200000Y-5010000D02*\nG01X8200000Y-4440000D01*\n"
                  b"G02X8240000Y-4400000I40000J0D01*\nG01X8240000Y-4400000D01*\n"
                  b"G02X8280000Y-4440000I0J-40000D01*\nG01X8280000Y-5010000D01*\n"
                  b"G02X8240000Y-5050000I-40000J0D01*\nG01X8240000Y-5050000D01*\n"
                  b"G02X8200000Y-5010000I0J40000D01*\n")
        verdict, _, proof = outline(gko_08, {"outlinePaths": [slot_08]})
        self.assertEqual((verdict, proof["expected"], proof["actual"], proof["missing"], proof["extra"]),
                         ("pass", 6, 6, 0, 0))
        slot_14 = ["R", 0, 0, 100, 55.1181, 0, 27.5591]
        gko_14 = (b"G01X0Y-70000D02*\nG01X0Y-70000D01*\n"
                  b"G02X70000Y0I70000J0D01*\nG01X184000Y0D01*\n"
                  b"G02X254000Y-70000I0J-70000D01*\nG01X254000Y-70000D01*\n"
                  b"G02X184000Y-140000I-70000J0D01*\nG01X70000Y-140000D01*\n"
                  b"G02X0Y-70000I0J70000D01*\n")
        verdict14, _, proof14 = outline(gko_14, {"outlinePaths": [slot_14]})
        self.assertEqual((verdict14, proof14["expected"], proof14["actual"]), ("pass", 6, 6))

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

    def test_nearly_full_arc_cannot_match_tiny_sweep_with_close_endpoints(self):
        theta_small = math.radians(0.002)
        end_small = (1000.0 * math.cos(theta_small), 1000.0 * math.sin(theta_small))
        # Both arcs share near-identical endpoints within 1 um, yet opposite midpoints (r = 25.4 mm).
        small_gerber = (
            b"G01X2540000Y0D02*\n"
            b"G03X2540000Y89I-2540000J0D01*\n"
            b"G01X2540000Y0D01*\n"
        )
        full_pcb = [1000.0, 0.0, "ARC", 359.998, end_small[0], -end_small[1], "L", 1000.0, 0.0]
        self.assertEqual(outline(small_gerber, {"outlinePaths": [full_pcb]})[0], "fail")

    def test_micro_rectangle_and_empty_contour_reject_false_zero_edge_pass(self):
        micro_pcb = {"outlinePaths": [["R", 0, 0, 0.008, 0.008, 0, 0]]}
        zero_draw = b"G01X0Y0D02*\nG01X0Y0D01*\n"
        with self.assertRaises(EvidenceError):
            outline(zero_draw, micro_pcb)
        with self.assertRaises(EvidenceError):
            outline(zero_draw, {"outlinePaths": [["R", 0, 0, 100, 100, 0, 0]]})

    def test_straddling_slot_seam_and_zero_area_folded_polygon(self):
        # Seam endpoints at 0.400004 mm vs 0.400006 mm straddle 0.400005 -> Gerber emits 8 edges, preserved!
        width_mil = 0.80001 / 0.0254  # 31.496456...
        r_mil = 0.399999 / 0.0254
        slot_straddle = ["R", 0.000005 / 0.0254, 0, width_mil, 100, 0, r_mil]
        # Build matching 8-edge Gerber with explicit 1-tick seams at 40000 -> 40001:
        gko_straddle = (
            b"G01X0Y-214000D02*\nG01X0Y-40000D01*\n"
            b"G02X40000Y0I40000J0D01*\nG01X40001Y0D01*\n"
            b"G02X80001Y-40000I0J-40000D01*\nG01X80001Y-214000D01*\n"
            b"G02X40001Y-254000I-40000J0D01*\nG01X40000Y-254000D01*\n"
            b"G02X0Y-214000I0J40000D01*\n"
        )
        verdict, _, proof = outline(gko_straddle, {"outlinePaths": [slot_straddle]})
        self.assertEqual((verdict, proof["expected"], proof["actual"]), ("pass", 8, 8))

        # Zero-area folded line traced out and back must be rejected.
        folded = [0, 0, "L", 100, 0, 0, 0]
        folded_gko = b"G01X0Y0D02*\nG01X254000Y0D01*\nG01X0Y0D01*\n"
        with self.assertRaisesRegex(EvidenceError, "面积为零"):
            outline(folded_gko, {"outlinePaths": [folded]})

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

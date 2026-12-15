"""Adversarial probe and native copper edits using the same board as the release gate."""
import json
from pathlib import Path
import unittest
import zipfile

from pcb_doctor import EvidenceError
from pcb_doctor.gerber_binding import _copper, _flashes, probe_checks
from pcb_doctor.pcb_sync import _pad_centers, inspect_project_pcb
from pcb_doctor.preorder import _ROLE_ORDER, _classify, _role_check


DEMO = Path(__file__).resolve().parents[1] / "examples/demo-board"
TOP = "Gerber_TopLayer.GTL"
BOTTOM = "Gerber_BottomLayer.GBL"
PROBE = "FlyingProbeTesting.json"


class GerberBindingTests(unittest.TestCase):
    def setUp(self):
        self.pcb = inspect_project_pcb(next((DEMO / "project").glob("*.eprj3")))
        with zipfile.ZipFile(DEMO / "gerber.zip") as archive:
            self.files = {name: archive.read(name) for name in archive.namelist()}
        self.probe = json.loads(self.files[PROBE])

    def checks(self):
        self.files[PROBE] = json.dumps(self.probe).encode()
        return probe_checks([{"roles": _classify(name), "data": data}
                             for name, data in self.files.items()], self.pcb)

    def test_all_demo_centers_match_native_coordinates(self):
        self.assertEqual(self.probe["lengthUnit"], "mil")
        names = set()
        for _, name, x, y, *_ in self.probe["pins"]["rows"]:
            ref, number = name.split("_")
            pad, = self.pcb["components"][ref]["padCenters"][number]
            self.assertAlmostEqual(pad["x"], x * 0.0254)
            self.assertAlmostEqual(pad["y"], y * 0.0254)
            names.add(name)
        self.assertEqual(len(names), 46)
        self.assertEqual(self.checks()["GERBER-PADS"][2]["compared"], 55)

    def test_bottom_rotation_and_layer_swap_bind_probe_and_copper(self):
        definitions = {
            "p1": {"num": 1, "centerX": 10, "centerY": 5, "layerId": 1},
            "p2": {"num": 2, "centerX": -7, "centerY": 3, "layerId": 2},
        }
        component = self.pcb["components"]["C1"]
        component.update(layerType="BOTTOM", layerId=2)
        placement = self.probe["components"]["rows"][0]
        first, second = self.probe["pins"]["rows"][:2]
        self.assertEqual((placement[1], first[1], second[1]), ("C1", "C1_1", "C1_2"))
        top, bottom = self.files[TOP], self.files[BOTTOM]

        def flash(data, x, y):
            # 1 mil is 2540 file units in the demo's 4.5 mm format.
            return data.replace(b"M02*", f"G01X{x * 2540}Y{y * 2540}D03*\nM02*".encode())

        for angle, bot_xy, top_xy in (
            (0, (730, -325), (713, -323)),
            (90, (725, -310), (723, -327)),
            (180, (710, -315), (727, -317)),
            (270, (715, -330), (717, -313)),
        ):
            with self.subTest(angle=angle):
                component["angle"] = angle
                component["padCenters"] = _pad_centers(definitions, [], component, component["layerType"])
                placement[2], placement[5] = "B", angle
                first[2:5] = [*bot_xy, "B"]
                second[2:5] = [*top_xy, "T"]
                self.files[BOTTOM] = flash(bottom, *bot_xy)
                self.files[TOP] = flash(top, *top_xy)
                checks = self.checks()
                self.assertEqual(checks["GERBER-BOARD"][0], "pass")
                self.assertEqual(checks["GERBER-PADS"][0], "pass")

                self.files[BOTTOM] = bottom
                self.assertEqual(self.checks()["GERBER-PADS"][2]["missing"], 1)
                # Even matching probe and copper on the original sides must fail.
                first[4], second[4] = "T", "B"
                self.files[TOP] = flash(top, *bot_xy)
                self.files[BOTTOM] = flash(bottom, *top_xy)
                checks = self.checks()
                self.assertEqual(checks["GERBER-BOARD"][0], "fail")
                self.assertEqual(checks["GERBER-PADS"][0], "fail")
                self.assertEqual(checks["GERBER-PADS"][2]["centerConflicts"], ["C1_1", "C1_2"])

    def test_probe_and_copper_cannot_move_together_to_a_decoy(self):
        pin = self.probe["pins"]["rows"][0]
        self.assertEqual(pin[1], "C1_1")
        pin[2] += 100
        self.files[TOP] = self.files[TOP].replace(b"M02*", b"G01X2082800Y-912800D03*M02*")
        checks = self.checks()
        self.assertEqual(checks["GERBER-BOARD"][0], "fail")
        self.assertEqual(checks["GERBER-PADS"][0], "fail")
        self.assertEqual(checks["GERBER-PADS"][2]["missing"], 0)
        self.assertEqual(checks["GERBER-PADS"][2]["centerConflicts"], ["C1_1"])

    def test_probe_tolerance_cannot_be_added_to_copper_tolerance(self):
        self.probe["pins"]["rows"][0][2] += 0.0008 / 0.0254
        self.files[TOP] = self.files[TOP].replace(b"X1828800Y-912800D03", b"X1828960Y-912800D03")
        checks = self.checks()
        self.assertEqual(checks["GERBER-BOARD"][0], "pass")
        self.assertEqual(checks["GERBER-PADS"][0], "fail")
        self.assertEqual(checks["GERBER-PADS"][2]["examples"][0]["pin"], "C1_1")

    def test_distinct_contacts_cannot_reuse_a_flash_even_if_repeated_in_file(self):
        data = self.files[TOP].replace(b"M02*", b"X1828800Y-912800D03*M02*")
        members = [{"roles": {"top-cu"}, "data": data}, {"roles": {"bot-cu"}, "data": self.files[BOTTOM]}]
        contacts = {"T": [("A", 18.288, -9.128), ("B", 18.2885, -9.128)], "B": []}
        status, _, details = _copper(({}, {}, contacts), members)
        self.assertEqual((status, details["missing"]), ("fail", 1))

    def test_inconsistent_network_at_same_contact_is_not_deduplicated(self):
        pin = self.probe["pins"]["rows"][0].copy()
        pin[6] = "GND"
        self.probe["pins"]["rows"].append(pin)
        self.assertNotEqual(self.checks()["GERBER-BOARD"][0], "pass")

    def test_both_native_outer_layers_require_flashes_without_probe_evidence(self):
        for name, role in ((TOP, "top-cu"), (BOTTOM, "bot-cu")):
            spec = next(s for s in _ROLE_ORDER if s[0] == role)
            member = {"name": name, "roles": {role}, "data": self.files[name].replace(b"D03*", b"D01*")}
            self.assertEqual(_role_check(spec, [member])["status"], "fail")

    def test_injected_commands_do_not_count_as_native_copper(self):
        data = self.files[BOTTOM]
        for command in (b"G91*", b"%LPC*%", b"%SRX2Y2I1J1*%", b"%LMX*%", b"%LR90*%",
                        b"%LS2*%", b"%MIA1B0*%", b"G99*", b"M02*", b"M00*"):
            with self.subTest(command=command):
                self.files[BOTTOM] = data.replace(b"G54D10*", command + b"G54D10*", 1)
                self.assertEqual(self.checks()["GERBER-PADS"][0], "unknown")
        for bad in (data.replace(b"M02*", b""), data + b"X1Y2D03*", data + b"D10*",
                    data.replace(b"G54D10*", b"", 1), data.replace(b"G54D10*", b"D99*", 1),
                    data.replace(b"D03*", b"D01*")):
            with self.assertRaises(EvidenceError):
                _flashes(bad)

    def test_missing_pad_centers_or_layer_ids_cannot_pass_probe_binding(self):
        c1_pad = dict(self.pcb["components"]["C1"]["padCenters"]["1"][0])
        # Dropping centerX/centerY cleanly blocks binding instead of letting decoy probe pass.
        pcb_no_xy = json.loads(json.dumps(self.pcb))
        pcb_no_xy["components"]["C1"]["padCenters"] = {}
        self.probe["pins"]["rows"][0][2] += 100
        self.files[TOP] = self.files[TOP].replace(b"M02*", b"G01X2082800Y-912800D03*M02*")
        no_xy = probe_checks([{"roles": _classify(name), "data": data}
                              for name, data in self.files.items()], pcb_no_xy)
        self.assertEqual(no_xy["GERBER-BOARD"][0], "unknown")

        # Dropping layerId cleanly blocks binding instead of letting cross-side flash pass.
        self.probe = json.loads(json.dumps(json.loads(zipfile.ZipFile(DEMO / "gerber.zip").read(PROBE))))
        self.probe["pins"]["rows"][0][3] = "B"
        pcb_no_layer = json.loads(json.dumps(self.pcb))
        pcb_no_layer["components"]["C1"]["padCenters"]["1"][0] = {**c1_pad, "layerId": None}
        self.files[BOTTOM] = zipfile.ZipFile(DEMO / "gerber.zip").read(BOTTOM).replace(
            b"M02*", b"G01X1828800Y-912800D03*M02*",
        )
        no_layer = probe_checks([{"roles": _classify(name), "data": data}
                                 for name, data in self.files.items()], pcb_no_layer)
        self.assertEqual(no_layer["GERBER-BOARD"][0], "unknown")

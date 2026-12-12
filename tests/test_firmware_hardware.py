"""Offline checks for Seeed XIAO nRF52840 Sense v1.1 hardware evidence."""

from decimal import Decimal
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pcb_doctor import EvidenceError, read_ohms
from pcb_doctor.firmware_check import MAX_INPUT_BYTES, check_firmware
from pcb_doctor.firmware_hardware import _PARTS, read_sense_hardware, read_sense_hardware_with_files


ROOT_UUID = "81b393ae-8f17-4e49-9787-e59079300a1e"
SHEET_UUID = "cd66e9aa-8aa3-4679-95d5-76caf43f3db7"
_REAL = Path(os.environ.get("PCB_DOCTOR_SENSE_DIR",
                            "/tmp/pcbdoc-sense-hw/Seeed-Studio-XIAO-nRF52840_V1.1_SCH & PCB_251222_01"))
_REAL_PCB = _REAL / "Seeed Studio XIAO nRF52840 v1.1.kicad_pcb"
_REAL_ROOT = _REAL / "Seeed Studio XIAO nRF52840 v1.1.kicad_sch"
_REAL_SHEET = _REAL / "02 XIAO Header & nRF52840.kicad_sch"
_GROUND = {"VSS", "VSS_PA", "VSS_PAD", "GND"}


def _sexpr(node):
    if isinstance(node, list):
        return "(" + " ".join(_sexpr(item) for item in node) + ")"
    if type(node) is int:
        return str(node)
    if isinstance(node, str):
        return '"' + node.replace("\\", "\\\\").replace('"', '\\"') + '"'
    raise TypeError(type(node))


def _flag(name, value):
    if value is None:
        return []
    return [[name, "yes" if value else "no"]]


def _base_model():
    parts = {}
    nets = {0: "", 1: "GND"}
    next_net = 2
    for ref, spec in _PARTS.items():
        pads = {}
        for number, function in spec["pads"].items():
            if function.split("@", 1)[0] in _GROUND:
                net, name = 1, "GND"
            else:
                net, name = next_net, f"N-{ref}-{number}"
                nets[net] = name
                next_net += 1
            pads[number] = {"function": function, "net": net, "name": name, "on_pcb": True}
        if spec["value"] is not None:
            value = spec["value"]
        else:
            value = "10k" if ref == "R14" else "4.7k"
        parts[ref] = {
            "uuid": spec["uuid"],
            "lib_id": spec["lib_id"],
            "value": value,
            "footprint": spec["footprint"],
            "in_bom": True,
            "on_board": True,
            "dnp": False,
            "attr": None,
            "pads": pads,
            "extras": [],
            "path_terminal": spec["uuid"],
            "instance_path": f"/{ROOT_UUID}/{SHEET_UUID}",
        }
    return {"parts": parts, "nets": nets, "extra_footprints": []}


def _libraries(model):
    libraries = {}
    for part in model["parts"].values():
        pins = {
            number: pad.get("sch_function", pad["function"])
            for number, pad in part["pads"].items()
        }
        current = libraries.get(part["lib_id"])
        if current is not None and current != pins:
            raise AssertionError("shared symbol pin maps diverged in the fixture")
        libraries[part["lib_id"]] = pins
    return libraries


def _emit_schematic(model):
    symbols = []
    for lib_id, pins in _libraries(model).items():
        body = ["symbol", lib_id + "_1_1"]
        for number, function in pins.items():
            body.append(["pin", "passive", "line", ["name", function], ["number", number]])
        symbols.append(["symbol", lib_id, body])
    placed = []
    for ref, part in model["parts"].items():
        node = ["symbol", ["lib_id", part["lib_id"]], ["uuid", part["uuid"]]]
        node.extend(_flag("in_bom", part["in_bom"]))
        node.extend(_flag("on_board", part["on_board"]))
        node.extend(_flag("dnp", part["dnp"]))
        node.extend([
            ["property", "Reference", ref],
            ["property", "Value", part["value"]],
            ["property", "Footprint", part["footprint"]],
        ])
        for number in part["pads"]:
            node.append(["pin", number, ["uuid", f"{part['uuid']}-{number}"]])
        node.append([
            "instances",
            ["project", "fixture", ["path", part["instance_path"], ["reference", ref], ["unit", 1]]],
        ])
        placed.append(node)
    tree = ["kicad_sch", ["version", 20250114], ["uuid", ROOT_UUID], ["lib_symbols", *symbols], *placed]
    return _sexpr(tree) + "\n"


def _pad_node(number, function, net, name, kind="smd", layers=None):
    node = ["pad", number, kind, "rect", ["layers", *(layers or ["F.Cu", "F.Mask"])]]
    if net is not None:
        node.append(["net", net, name])
    if function is not None:
        node.append(["pinfunction", function])
    return node


def _emit_board(model):
    nets = dict(model["nets"])
    footprints = []
    for ref, part in model["parts"].items():
        node = [
            "footprint", part.get("pcb_footprint", part["footprint"]),
            ["property", "Reference", ref],
            ["property", "Value", part.get("pcb_value", part["value"])],
            ["path", f"/{SHEET_UUID}/{part['path_terminal']}"],
        ]
        if part["attr"] is not None:
            node.append(["attr", *part["attr"]])
        for number, pad in part["pads"].items():
            if not pad.get("on_pcb", True):
                continue
            node.append(_pad_node(
                number,
                pad.get("pcb_function", pad["function"]),
                pad["net"],
                pad.get("pcb_net_name", pad["name"]),
            ))
        for extra in part["extras"]:
            node.append(_pad_node(
                extra["number"], extra.get("function"), extra.get("net", 1), extra.get("name", "GND"),
                extra.get("kind", "smd"), extra.get("layers"),
            ))
        footprints.append(node)
    for extra in model["extra_footprints"]:
        footprints.append([
            "footprint", extra.get("footprint", "Other:R"),
            ["property", "Reference", extra["ref"]],
            ["property", "Value", extra.get("value", "1k")],
            ["path", extra["path"]],
        ])
    body = ["kicad_pcb", ["version", 20241229]]
    for net_id, name in sorted(nets.items()):
        body.append(["net", net_id, name])
    body.extend(footprints)
    return _sexpr(body) + "\n"


def _emit_root(sheet_name):
    sheet = [
        "kicad_sch",
        ["version", 20250114],
        ["uuid", ROOT_UUID],
        ["sheet", ["uuid", SHEET_UUID], ["property", "Sheetname", "sense"], ["property", "Sheetfile", sheet_name]],
    ]
    return _sexpr(sheet) + "\n"


def _write(directory, mutate=None, follow_sheet=False):
    model = _base_model()
    if mutate:
        mutate(model)
    directory = Path(directory)
    sheet = directory / "sheet.kicad_sch"
    board = directory / "board.kicad_pcb"
    sheet.write_text(_emit_schematic(model), encoding="utf-8")
    board.write_text(_emit_board(model), encoding="utf-8")
    if not follow_sheet:
        return board, sheet
    root = directory / "root.kicad_sch"
    root.write_text(_emit_root(sheet.name), encoding="utf-8")
    return board, root


class FirmwareHardwareTests(unittest.TestCase):
    def read(self, mutate=None, follow_sheet=False):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        board, schematic = _write(scratch.name, mutate, follow_sheet)
        return read_sense_hardware(board, schematic)

    def assert_bad(self, mutate, pattern):
        with self.assertRaisesRegex(EvidenceError, pattern):
            self.read(mutate)

    def test_synthetic_parts_keep_separate_ground_pads(self):
        hardware = self.read()
        self.assertEqual(list(hardware), ["U1", "U3", "R14", "R15"])
        self.assertEqual(hardware["U1"]["value"], "NRF52840_QF")
        self.assertEqual(hardware["U3"]["value"], "LSM6DS3TR-C")
        self.assertTrue(hardware["U1"]["footprint"].endswith("AQFN50P700X700X85_HS-74N"))
        self.assertTrue(hardware["U3"]["footprint"].endswith("LGA14-0.5-2.5X3X0.86MM"))
        for ref, part in hardware.items():
            self.assertIs(part["fitted"], True)
            self.assertEqual(set(part["pads"]), set(_PARTS[ref]["pads"]))
            for number, pad in part["pads"].items():
                self.assertEqual(pad["function"], _PARTS[ref]["pads"][number])
                self.assertIs(type(pad["net"]), int)
                self.assertEqual(set(pad), {"function", "net", "name"})
        grounds = [hardware["U1"]["pads"][number] for number in ("B7", "F23", "G74")]
        self.assertEqual({pad["name"] for pad in grounds}, {"GND"})
        self.assertEqual(len({pad["net"] for pad in grounds}), 1)
        self.assertEqual(
            [pad["function"] for pad in grounds],
            ["VSS@B7", "VSS_PA@F23", "VSS_PAD"],
        )
        self.assertEqual(hardware["U3"]["pads"]["6"]["function"], "GND@1")
        self.assertEqual(hardware["U3"]["pads"]["7"]["function"], "GND@2")
        self.assertEqual(hardware["U3"]["pads"]["6"]["net"], hardware["U3"]["pads"]["7"]["net"])
        self.assertNotEqual(hardware["R14"]["pads"]["1"]["net"], hardware["R14"]["pads"]["2"]["net"])
        self.assertEqual(read_ohms(hardware["R14"]["value"]), Decimal("10000"))
        self.assertEqual(read_ohms(hardware["R15"]["value"]), Decimal("4700"))

    def test_root_sheet_reaches_the_same_parts(self):
        direct = self.read()
        via_root = self.read(follow_sheet=True)
        self.assertEqual(via_root, direct)

    def test_nested_sheet_paths_are_hashed_and_rechecked(self):
        with tempfile.TemporaryDirectory() as tmp:
            board, root = _write(tmp, follow_sheet=True)
            child = root.with_name("sheet.kicad_sch")
            middle = root.with_name("middle.kicad_sch")
            middle.write_text(_emit_root(child.name), encoding="utf-8")
            root.write_text(_emit_root(middle.name), encoding="utf-8")
            hardware, sheets = read_sense_hardware_with_files(board, root)
            self.assertEqual(hardware, read_sense_hardware(board, child))
            self.assertEqual(sheets, [root, middle, child])
            report = check_firmware(tmp, board, root)
            for sheet in (middle, child):
                self.assertEqual(report["files"][f"schematic:{sheet.name}"], {
                    "path": str(sheet), "sha256": hashlib.sha256(sheet.read_bytes()).hexdigest(),
                })

            def read_then_modify(*args, **kwargs):
                result = read_sense_hardware_with_files(*args, **kwargs)
                with child.open("ab") as stream:
                    stream.write(b"\n")
                return result

            with patch("pcb_doctor.firmware_hardware.read_sense_hardware_with_files", side_effect=read_then_modify):
                changed = check_firmware(tmp, board, root)
            self.assertEqual(changed["status"], "unknown")
            item, = changed["checks"]
            self.assertEqual(item["id"], "FW-INPUT-CHANGED")
            self.assertIn(f"schematic:{child.name}", item["message"])

            with child.open("wb") as stream:
                stream.truncate(MAX_INPUT_BYTES + 1)
            oversized = check_firmware(tmp, board, root)
            item = next(c for c in oversized["checks"] if c["id"] == "FW-EVIDENCE-HARDWARE")
            self.assertEqual((oversized["status"], item["status"]), ("unknown", "unknown"))
            self.assertIn(f"{child.name} 超过单文件大小上限", item["message"])

    def test_resistor_ohm_text_is_preserved(self):
        def mutate(model):
            model["parts"]["R15"]["value"] = "10kΩ"

        hardware = self.read(mutate)
        self.assertEqual(hardware["R15"]["value"], "10kΩ")
        self.assertEqual(read_ohms(hardware["R15"]["value"]), Decimal("10000"))

    def test_population_flags(self):
        def dnp(model):
            model["parts"]["R14"]["dnp"] = True
            model["parts"]["R14"]["attr"] = ["dnp"]

        hardware = self.read(dnp)
        self.assertIs(hardware["R14"]["fitted"], False)
        self.assertEqual(set(hardware["R14"]["pads"]), {"1", "2"})
        self.assertIs(hardware["U1"]["fitted"], True)

        def excluded(model):
            model["parts"]["R15"]["in_bom"] = False
            model["parts"]["R15"]["attr"] = ["exclude_from_bom"]

        self.assertIsNone(self.read(excluded)["R15"]["fitted"])

        def excluded_without_pcb_attr(model):
            model["parts"]["U3"]["in_bom"] = False

        self.assertIsNone(self.read(excluded_without_pcb_attr)["U3"]["fitted"])

    def test_value_dnp_does_not_mean_unfitted(self):
        def mutate(model):
            model["parts"]["R14"]["value"] = "DNP"

        hardware = self.read(mutate)
        self.assertEqual(hardware["R14"]["value"], "DNP")
        self.assertIs(hardware["R14"]["fitted"], True)
        self.assertIsNone(read_ohms(hardware["R14"]["value"]))

    def test_flag_conflicts_and_bad_paths(self):
        def dnp_conflict(model):
            model["parts"]["R14"]["attr"] = ["dnp"]

        self.assert_bad(dnp_conflict, "R14")

        def bom_conflict(model):
            model["parts"]["U1"]["attr"] = ["smd", "exclude_from_bom"]

        self.assert_bad(bom_conflict, "U1")

        def off_board(model):
            model["parts"]["U3"]["on_board"] = False

        self.assert_bad(off_board, "U3")

        def wrong_uuid(model):
            model["parts"]["U1"]["path_terminal"] = "00000000-0000-4000-8000-000000000000"

        self.assert_bad(wrong_uuid, "U1")

        def duplicate(model):
            model["extra_footprints"].append({
                "ref": "U1",
                "path": f"/{SHEET_UUID}/11111111-1111-4111-8111-111111111111",
            })

        self.assert_bad(duplicate, "U1")

    def test_swapped_functions_are_rejected(self):
        def agreed(model):
            pads = model["parts"]["U3"]["pads"]
            pads["13"]["function"], pads["14"]["function"] = pads["14"]["function"], pads["13"]["function"]

        self.assert_bad(agreed, "U3")

        def pcb_only(model):
            model["parts"]["U1"]["pads"]["B7"]["pcb_function"] = "VSS_PA@F23"
            model["parts"]["U1"]["pads"]["F23"]["pcb_function"] = "VSS@B7"

        self.assert_bad(pcb_only, "焊盘 B7")

    def test_nets_come_from_the_board_table(self):
        def mutate(model):
            pad = model["parts"]["R14"]["pads"]["2"]
            pad["net"] = 500
            pad["name"] = "INTERNAL_I2C_SCL"
            model["nets"][500] = "INTERNAL_I2C_SCL"

        hardware = self.read(mutate)
        self.assertEqual(hardware["R14"]["pads"]["2"], {
            "function": "2", "net": 500, "name": "INTERNAL_I2C_SCL",
        })

        def mismatch(model):
            model["parts"]["R15"]["pads"]["1"]["pcb_net_name"] = "NOT-GND"

        self.assert_bad(mismatch, "R15")

    def test_cross_check_and_identity(self):
        def value(model):
            model["parts"]["R14"]["pcb_value"] = "22k"

        self.assert_bad(value, "R14")

        def package(model):
            model["parts"]["U3"]["pcb_footprint"] = _PARTS["U3"]["footprint"] + "-ALT"

        self.assert_bad(package, "U3")

        def identity(model):
            model["parts"]["U1"]["value"] = "NRF52840_QIAA"

        self.assert_bad(identity, "U1")

    def test_missing_and_non_electrical_pads(self):
        def missing_ground(model):
            model["parts"]["U1"]["pads"]["G74"]["on_pcb"] = False

        self.assert_bad(missing_ground, "G74")

        def mechanical(model):
            model["parts"]["U1"]["extras"].append({
                "number": "MH1", "kind": "np_thru_hole", "layers": ["*.Cu", "*.Mask"], "net": 1, "name": "GND",
            })
            model["parts"]["U3"]["extras"].append({
                "number": "FID", "kind": "smd", "layers": ["F.SilkS"], "function": "FID", "net": None,
            })

        hardware = self.read(mechanical)
        self.assertNotIn("MH1", hardware["U1"]["pads"])
        self.assertNotIn("FID", hardware["U3"]["pads"])
        self.assertEqual(len(hardware["U1"]["pads"]), 74)

        def unexpected(model):
            model["parts"]["R14"]["extras"].append({
                "number": "99", "kind": "smd", "function": "99", "net": 1, "name": "GND",
            })

        self.assert_bad(unexpected, "99")

    def test_other_parts_and_unreadable_files_are_refused_or_ignored(self):
        def bystander(model):
            model["extra_footprints"].append({
                "ref": "R8",
                "value": "DNP",
                "path": f"/{SHEET_UUID}/5093d232-2d3d-4946-906e-5f38d6cb37b9",
            })

        self.assertEqual(set(self.read(bystander)), {"U1", "U3", "R14", "R15"})
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        board, schematic = _write(root)
        with self.assertRaises(EvidenceError):
            read_sense_hardware(schematic, board)
        with self.assertRaises(EvidenceError):
            read_sense_hardware(root, schematic)
        (root / "empty.kicad_pcb").write_text("", encoding="utf-8")
        with self.assertRaises(EvidenceError):
            read_sense_hardware(root / "empty.kicad_pcb", schematic)

    @unittest.skipUnless(
        _REAL_PCB.is_file() and _REAL_ROOT.is_file() and _REAL_SHEET.is_file(),
        "Seeed XIAO nRF52840 Sense v1.1 sources are not on disk",
    )
    def test_published_sense_v11_sources(self):
        from_root = read_sense_hardware(_REAL_PCB, _REAL_ROOT)
        from_sheet = read_sense_hardware(_REAL_PCB, _REAL_SHEET)
        self.assertEqual(from_root, from_sheet)
        self.assertEqual(list(from_sheet), ["U1", "U3", "R14", "R15"])
        self.assertEqual(from_sheet["U1"]["value"], "NRF52840_QF")
        self.assertEqual(
            from_sheet["U1"]["footprint"],
            "Seeed Studio XIAO nRF52840 v1.1:AQFN50P700X700X85_HS-74N",
        )
        self.assertEqual(from_sheet["U3"]["value"], "LSM6DS3TR-C")
        self.assertTrue(from_sheet["U3"]["footprint"].endswith("LGA14-0.5-2.5X3X0.86MM"))
        for ref, part in from_sheet.items():
            self.assertIs(part["fitted"], True)
            self.assertEqual(set(part["pads"]), set(_PARTS[ref]["pads"]))
            for number, pad in part["pads"].items():
                self.assertEqual(pad["function"], _PARTS[ref]["pads"][number])
                self.assertIs(type(pad["net"]), int)
                self.assertIsInstance(pad["name"], str)
        grounds = from_sheet["U1"]["pads"]
        self.assertEqual(grounds["B7"]["function"], "VSS@B7")
        self.assertEqual(grounds["F23"]["function"], "VSS_PA@F23")
        self.assertEqual(grounds["G74"]["function"], "VSS_PAD")
        self.assertEqual(grounds["B7"]["net"], 1)
        self.assertEqual(grounds["F23"]["name"], "GND")
        self.assertEqual(grounds["G74"]["name"], "GND")
        self.assertEqual(grounds["D2"]["function"], "P0.00/XL1@D2")
        self.assertEqual(grounds["D2"]["name"], "Net-(U1-P0.00{slash}XL1@D2)")
        self.assertTrue(grounds["AB2"]["name"].startswith("unconnected-"))
        self.assertEqual(from_sheet["U3"]["pads"]["10"]["function"], "NC@1")
        self.assertEqual(from_sheet["U3"]["pads"]["13"]["name"], "/02 XIAO Header & nRF52840/INTERNAL_I2C_SCL")
        self.assertEqual(from_sheet["U3"]["pads"]["14"]["name"], "/02 XIAO Header & nRF52840/INTERNAL_I2C_SDA")
        self.assertEqual(from_sheet["R14"]["pads"]["2"]["net"], from_sheet["U3"]["pads"]["13"]["net"])
        self.assertEqual(from_sheet["R15"]["pads"]["2"]["net"], from_sheet["U3"]["pads"]["14"]["net"])
        self.assertEqual(read_ohms(from_sheet["R14"]["value"]), Decimal("10000"))
        self.assertEqual(read_ohms(from_sheet["R15"]["value"]), Decimal("10000"))
        self.assertEqual(from_sheet["R14"]["value"], "10k")
        self.assertEqual(from_sheet["R15"]["value"], "10k")

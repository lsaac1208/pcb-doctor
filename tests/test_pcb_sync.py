import json
from pathlib import Path
import shutil
import tempfile
import unittest

from pcb_doctor import EvidenceError
from pcb_doctor.pcb_sync import SCHEMA, check_pcb_sync, inspect_project_pcb, parse_epcb2
from pcb_doctor.report_html import render_html_report


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "pcb-sync"
PROJECT_NAME = "PCB Sync Fixture.eprj3"
CONNECTOR = "c6f8775d195ebce7"
J1_DEVICE = "21e0ffdec952f046"
J1_FOOTPRINT = "a51e1d06e8ae25e1"
R1 = "653e6d5cb3f94b57"
R2 = "4791d219a2bd6008"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def log_line(kind, record_id, inner, suffix="|"):
    return json.dumps({"type": kind, "id": record_id}) + "||" + inner + suffix


def record(kind, record_id, data):
    return log_line(kind, record_id, json.dumps(data))


def pad_record_id(component, number, element):
    return json.dumps(["PAD_NET", component, number, element], separators=(",", ":"))


def part(evidence, ref):
    return next(component for component in evidence["netlist"]["components"].values()
                if component["props"]["Designator"] == ref)


class PCBSyncTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.project_root = Path(scratch.name) / "project"
        shutil.copytree(FIXTURE / "project", self.project_root)
        self.project = self.project_root / PROJECT_NAME
        self.board = self.project_root / "pcb" / "PCB1.epcb2"
        self.evidence = load(FIXTURE / "synced.json")

    def append(self, *lines):
        with self.board.open("a", encoding="utf-8") as stream:
            stream.write("\n" + "\n".join(lines))

    def attr_id(self, component_id, key):
        needle = f'"key":"{key}"'
        for line in self.board.read_text(encoding="utf-8-sig").splitlines():
            if needle in line and component_id in line:
                return json.loads(line.split("||", 1)[0])["id"]
        self.fail(f"missing {key} attribute for {component_id}")

    def check(self):
        return check_pcb_sync(self.evidence, self.project)

    def test_duplicate_log_and_index_keys_are_rejected(self):
        original = self.board.read_text(encoding="utf-8")
        self.append(record("OTHER", "a", [1]), record("OTHER", "b", 3), record("OTHER", "c", None))
        inspect_project_pcb(self.project)
        for line in ('{"type":"PAD","type":"NET"}||{}|',
                     '{"type":"COMPONENT","id":"c"}||{"attrs":{"a":1,"a":2}}|'):
            self.board.write_text(original, encoding="utf-8")
            self.append(line)
            with self.assertRaisesRegex(EvidenceError, "重复 JSON"):
                parse_epcb2(self.board)
        self.project.write_text('{"profile":{"pcbs":{},"pcbs":{}}}', encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "重复 JSON"):
            inspect_project_pcb(self.project)

    def test_index_uuid_or_map_key_must_identify_the_board(self):
        uuid = parse_epcb2(self.board)["pcbUuid"]
        for key, entry in (("alias", {"uuid": uuid}), (uuid, {})):
            index = {"profile": {"pcbs": {key: dict(entry, title="PCB1")}}}
            self.project.write_text(json.dumps(index), encoding="utf-8")
            self.assertEqual(inspect_project_pcb(self.project)["pcbUuid"], uuid)
            original = self.board.read_text(encoding="utf-8")
            self.board.write_text(original.replace(uuid, "foreign"), encoding="utf-8")
            with self.assertRaisesRegex(EvidenceError, "UUID"):
                inspect_project_pcb(self.project)
            self.board.write_text(original, encoding="utf-8")

    def test_mismatched_or_missing_element_does_not_prove_a_connection(self):
        for element in ("e12", "absent"):
            with self.subTest(element=element):
                identifier = pad_record_id(R1, "1", element)
                self.append(record("PAD_NET", identifier, {"padNet": "CC1"}))
                with self.assertRaisesRegex(EvidenceError, "PAD_NET"):
                    parse_epcb2(self.board)
                self.append(record("PAD_NET", identifier, None))

    def test_pad_replay_tickets_deletes_and_bottom_transform(self):
        def event(kind, ticket, body):
            return json.dumps({"type": kind, "id": "p", "ticket": ticket}) + "||" + json.dumps(body) + "|"

        for source in ("FOOTPRINT", "PCB"):
            with self.subTest(source=source):
                def head(client):
                    return record("DOCHEAD", source, {"docType": source, "uuid": source, "client": client})

                pad = {"num": 1, "centerX": 10, "centerY": 5, "layerId": 1, "hole": None}
                if source == "PCB":
                    pad["parentId"] = "c"
                self.board.write_text("\n".join((
                    record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
                    record("LAYER", "l", {"layerId": 2, "layerType": "BOTTOM"}),
                    record("COMPONENT", "c", {"layerId": 2, "x": 100, "y": 50, "angle": 90}),
                    record("ATTR", "a", {"parentId": "c", "key": "Designator", "value": "R1"}),
                    record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FOOTPRINT"}),
                    head("b"), event("PAD", 10, dict(pad, centerX=20)), head("a"), event("PAD", 10, pad),
                    head("z"), event("PAD", 10, None), event("PAD", 9, dict(pad, num=2)),
                )), encoding="utf-8")
                center, = parse_epcb2(self.board)["components"]["R1"]["padCenters"]["1"]
                self.assertAlmostEqual(center["x"], 105 * 0.0254)
                self.assertAlmostEqual(center["y"], 60 * 0.0254)
                self.assertEqual(center["element"], "p")
                self.append(event("PAD", 12, None), event("PAD", 11, pad))
                self.assertEqual(parse_epcb2(self.board)["components"]["R1"]["padCount"], 0)
                self.append(event("PAD", 13, pad), event("DELETE_DOC", 15, {}), event("PAD", 14, pad))
                self.assertEqual(parse_epcb2(self.board)["components"]["R1"]["padCount"], 0)
                self.append(event("PAD", 16, pad))
                self.assertEqual(parse_epcb2(self.board)["components"]["R1"]["padCount"], 1)
                self.append(event("PAD", 17, None),
                            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
                            record("PAD_NET", pad_record_id("c", "1", "p"), {"padNet": "GND"}))
                with self.assertRaisesRegex(EvidenceError, "PAD_NET"):
                    parse_epcb2(self.board)

    def test_bottom_mirrors_local_y_before_rotation(self):
        for angle, first, second in (
            (0, (110, 45), (93, 47)),
            (90, (105, 60), (103, 43)),
            (180, (90, 55), (107, 53)),
            (270, (95, 40), (97, 57)),
        ):
            with self.subTest(angle=angle):
                self.board.write_text("\n".join((
                    record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
                    record("LAYER", "l", {"layerId": 2, "layerType": "BOTTOM"}),
                    record("COMPONENT", "c", {"layerId": 2, "x": 100, "y": 50, "angle": angle}),
                    record("ATTR", "a", {"parentId": "c", "key": "Designator", "value": "J1"}),
                    record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "fp"}),
                    record("DOCHEAD", "fp", {"docType": "FOOTPRINT", "uuid": "fp"}),
                    record("PAD", "p1", {"num": 1, "centerX": 10, "centerY": 5, "layerId": 1}),
                    record("PAD", "p2", {"num": 2, "centerX": -7, "centerY": 3, "layerId": 2}),
                )), encoding="utf-8")
                centers = parse_epcb2(self.board)["components"]["J1"]["padCenters"]
                for layer, (x, y) in enumerate((first, second), 1):
                    center, = centers[str(layer)]
                    self.assertEqual(center["layerId"], layer)
                    self.assertAlmostEqual(center["x"], x * 0.0254)
                    self.assertAlmostEqual(center["y"], y * 0.0254)

    def test_real_records_and_synced_snapshot(self):
        parsed = inspect_project_pcb(self.project)
        self.assertEqual(parsed, parse_epcb2(self.board))
        self.assertEqual(parsed["componentCount"], 3)
        self.assertEqual(parsed["padNetCount"], 20)
        self.assertEqual(parsed["layers"][1], {"type": "TOP", "name": "Top Layer"})
        self.assertEqual(parsed["nets"], ["CC1", "CC2", "GND", "USB_DM", "USB_DP", "VBUS"])
        connector = parsed["components"]["J1"]
        self.assertEqual((connector["id"], connector["uniqueId"]), (CONNECTOR, "gge1"))
        self.assertEqual(connector["footprintUuid"], "a51e1d06e8ae25e1")
        self.assertEqual((connector["x"], connector["y"], connector["angle"]), (1900.0, -1787.0, 0.0))
        self.assertEqual((connector["layerId"], connector["layerName"], connector["layerType"]),
                         (1, "Top Layer", "TOP"))
        self.assertEqual(connector["pads"]["A1B12"], ["GND"])
        self.assertEqual(connector["pads"]["13"], ["GND"])
        self.assertEqual(connector["pads"]["A8"], [])
        self.assertEqual(connector["padCount"], 16)
        self.assertEqual(connector["padConflicts"], [])
        report = self.check()
        self.assertEqual((report["schema"], report["status"], report["exitCode"], report["healthScore"]),
                         ("pcb-doctor/report/v2", "pass", 0, 100))
        self.assertEqual(report["pcbSummary"], {
            "pcbFile": str(self.board), "componentCount": 3, "padNetCount": 20,
            "matchedComponents": 3, "checkedPins": 16,
        })
        self.assertFalse(report["repairPlan"]["applicable"])
        self.assertEqual(report["repairPlan"]["actions"], [])

    def test_drifted_snapshot_renders_named_pin_failure(self):
        self.evidence = load(FIXTURE / "drifted.json")
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"], report["healthScore"]), ("fail", 1, 75))
        issue, = report["checks"]
        self.assertEqual((issue["ruleId"], issue["category"], issue["severity"], issue["status"]),
                         ("R-PCB-SYNC", "pcb-sync", "critical", "fail"))
        self.assertEqual(issue["target"], {"designator": "J1", "pin": "J1.B5", "net": "GND"})
        self.assertEqual(issue["evidence"], {"schematicNet": "GND", "pcbNets": ["CC2"]})
        html = render_html_report(report)
        self.assertIn("J1.B5", html)
        self.assertIn("R-PCB-SYNC", html)

    def test_replay_all_tombstone_encodings_and_keep_document_boundaries(self):
        self.board.write_text("\n".join((
            record("DOCHEAD", "PCB", {"docType": "PCB"}),
            record("COMPONENT", "a", {"attrs": {"Unique ID": "placed"}, "x": 0}),
            record("COMPONENT", "a", {"attrs": {"Unique ID": "placed"}, "x": 25}),
            record("ATTR", "d", {"parentId": "a", "key": "Designator", "value": "R1"}),
            record("ATTR", "d2", {"parentId": "a", "key": "Designator", "value": "R2"}),
            record("ATTR", "d", {"parentId": "a", "key": "Designator", "value": "R3"}),
            record("PAD_NET", pad_record_id("a", "1", "a"), {"padNet": "5V"}),
            record("PAD_NET", pad_record_id("a", "1", "a"), {"padNet": "GND"}),
            record("PAD_NET", pad_record_id("a", "2", "b"), {"padNet": "3V3"}),
            log_line("PAD_NET", pad_record_id("a", "2", "b"), ""),
            record("PAD_NET", pad_record_id("a", "3", "c"), {"padNet": "CC1"}),
            log_line("PAD_NET", pad_record_id("a", "3", "c"), '""'),
            record("NET", '["NET","3V3"]', {}),
            log_line("NET", '["NET","3V3"]', "null"),
            record("DOCHEAD", "SYMBOL", {"docType": "SYMBOL"}),
            record("COMPONENT", "a", {"attrs": {"Unique ID": "symbol"}}),
            record("ATTR", "d", {"parentId": "a", "key": "Designator", "value": "U1"}),
        )), encoding="utf-8")
        self.append(record("DOCHEAD", "DEVICE", {"docType": "DEVICE"}))
        parsed = parse_epcb2(self.board)
        self.assertEqual(parsed["nets"], ["GND"])
        self.assertEqual(parsed["componentCount"], 1)
        self.assertEqual(parsed["padNetCount"], 1)
        self.assertEqual(list(parsed["components"]), ["R3"])
        self.assertEqual(parsed["components"]["R3"]["x"], 25.0)
        self.assertEqual(parsed["components"]["R3"]["pads"], {"1": ["GND"]})

        self.board.write_text("\n".join((
            record("DOCHEAD", "PCB", {"docType": "PCB"}),
            record("COMPONENT", "a", {}),
            log_line("COMPONENT", "a", "", suffix=""),
        )), encoding="utf-8")
        self.assertEqual(parse_epcb2(self.board)["componentCount"], 0)
        self.append(log_line("COMPONENT", "a", "{}", suffix=""))
        self.assertEqual(parse_epcb2(self.board)["componentCount"], 1)

    def test_zero_pad_process_mark_passes_but_electrical_extras_fail(self):
        self.append(record("COMPONENT", "mark", {}),
                    record("ATTR", "mark-ref", {"parentId": "mark", "key": "Designator", "value": "U6"}))
        mark = parse_epcb2(self.board)["components"]["U6"]
        self.assertEqual((mark["padCount"], mark["pads"]), (0, {}))
        report = self.check()
        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
        item = next(c for c in report["checks"] if c["id"] == "PCB-SYNC-PROCESS-MARK-U6")
        self.assertEqual((item["status"], item["severity"]), ("pass", "info"))

        self.append(record("PAD", "p1", {"parentId": "mark", "num": "1"}))
        mark = parse_epcb2(self.board)["components"]["U6"]
        self.assertEqual((mark["padCount"], mark["pads"]), (1, {}))
        self.assertEqual([c["id"] for c in self.check()["checks"]], ["PCB-SYNC-EXTRA-U6"])

        self.append(
            record("PAD", "p2", {"parentId": "mark", "num": "1"}),
            record("PAD_NET", pad_record_id("mark", "1", "p1"), {"padNet": ""}),
            record("COMPONENT", "linked", {"attrs": {"Unique ID": "gge123"}}),
            record("ATTR", "linked-ref", {"parentId": "linked", "key": "Designator", "value": "U7"}),
            record("COMPONENT", "probe", {}),
            record("ATTR", "probe-ref", {"parentId": "probe", "key": "Designator", "value": "TP1"}),
        )
        mark = parse_epcb2(self.board)["components"]["U6"]
        self.assertEqual((mark["padCount"], mark["pads"]), (2, {"1": []}))
        self.assertEqual({(c["id"], c["status"], c["severity"]) for c in self.check()["checks"]}, {
            (f"PCB-SYNC-EXTRA-{ref}", "fail", "warning") for ref in ("U6", "U7", "TP1")
        })

    def test_missing_parts_footprints_and_pcb_only_refs_are_scored(self):
        self.append(record("COMPONENT", "pcb-only", {}),
                    record("ATTR", "extra-d", {"parentId": "pcb-only", "key": "Designator", "value": "TP1"}),
                    log_line("COMPONENT", R1, "null"))
        part(self.evidence, "J1")["props"]["Footprint"] = "e2320502acaa4890"
        report = self.check()
        self.assertEqual((report["status"], report["healthScore"]), ("fail", 40))
        self.assertEqual(report["summary"]["criticalFailures"], 2)
        self.assertEqual(report["summary"]["warnings"], 1)
        self.assertEqual({item["id"]: item["target"]["designator"] for item in report["checks"]}, {
            "PCB-SYNC-MISSING-R1": "R1", "PCB-SYNC-FOOTPRINT-J1": "J1", "PCB-SYNC-EXTRA-TP1": "TP1",
        })

    def test_effective_assembly_and_dnp_retained_on_pcb(self):
        self.append(log_line("COMPONENT", R1, "null"))
        self.evidence["effectiveBom"] = "\n".join(
            line for line in self.evidence["effectiveBom"].splitlines() if not line.startswith(("R1,", "R2,"))
        ) + "\n"
        self.evidence["omittedRefs"] = ["R2"]
        report = self.check()
        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
        info, = [item for item in report["checks"] if item["id"].startswith("PCB-SYNC-DNP-")]
        self.assertEqual((info["severity"], info["target"]), ("info", {"designator": "R2"}))
        part(self.evidence, "R2")["pinInfoMap"]["2"]["net"] = "CC2"
        report = self.check()
        self.assertEqual((report["status"], report["healthScore"]), ("fail", 75))
        fail, = [item for item in report["checks"] if item["status"] == "fail"]
        self.assertEqual(fail["target"]["pin"], "R2.2")
        self.append(log_line("COMPONENT", R2, "null"))
        self.assertEqual(self.check()["status"], "pass")

    def test_conflicting_elements_and_unassigned_pads_fail(self):
        self.append(record("PAD", "extra", {"parentId": CONNECTOR, "num": "B5"}),
                    record("PAD", "extra-nc", {"parentId": CONNECTOR, "num": "A8"}),
                    record("PAD_NET", pad_record_id(CONNECTOR, "B5", "extra"), {"padNet": "GND"}),
                    record("PAD_NET", pad_record_id(CONNECTOR, "A8", "extra-nc"), {"padNet": ""}))
        j1 = parse_epcb2(self.board)["components"]["J1"]
        self.assertEqual(j1["padConflicts"], ["B5"])
        self.assertEqual(j1["pads"]["B5"], ["CC2", "GND"])
        part(self.evidence, "J1")["pinInfoMap"]["A8"]["net"] = "SBU1"
        part(self.evidence, "J1")["pinInfoMap"]["missing"] = {"number": "99", "net": "CC1"}
        report = self.check()
        failures = {item["target"]["pin"]: item["evidence"] for item in report["checks"]}
        self.assertEqual(report["summary"]["criticalFailures"], 3)
        self.assertEqual(failures["J1.B5"], {"schematicNet": "CC2", "pcbNets": ["CC2", "GND"]})
        self.assertEqual(failures["J1.A8"], {"schematicNet": "SBU1", "pcbNets": []})
        self.assertEqual(failures["J1.99"], {"schematicNet": "CC1", "pcbNets": []})

    def test_generated_network_alias_is_unknown(self):
        pin = part(self.evidence, "J1")["pinInfoMap"]["B5"]
        pin["net"] = "$1N123"
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"], report["healthScore"]), ("unknown", 2, 85))
        finding, = report["checks"]
        self.assertEqual(finding["evidence"], {"schematicNet": "$1N123", "pcbNets": ["CC2"]})
        part(self.evidence, "J1")["pinInfoMap"]["99"] = {"number": "99", "net": "$1N456"}
        self.assertEqual(self.check()["summary"]["criticalFailures"], 1)

    def test_duplicate_designator_blocks_release(self):
        self.append(record("COMPONENT", "duplicate", {}),
                    record("ATTR", "duplicate-d", {"parentId": "duplicate", "key": "Designator", "value": "J1"}))
        parsed = parse_epcb2(self.board)
        self.assertEqual(parsed["duplicateDesignators"], ["J1"])
        self.assertEqual(parsed["components"]["J1"]["id"], CONNECTOR)
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"]), ("unknown", 2))
        self.assertEqual(report["checks"][0]["evidence"], {"duplicateDesignators": ["J1"]})

    def test_invalid_evidence_blocks_release(self):
        for mutate in (
            lambda data: data.update(schema="invalid"),
            lambda data: data.update(omittedRefs="R2"),
            lambda data: data.update(omittedRefs=["R2", "R2"]),
            lambda data: data.update(effectiveBom=data["effectiveBom"].splitlines()[0] + "\nR1,1"),
            lambda data: data["netlist"].update(components={}),
            lambda data: part(data, "J1").update(pinInfoMap={"bad": {"number": "B5", "net": 3}}),
            lambda data: part(data, "J1")["pinInfoMap"].update(other={"number": "B5", "net": "CC1"}),
        ):
            with self.subTest(mutate=mutate):
                self.evidence = load(FIXTURE / "synced.json")
                mutate(self.evidence)
                report = self.check()
                self.assertEqual((report["status"], report["healthScore"]), ("unknown", 85))

    def test_project_selection_by_index_or_pcb_directory(self):
        index = load(self.project)
        index["profile"]["pcbs"]["other"] = {"title": "PCB2", "uuid": "other-uuid"}
        self.project.write_text(json.dumps(index), encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "无法唯一定位"):
            inspect_project_pcb(self.project)
        self.assertEqual(inspect_project_pcb(self.project, "PCB1.epcb2")["pcbFile"], str(self.board))
        with self.assertRaisesRegex(EvidenceError, "PCB 文件不存在"):
            inspect_project_pcb(self.project, "other-uuid")
        with self.assertRaisesRegex(EvidenceError, "找不到指定"):
            inspect_project_pcb(self.project, "PCB3")
        self.project.write_text("{}", encoding="utf-8")
        self.assertEqual(inspect_project_pcb(self.project)["pcbFile"], str(self.board))

    def test_missing_document_and_usb_c_empty_skeleton_stay_unknown(self):
        self.board.write_text(record("DOCHEAD", "SYMBOL", {"docType": "SYMBOL"}), encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "没有 PCB 文档"):
            inspect_project_pcb(self.project)
        self.assertEqual(self.check()["status"], "unknown")
        usb = ROOT / "examples" / "usb-c-cc"
        project = usb / "project" / "PCB Doctor USB-C CC Assembly Fixture.eprj3"
        report = check_pcb_sync(load(usb / "basis.json"), project)
        self.assertEqual((report["status"], report["exitCode"]), ("unknown", 2))
        self.assertEqual(report["pcbSummary"]["componentCount"], 0)
        self.assertIn("已放置器件", report["checks"][0]["message"])

    def test_unconnected_schematic_pin_with_pcb_net_fails_and_match_is_info(self):
        ok_report = self.check()
        self.assertEqual(ok_report["checks"][0]["severity"], "info")
        self.append(record("PAD", "e_sbu", {"parentId": CONNECTOR, "num": "A8"}),
                    record("PAD_NET", pad_record_id(CONNECTOR, "A8", "e_sbu"), {"padNet": "VBUS"}))
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"], report["healthScore"]), ("fail", 1, 75))
        pin_fail, = [c for c in report["checks"] if c["status"] == "fail"]
        self.assertEqual(pin_fail["target"]["pin"], "J1.A8")
        self.assertEqual(pin_fail["evidence"], {"schematicNet": "", "pcbNets": ["VBUS"]})

    def test_unknown_omitted_ref_blocks_and_deleted_pcb_footprint_fails(self):
        self.append(record("COMPONENT", "tp1-id", {}),
                    record("ATTR", "tp1-d", {"parentId": "tp1-id", "key": "Designator", "value": "TP1"}))
        self.evidence["omittedRefs"] = ["TP1"]
        blocked = self.check()
        self.assertEqual((blocked["status"], blocked["exitCode"]), ("unknown", 2))
        self.assertIn("TP1", blocked["checks"][0]["message"])

        self.evidence = load(FIXTURE / "synced.json")
        self.append(log_line("COMPONENT", "tp1-id", "null"))
        # Tombstone only J1's Footprint ATTR. The embedded DEVICE META still
        # carries the same footprint UUID, so sync must keep passing.
        fp_attr_id = self.attr_id(CONNECTOR, "Footprint")
        device_attr_id = self.attr_id(CONNECTOR, "Device")
        self.append(log_line("ATTR", fp_attr_id, "null"))
        fallback = parse_epcb2(self.board)["components"]["J1"]
        self.assertEqual(fallback["footprintUuid"], J1_FOOTPRINT)
        self.assertEqual(fallback["padCount"], 16)
        passed = self.check()
        self.assertEqual((passed["status"], passed["exitCode"]), ("pass", 0))

        # Dropping the Device ATTR as well removes every footprint UUID.
        self.append(log_line("ATTR", device_attr_id, "null"))
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], "")
        fp_report = self.check()
        self.assertEqual((fp_report["status"], fp_report["exitCode"]), ("fail", 1))
        self.assertEqual([item["id"] for item in fp_report["checks"]], ["PCB-SYNC-FOOTPRINT-J1"])

    def test_device_meta_footprint_counts_library_pads_and_ignores_unsafe_docs(self):
        fp_lib = "fp-lib-uuid"
        fp_other = "fp-other-uuid"
        dev_main = "dev-main"
        dev_other = "dev-other"
        dev_blank = "dev-blank"
        dev_cleared = "dev-cleared"
        dev_overwritten = "dev-overwritten"
        dev_same_id_cleared = "dev-same-id-cleared"
        self.board.write_text("\n".join((
            record("DOCHEAD", "FP-LIB", {"docType": "FOOTPRINT", "uuid": fp_lib}),
            record("PAD", "lib-1", {"num": "1"}),
            record("PAD", "lib-2", {"num": "2"}),
            record("PAD", "lib-gone", {"num": "3"}),
            log_line("PAD", "lib-gone", "null"),
            record("DOCHEAD", "FP-OTHER", {"docType": "FOOTPRINT", "uuid": fp_other}),
            record("PAD", "other-1", {"num": "1"}),
            record("DOCHEAD", "DEV-NOUUID", {"docType": "DEVICE"}),
            record("META", "META", {"attributes": {"Footprint": fp_other}}),
            record("DOCHEAD", "DEV-EMPTY", {"docType": "DEVICE", "uuid": ""}),
            record("META", "META", {"attributes": {"Footprint": fp_lib}}),
            record("DOCHEAD", "DEV-NULL", {"docType": "DEVICE", "uuid": None}),
            record("META", "META", {"title": "null-uuid", "attributes": {"Footprint": fp_lib}}),
            record("DOCHEAD", "DEV-BLANK", {"docType": "DEVICE", "uuid": dev_blank}),
            record("META", "META", {"title": "no-attributes"}),
            record("META", "META-LIST", {"attributes": ["not-a-dict"]}),
            record("DOCHEAD", "DEV-MAIN", {"docType": "DEVICE", "uuid": dev_main}),
            record("META", "OLD", {"attributes": {"Footprint": fp_other}}),
            record("META", "META", {"attributes": {"Footprint": fp_lib, "Supplier": "LCSC"}}),
            record("DOCHEAD", "DEV-OTHER", {"docType": "DEVICE", "uuid": dev_other}),
            record("META", "META", {"attributes": {"Footprint": fp_other}}),
            record("DOCHEAD", "DEV-CLEARED", {"docType": "DEVICE", "uuid": dev_cleared}),
            record("META", "META", {"attributes": {"Footprint": fp_lib}}),
            log_line("META", "META", '""'),
            record("DOCHEAD", "DEV-OVER", {"docType": "DEVICE", "uuid": dev_overwritten}),
            record("META", "META", {"attributes": {"Footprint": fp_lib}}),
            record("META", "LATER", {"title": "no-footprint", "attributes": {"Supplier": "LCSC"}}),
            record("DOCHEAD", "DEV-SAME-CLR", {"docType": "DEVICE", "uuid": dev_same_id_cleared}),
            record("META", "META", {"attributes": {"Footprint": fp_lib}}),
            record("META", "META", {"title": "no-footprint", "attributes": {"Supplier": "LCSC"}}),
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "pcb-1"}),
            record("COMPONENT", "u1", {"x": 10, "y": 20, "angle": 90}),
            record("ATTR", "u1-ref", {"parentId": "u1", "key": "Designator", "value": "U1"}),
            record("ATTR", "u1-dev", {"parentId": "u1", "key": "Device", "value": dev_main}),
            record("PAD", "u1-pad", {"parentId": "u1"}),
            record("COMPONENT", "u2", {}),
            record("ATTR", "u2-ref", {"parentId": "u2", "key": "Designator", "value": "U2"}),
            record("ATTR", "u2-dev", {"parentId": "u2", "key": "Device", "value": dev_main}),
            record("ATTR", "u2-fp", {"parentId": "u2", "key": "Footprint", "value": fp_other}),
            record("COMPONENT", "dn", {"attrs": {"DeviceName": json.dumps({"name": "X", "uuid": dev_main})}}),
            record("ATTR", "dn-ref", {"parentId": "dn", "key": "Designator", "value": "DN1"}),
            record("COMPONENT", "u3", {}),
            record("ATTR", "u3-ref", {"parentId": "u3", "key": "Designator", "value": "U3"}),
            record("ATTR", "u3-dev", {"parentId": "u3", "key": "Device", "value": dev_blank}),
            record("COMPONENT", "u4", {}),
            record("ATTR", "u4-ref", {"parentId": "u4", "key": "Designator", "value": "U4"}),
            record("ATTR", "u4-dev", {"parentId": "u4", "key": "Device", "value": dev_cleared}),
            record("COMPONENT", "u5", {}),
            record("ATTR", "u5-ref", {"parentId": "u5", "key": "Designator", "value": "U5"}),
            record("ATTR", "u5-dev", {"parentId": "u5", "key": "Device", "value": dev_other}),
            record("COMPONENT", "u6", {}),
            record("ATTR", "u6-ref", {"parentId": "u6", "key": "Designator", "value": "U6"}),
            record("ATTR", "u6-dev", {"parentId": "u6", "key": "Device", "value": dev_overwritten}),
            record("COMPONENT", "u7", {}),
            record("ATTR", "u7-ref", {"parentId": "u7", "key": "Designator", "value": "U7"}),
            record("ATTR", "u7-dev", {"parentId": "u7", "key": "Device", "value": dev_same_id_cleared}),
        )), encoding="utf-8")
        components = parse_epcb2(self.board)["components"]
        self.assertEqual(components["U1"]["footprintUuid"], fp_lib)
        self.assertEqual(components["U1"]["padCount"], 3)
        self.assertEqual((components["U2"]["footprintUuid"], components["U2"]["padCount"]), (fp_other, 1))
        self.assertEqual(components["U5"]["footprintUuid"], fp_other)
        self.assertEqual(components["U5"]["padCount"], 1)
        # Different-ID META without Footprint must not clear META("META")'s valid footprint.
        self.assertEqual((components["U6"]["footprintUuid"], components["U6"]["padCount"]), (fp_lib, 2))
        self.assertEqual(components["DN1"]["footprintUuid"], "")
        self.assertEqual(components["DN1"]["padCount"], 0)
        for ref in ("U3", "U4", "U7"):
            self.assertEqual(components[ref]["footprintUuid"], "")
            self.assertEqual(components[ref]["padCount"], 0)

    def test_device_meta_eventual_consistency_singleton_and_process_mark_guard(self):
        fp_attr_id = self.attr_id(CONNECTOR, "Footprint")
        # 1. Newer ticket tombstone/update beats stale lower-ticket META, and smaller client wins ties.
        self.append(
            log_line("ATTR", fp_attr_id, "null"),
            record("DOCHEAD", "J1-DEV-NEW", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "b-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 200000}) + "||" + json.dumps({"attributes": {"Footprint": "drifted-fp"}}) + "|",
            record("DOCHEAD", "J1-DEV-OLD", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 199999}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], "drifted-fp")
        self.assertEqual(self.check()["status"], "fail")

        # Same ticket: smaller client ("a-client" < "b-client") wins.
        self.append(
            record("DOCHEAD", "J1-DEV-TIE", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 200000}) + "||" + json.dumps({"attributes": {"Footprint": "a-client-fp"}}) + "|",
            record("DOCHEAD", "J1-DEV-TIE2", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "z-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 200000}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], "a-client-fp")

        # Newer tombstone cannot be resurrected by an older META.
        self.append(
            record("DOCHEAD", "J1-DEV-TOMB", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 200005}) + "||null|",
            json.dumps({"type": "META", "id": "META", "ticket": 200001}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], "")
        self.assertEqual(self.check()["status"], "fail")

        # Singleton META omitting outer "id" resolves cleanly, and DELETE_DOC clears it.
        self.append(
            record("DOCHEAD", "J1-DEV-SING", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "META", "ticket": 200010}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], J1_FOOTPRINT)
        self.assertEqual(self.check()["status"], "pass")

        self.append(
            record("DOCHEAD", "J1-DEV-DEL", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "DELETE_DOC", "ticket": 200020}) + "||{}|",
            json.dumps({"type": "META", "id": "META", "ticket": 200015}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], "")
        self.assertEqual(self.check()["status"], "fail")

        # 2. Historical corrupt Footprint: 123 fixed by later record or ignored when explicit ATTR exists.
        self.append(
            record("DOCHEAD", "J1-DEV-CORR", {"docType": "DEVICE", "uuid": J1_DEVICE, "client": "a-client"}),
            json.dumps({"type": "META", "id": "META", "ticket": 200030}) + "||" + json.dumps({"attributes": {"Footprint": 123}}) + "|",
            json.dumps({"type": "META", "id": "META", "ticket": 200031}) + "||" + json.dumps({"attributes": {"Footprint": J1_FOOTPRINT}}) + "|",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["J1"]["footprintUuid"], J1_FOOTPRINT)

        # 3. Extra component with ATTR(Device) whose footprint is unresolved must NOT pass as a process mark.
        self.append(
            record("DOCHEAD", "PCB-CONT", {"docType": "PCB", "uuid": "66ca923537ac7ac5"}),
            record("COMPONENT", "extra-dev", {}),
            record("ATTR", "extra-dev-ref", {"parentId": "extra-dev", "key": "Designator", "value": "U99"}),
            record("ATTR", "extra-dev-id", {"parentId": "extra-dev", "key": "Device", "value": "missing-device-uuid"}),
        )
        extra_report = self.check()
        self.assertEqual(extra_report["status"], "fail")
        self.assertEqual([item["id"] for item in extra_report["checks"]], ["PCB-SYNC-EXTRA-U99"])

    def test_device_meta_payload_must_be_object_or_tombstone(self):
        self.board.write_text("\n".join((
            record("DOCHEAD", "DEV", {"docType": "DEVICE", "uuid": "dev-1"}),
            log_line("META", "META", "[]"),
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "pcb-1"}),
        )), encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "记录载荷必须为对象"):
            parse_epcb2(self.board)

    def test_explicit_footprint_and_device_meta_drift_still_fail(self):
        fp_attr_id = self.attr_id(CONNECTOR, "Footprint")
        self.append(record("ATTR", fp_attr_id, {
            "parentId": CONNECTOR, "key": "Footprint", "value": "ffffffff00000000",
        }))
        overridden = parse_epcb2(self.board)["components"]["J1"]
        self.assertEqual(overridden["footprintUuid"], "ffffffff00000000")
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"]), ("fail", 1))
        issue = next(item for item in report["checks"] if item["id"] == "PCB-SYNC-FOOTPRINT-J1")
        self.assertEqual(issue["evidence"], {
            "schematicFootprint": J1_FOOTPRINT, "pcbFootprint": "ffffffff00000000",
        })

        # A later DEVICE document replays over the embedded META. An explicit
        # Footprint ATTR is already gone, so the drifted META UUID is what fails.
        self.append(
            log_line("ATTR", fp_attr_id, "null"),
            record("DOCHEAD", "J1-DEV", {"docType": "DEVICE", "uuid": J1_DEVICE}),
            json.dumps({"type": "META", "id": "META", "ticket": 112360}) + "||" + json.dumps({"attributes": {"Footprint": "eeeeeeee11111111"}}) + "|",
        )
        meta_drift = parse_epcb2(self.board)["components"]["J1"]
        self.assertEqual(meta_drift["footprintUuid"], "eeeeeeee11111111")
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"]), ("fail", 1))
        issue = next(item for item in report["checks"] if item["id"] == "PCB-SYNC-FOOTPRINT-J1")
        self.assertEqual(issue["evidence"]["pcbFootprint"], "eeeeeeee11111111")

        self.append(
            record("DOCHEAD", "J1-DEV", {"docType": "DEVICE", "uuid": J1_DEVICE}),
            json.dumps({"type": "META", "id": "META", "ticket": 112361}) + "||null|",
        )
        cleared = parse_epcb2(self.board)["components"]["J1"]
        self.assertEqual(cleared["footprintUuid"], "")
        report = self.check()
        self.assertEqual((report["status"], report["exitCode"]), ("fail", 1))
        self.assertEqual([item["id"] for item in report["checks"]], ["PCB-SYNC-FOOTPRINT-J1"])
        self.assertEqual(report["checks"][0]["evidence"]["pcbFootprint"], "")

    def test_non_int_and_unticketed_records_cannot_override_tickets_or_deletes(self):
        pad = {"num": 1, "centerX": 10, "centerY": 5, "layerId": 1, "hole": None}
        base = "\n".join((
            record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"}),
            json.dumps({"type": "PAD", "id": "p", "ticket": 50}) + "||" + json.dumps(pad) + "|",
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
            record("LAYER", "l", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
            record("ATTR", "a", {"parentId": "c", "key": "Designator", "value": "R1"}),
            record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FP"}),
            record("PAD_NET", pad_record_id("c", "1", "p"), {"padNet": "GND"}),
        ))
        # Unticketed PAD cannot mutate ticket=50 num from 1 to 9.
        self.board.write_text(
            base + "\n" + record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"})
            + "\n" + record("PAD", "p", dict(pad, num=9)),
            encoding="utf-8",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["R1"]["padCount"], 1)

        # Float / non-int ticket must be rejected.
        self.board.write_text(
            base + "\n" + record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"})
            + "\n" + json.dumps({"type": "PAD", "id": "p", "ticket": 1.0}) + "||" + json.dumps(pad) + "|",
            encoding="utf-8",
        )
        with self.assertRaisesRegex(EvidenceError, "ticket"):
            parse_epcb2(self.board)

        # Unticketed PAD after integer DELETE_DOC cannot resurrect padCount=1.
        self.board.write_text(
            "\n".join((
                record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"}),
                json.dumps({"type": "PAD", "id": "p", "ticket": 50}) + "||" + json.dumps(pad) + "|",
                json.dumps({"type": "DELETE_DOC", "ticket": 200}) + "||{}|",
                record("PAD", "p", pad),
                record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
                record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
                record("ATTR", "a", {"parentId": "c", "key": "Designator", "value": "R1"}),
                record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FP"}),
            )),
            encoding="utf-8",
        )
        self.assertEqual(parse_epcb2(self.board)["components"]["R1"]["padCount"], 0)

    def test_three_part_and_null_element_pad_net_cannot_bypass_pcb_sync(self):
        pad = {"num": 1, "centerX": 10, "centerY": 5, "layerId": 1, "hole": None}
        pcb_uuid = next(iter(json.loads(self.project.read_text(encoding="utf-8"))["profile"]["pcbs"].values()))["uuid"]
        self.board.write_text("\n".join((
            record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"}),
            record("PAD", "e1", pad),
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": pcb_uuid}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0, "attrs": {"Unique ID": "UID1"}}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
            record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FP"}),
            record("ATTR", "dev", {"parentId": "c", "key": "Device", "value": "DEV1"}),
            record("PAD_NET", pad_record_id("c", "1", "e1"), {"padNet": "GND"}),
            record("PAD_NET", '["PAD_NET","c","2"]', {"padNet": "VBUS"}),
        )), encoding="utf-8")
        evidence = {
            "schema": SCHEMA,
            "omittedRefs": [],
            "netlist": {
                "version": "2.0.0",
                "components": {
                    "c1": {
                        "props": {
                            "Designator": "J1",
                            "Footprint": "FP",
                            "Device": "DEV1",
                            "Unique ID": "UID1",
                            "Convert to PCB": "yes",
                        },
                        "pinInfoMap": {
                            "1": {"number": "1", "net": "GND"},
                            "2": {"number": "2", "net": "VBUS"},
                        },
                    }
                },
            },
        }
        report = check_pcb_sync(evidence, self.project)
        self.assertEqual((report["status"], report["exitCode"]), ("fail", 1))
        self.assertEqual([c["target"]["pin"] for c in report["checks"] if c["status"] == "fail"], ["J1.2"])

        for bad_id in ('["PAD_NET","c","2",null]', '["PAD_NET","c","2",123]', '["PAD_NET","c","2",""]', '["PAD_NET","c","","e1"]'):
            self.board.write_text("\n".join((
                record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"}),
                record("PAD", "e1", pad),
                record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": "PCB"}),
                record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
                record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
                record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FP"}),
                record("PAD_NET", bad_id, {"padNet": "VBUS"}),
            )), encoding="utf-8")
            with self.assertRaisesRegex(EvidenceError, "PAD_NET"):
                parse_epcb2(self.board)

        # Unnumbered four-part mechanical pad (num="") paired with matching PAD element still parses.
        self.board.write_text("\n".join((
            record("DOCHEAD", "FP", {"docType": "FOOTPRINT", "uuid": "FP"}),
            record("PAD", "e1", pad),
            record("PAD", "e_mech", {"num": "", "centerX": 20, "centerY": 5, "layerId": 1, "hole": None}),
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": pcb_uuid}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
            record("ATTR", "f", {"parentId": "c", "key": "Footprint", "value": "FP"}),
            record("PAD_NET", pad_record_id("c", "1", "e1"), {"padNet": "GND"}),
            record("PAD_NET", pad_record_id("c", "", "e_mech"), {"padNet": ""}),
        )), encoding="utf-8")
        mech_parsed = parse_epcb2(self.board)
        self.assertEqual(mech_parsed["components"]["J1"]["padCount"], 2)

        # Without PAD definitions, three-part PAD_NET rows stay logical-only and sync refuses pass.
        self.board.write_text("\n".join((
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": pcb_uuid}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0, "attrs": {"Unique ID": "UID1"}}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
            record("ATTR", "dev", {"parentId": "c", "key": "Device", "value": "DEV1"}),
            record("PAD_NET", '["PAD_NET","c","1"]', {"padNet": "GND"}),
        )), encoding="utf-8")
        no_defs_parsed = parse_epcb2(self.board)
        self.assertEqual(no_defs_parsed["components"]["J1"]["pads"], {})
        self.assertEqual(no_defs_parsed["components"]["J1"]["logicalPads"], {"1": ["GND"]})
        no_defs_ev = {
            "schema": SCHEMA,
            "omittedRefs": [],
            "netlist": {
                "version": "2.0.0",
                "components": {
                    "c1": {
                        "props": {"Designator": "J1", "Device": "DEV1", "Unique ID": "UID1", "Convert to PCB": "yes"},
                        "pinInfoMap": {"1": {"number": "1", "net": "GND"}},
                    }
                },
            },
        }
        no_defs_report = check_pcb_sync(no_defs_ev, self.project)
        self.assertEqual((no_defs_report["status"], no_defs_report["exitCode"]), ("unknown", 2))

        self.board.write_text("\n".join((
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": pcb_uuid}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
            record("PAD_NET", '["PAD_NET","c","1","   "]', {"padNet": "GND"}),
        )), encoding="utf-8")
        with self.assertRaisesRegex(EvidenceError, "PAD_NET"):
            parse_epcb2(self.board)

        # Extra component with Device+Footprint+3-part PAD_NET (no PADs) must NOT pass as a process mark.
        from pcb_doctor.pack_check import check_parsed_pack, parse_cpl_bytes
        self.evidence = load(FIXTURE / "synced.json")
        self.board.write_text(
            (FIXTURE / "project" / "pcb" / "PCB1.epcb2").read_text(encoding="utf-8")
            + "\n"
            + "\n".join((
                record("COMPONENT", "u99", {"layerId": 1, "x": 100, "y": 50, "angle": 0}),
                record("ATTR", "d99", {"parentId": "u99", "key": "Designator", "value": "U99"}),
                record("ATTR", "dev99", {"parentId": "u99", "key": "Device", "value": "DEV99"}),
                record("ATTR", "fp99", {"parentId": "u99", "key": "Footprint", "value": "FP99"}),
                record("PAD_NET", '["PAD_NET","u99","1"]', {"padNet": "GND"}),
            )),
            encoding="utf-8",
        )
        u99_sync = self.check()
        self.assertEqual((u99_sync["status"], u99_sync["exitCode"]), ("fail", 1))
        self.assertIn("PCB-SYNC-EXTRA-U99", {c["id"] for c in u99_sync["checks"]})
        cpl_csv = "Designator,Mid X,Mid Y,Rotation,Layer\nJ1,0mm,0mm,0,TopLayer\nR1,0mm,0mm,0,TopLayer\nR2,0mm,0mm,0,TopLayer\nU99,0mm,0mm,0,TopLayer\n"
        pack_u99 = check_parsed_pack(
            self.evidence, parse_cpl_bytes(cpl_csv.encode("utf-8")), Path("cpl.csv"),
            pcb_data=parse_epcb2(self.board),
        )
        self.assertIn("CPL-SYNC-GHOST-U99", {c["id"] for c in pack_u99["checks"]})

        # Required component with matching identity but zero pins and no PAD definitions must return unknown.
        self.board.write_text("\n".join((
            record("DOCHEAD", "PCB", {"docType": "PCB", "uuid": pcb_uuid}),
            record("LAYER", "top", {"layerId": 1, "layerType": "TOP"}),
            record("COMPONENT", "c", {"layerId": 1, "x": 100, "y": 50, "angle": 0, "attrs": {"Unique ID": "UID1"}}),
            record("ATTR", "d", {"parentId": "c", "key": "Designator", "value": "J1"}),
            record("ATTR", "dev", {"parentId": "c", "key": "Device", "value": "DEV1"}),
            record("ATTR", "fp", {"parentId": "c", "key": "Footprint", "value": "FP1"}),
        )), encoding="utf-8")
        empty_pins_ev = {
            "schema": SCHEMA,
            "omittedRefs": [],
            "netlist": {
                "version": "2.0.0",
                "components": {
                    "c1": {
                        "props": {
                            "Designator": "J1", "Footprint": "FP1",
                            "Device": "DEV1", "Unique ID": "UID1", "Convert to PCB": "yes",
                        },
                        "pinInfoMap": {},
                    }
                },
            },
        }
        req_nopad = check_pcb_sync(empty_pins_ev, self.project)
        self.assertEqual((req_nopad["status"], req_nopad["exitCode"]), ("unknown", 2))


if __name__ == "__main__":
    unittest.main()

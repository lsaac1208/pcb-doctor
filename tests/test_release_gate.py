"""Single-fault regressions using only redistributable fixtures from the repository."""
import copy
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from pcb_doctor.pcb_sync import check_pcb_sync, inspect_project_pcb
from pcb_doctor.preorder import clean_cpl, run_preorder
from pcb_doctor.repair import fix, schematic_digest
from pcb_doctor.rules import audit


DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo-board"
PROJECT = next((DEMO / "project").glob("*.eprj3"))
CPL = DEMO / "cpl-basis-utf16.csv"
ORDER = DEMO / "bom-basis.csv"
GERBER = DEMO / "gerber.zip"


def load(name):
    return json.loads((DEMO / name).read_text(encoding="utf8"))


def component(evidence, ref):
    return next(c for c in evidence["netlist"]["components"].values() if c["props"]["Designator"] == ref)


class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.basis = load("basis.json")
        self.dnp = load("r2-dnp.json")

    def order(self, **kwargs):
        options = dict(project_path=PROJECT, cpl_path=CPL, bom_path=ORDER, gerber_path=GERBER)
        options.update(kwargs)
        return run_preorder(self.basis, **options)

    def repack(self, change=None, remove_probe=False, layers=()):
        dest = self.root / "board.zip"
        with zipfile.ZipFile(GERBER) as src, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
            for name in src.namelist():
                data = src.read(name)
                if name == "FlyingProbeTesting.json":
                    if remove_probe:
                        continue
                    if change:
                        obj = json.loads(data)
                        change(obj)
                        data = json.dumps(obj).encode()
                out.writestr(name, data)
            for layer in layers:
                data = src.read("Gerber_TopLayer.GTL").replace(b"Layer: TopLayer", f"Layer: InnerLayer{layer}".encode())
                out.writestr("InnerLayer%d.G%d" % (layer, layer), data)
        return dest

    def copy_project(self):
        return shutil.copytree(PROJECT.parent, self.root / "project") / PROJECT.name

    def test_full_gate_requires_all_inputs_and_reads_the_design_once(self):
        with patch("pcb_doctor.preorder.inspect_project_pcb", wraps=inspect_project_pcb) as inspect:
            result = self.order(require_full=True)
        inspect.assert_called_once()
        self.assertTrue(result["orderVerified"])
        for key, stage in (("project_path", "pcb-sync"), ("cpl_path", "pack-check"),
                           ("bom_path", "order-bom"), ("gerber_path", "gerber")):
            with self.subTest(missing=key):
                partial = self.order(require_full=True, **{key: None})
                self.assertEqual(partial["status"], "unknown")
                self.assertFalse(partial["orderVerified"])
                self.assertEqual(partial["missingStages"], [stage])
                self.assertIn("ORDER-COVERAGE", [c["id"] for c in partial["checks"]])
        failed = run_preorder(self.dnp, require_full=True)
        self.assertEqual(failed["status"], "fail")
        self.assertFalse(failed["orderVerified"])

    def test_every_missing_connected_schematic_pin_is_detected(self):
        for row in self.basis["netlist"]["components"].values():
            ref = row["props"]["Designator"]
            for key, pin in row["pinInfoMap"].items():
                if pin["net"]:
                    with self.subTest(ref=ref, pin=key):
                        e = copy.deepcopy(self.basis)
                        del component(e, ref)["pinInfoMap"][key]
                        result = check_pcb_sync(e, PROJECT)
                        self.assertEqual(result["status"], "fail")
                        self.assertIn(f"PCB-SYNC-PIN-{ref}.{pin['number']}", [c["id"] for c in result["checks"]])
        component(self.basis, "J2")["pinInfoMap"] = {}
        self.assertEqual(self.order()["status"], "fail")

    def test_full_order_binds_device_instance_and_footprint_even_with_unchanged_nets(self):
        props = component(self.basis, "R2")["props"]
        for key in ("Device", "Unique ID", "Footprint"):
            original = props[key]
            for value, verdict in (("different-id", "fail"), ("", "unknown")):
                with self.subTest(key=key, value=value):
                    props[key] = value
                    report = self.order(require_full=True)
                    self.assertEqual(report["status"], verdict)
                    self.assertEqual(report["stages"]["pcb-sync"]["status"], verdict)
                    self.assertFalse(report["orderVerified"])
                    self.assertTrue(any(c["target"].get("designator") == "R2"
                                        for c in report["checks"] if c["status"] == verdict))
            props[key] = original

    def test_probe_identity_uses_population_nets_and_positions(self):
        for name, change in (
            ("ref", lambda x: x["components"]["rows"][0].__setitem__(1, "FOREIGN1")),
            ("net", lambda x: x["pins"]["rows"][0].__setitem__(6, "OTHER_NET")),
            ("coordinate", lambda x: x["components"]["rows"][0].__setitem__(3, 100)),
            ("missing pin", lambda x: x["pins"]["rows"].pop(0)),
        ):
            with self.subTest(field=name):
                report = self.order(gerber_path=self.repack(change))
                self.assertEqual(report["status"], "fail")
                self.assertEqual(report["stages"]["gerber"]["status"], "fail")
                self.assertFalse(report["orderVerified"])
        for path in (self.repack(remove_probe=True),):
            self.assertEqual(self.order(gerber_path=path)["status"], "unknown")
        damaged = self.repack(lambda x: x["components"].update(fields=["COMPONENT_NAME"]))
        self.assertEqual(self.order(gerber_path=damaged)["status"], "unknown")

    def test_probe_counts_unique_contacts_and_includes_isolated_pads(self):
        report = self.order()
        checks = {c["id"]: c for c in report["checks"]}
        self.assertEqual(checks["GERBER-BOARD"]["evidence"]["pinCount"], 46)
        self.assertEqual(checks["GERBER-PADS"]["evidence"]["compared"], 55)

        def extra(doc):
            pins = doc["pins"]["rows"]
            pins.append(pins[0].copy())
            pins[-1][1] = "C1_999"

        def change_nc(doc):
            pin = next(p for p in doc["pins"]["rows"] if p[1] == "J1_A6")
            pin[6] = "GND"

        def drop_nc(doc):
            pins = doc["pins"]["rows"]
            pins[:] = [r for r in pins if r[1] != "J1_A6"]

        for mutation in (extra, change_nc, drop_nc):
            with self.subTest(case=mutation.__name__):
                result = self.order(gerber_path=self.repack(mutation))
                self.assertEqual(result["verificationScope"]["gerberIdentity"], "fail")
                self.assertFalse(result["orderVerified"])

    def test_missing_native_zero_angle_is_not_proof_of_zero(self):
        project = self.copy_project()
        pcb = project.parent / "pcb/PCB1.epcb2"
        lines = pcb.read_text(encoding="utf-8").splitlines(keepends=True)
        lines = [s.replace(',"angle":0,', ',') if '"type":"COMPONENT"' in s else s for s in lines]
        pcb.write_text("".join(lines), encoding="utf-8")
        result = self.order(project_path=project, require_full=True)
        self.assertEqual(result["status"], "unknown")
        self.assertEqual(result["verificationScope"]["pcbOrientation"], "unknown")
        self.assertFalse(result["orderVerified"])

    def test_stackup_uses_enabled_inner_copper_only(self):
        project = self.copy_project()
        pcb = project.parent / "pcb/PCB1.epcb2"
        raw = pcb.read_text(encoding="utf-8")
        for n in (1, 2):
            raw = raw.replace(f'"layerName":"Inner{n}","use":false', f'"layerName":"Inner{n}","use":true')
        pcb.write_text(raw, encoding="utf-8")
        for layers in ((), (1,), (2,), (1, 2, 3)):
            with self.subTest(layers=layers):
                report = self.order(project_path=project, gerber_path=self.repack(layers=layers))
                self.assertEqual(report["stages"]["gerber"]["status"], "fail")
        report = self.order(project_path=project, gerber_path=self.repack(layers=(1, 2)))
        self.assertTrue(report["orderVerified"])

    def test_order_coverage_and_position_when_no_reference_file(self):
        self.assertTrue(self.order()["orderVerified"])
        partial = self.order(bom_path=None)
        self.assertEqual(partial["completeness"], "partial")
        self.assertIn("order-bom", partial["missingStages"])
        self.assertFalse(partial["orderVerified"])
        moved = self.root / "moved.csv"
        moved.write_bytes(CPL.read_bytes().decode("utf-16").replace("18.288mm", "38.288mm", 1).encode("utf-16"))
        r = self.order(cpl_path=moved)
        self.assertEqual(r["status"], "fail")
        self.assertTrue(any(c["target"].get("designator") == "C1" and c["status"] == "fail"
                            for c in r["checks"]))

    def test_single_fabrication_file_mixups_do_not_pass_with_valid_probe_and_copper(self):
        with zipfile.ZipFile(GERBER) as source:
            original = {name: source.read(name) for name in source.namelist()}
        outline = "Gerber_BoardOutlineLayer.GKO"
        drill = "Drill_PTH_Through.DRL"
        via = "Drill_PTH_Through_Via.DRL"
        lower = "Gerber_BottomSolderMaskLayer.GBS"
        cases = (
            (outline, original[outline].replace(b"X4064000", b"X5064000"), "GERBER-CONTOUR"),
            (drill, original[drill].replace(b"X36.83", b"X56.83", 1), "GERBER-PTH"),
            (drill, original[drill].replace(b"T03C1.10002", b"T03C1.40002"), "GERBER-PTH"),
            (drill, original[drill].replace(b"G85X2.91374", b"G85X2.71374"), "GERBER-PTH"),
            (via, original[via].replace(b"X28.7639", b"X29.7639"), "GERBER-PTH"),
            (lower, original["Gerber_TopSolderMaskLayer.GTS"], "GERBER-BOT-MASK"),
        )
        for name, payload, key in cases:
            with self.subTest(file=name, rule=key):
                self.assertNotEqual(payload, original[name])
                swapped = self.root / "inconsistent.zip"
                with zipfile.ZipFile(swapped, "w") as out:
                    for member, data in original.items():
                        out.writestr(member, payload if name == member else data)
                result = self.order(gerber_path=swapped, require_full=True)
                self.assertEqual(result["verificationScope"]["gerberIdentity"], "pass")
                self.assertFalse(result["orderVerified"])
                self.assertEqual(result["status"], "fail")
                self.assertIn(key, {c["id"] for c in result["checks"] if c["status"] == "fail"})

    def test_copper_pad_disagrees_even_with_original_probe_table(self):
        path = self.root / "modified-copper.zip"
        with zipfile.ZipFile(GERBER) as src, zipfile.ZipFile(path, "w") as output:
            for name in src.namelist():
                data = src.read(name)
                if name.endswith(".GTL"):
                    data = data.replace(b"X1828800Y-912800D03", b"X2828800Y-912800D03")
                output.writestr(name, data)
        report = self.order(gerber_path=path)
        self.assertEqual(report["verificationScope"]["gerberIdentity"], "pass")
        self.assertEqual(report["verificationScope"]["gerberCopperPads"], "fail")
        self.assertFalse(report["orderVerified"])

    def test_stale_material_or_variant_is_never_restored(self):
        plan = audit(self.dnp)["repairPlan"]
        project = self.copy_project()
        sheet = project.parent / "sch/Schematic1/P1.esch2"
        original = sheet.read_bytes()
        for old, new in (("5.1kΩ", "1kΩ"), ("C23186", "C21190"), ("0603WAF5101T5E", "0603WAF1001T5E")):
            with self.subTest(field=old):
                sheet.write_bytes(original.replace(old.encode(), new.encode()))
                out = self.root / old
                self.assertFalse(fix(project, plan, out)["preconditionsPassed"])
                self.assertEqual(fix(project, plan, out, approve=True)["status"], "rejected")
                self.assertFalse(out.exists())
        sheet.write_bytes(original)
        self.dnp["variant"]["value"] = "another-uuid"
        result = fix(project, audit(self.dnp)["repairPlan"], self.root / "other", approve=True)
        self.assertEqual(result["status"], "rejected")

    def test_verify_blocks_unchanged_unrelated_failure(self):
        # A separate fault persists through the proposed restoration, so a clean diff alone is insufficient.
        for snapshot in (self.basis, self.dnp):
            component(snapshot, "C1")["props"]["Voltage Rated"] = "2V"
        self.basis["variant"] = self.dnp["variant"]
        def capture(path, *_):
            return self.dnp if path == PROJECT.resolve() else self.basis
        out = self.root / "failed-verify"
        result = fix(PROJECT, audit(self.dnp)["repairPlan"], out,
                     approve=True, verify=True, collector=capture)
        self.assertNotEqual(result["status"], "pass")
        self.assertTrue(result["edaRechecked"])
        self.assertFalse(result["diff"]["verifiedClean"])
        self.assertFalse(out.exists())
        self.assertNotIn("outputProject", result)

    def test_legacy_unbound_plan_and_stale_wiring_are_refused(self):
        project = self.copy_project()
        self.dnp["schematicSha256"] = schematic_digest(project.parent)
        plan = audit(self.dnp)["repairPlan"]
        out = self.root / "unpublished"
        self.assertTrue(fix(project, plan, out)["preconditionsPassed"])
        legacy = dict(plan)
        del legacy["variantId"]
        self.assertFalse(fix(project, legacy, out, approve=True)["preconditionsPassed"])
        changed = copy.deepcopy(self.dnp)
        component(changed, "R1")["pinInfoMap"]["1"]["net"] = "EDIT"
        result = fix(project, plan, out, approve=True, verify=True, collector=lambda *_: changed)
        self.assertFalse(result["preconditionsPassed"])
        sheet = project.parent / "sch/Schematic1/P1.esch2"
        sheet.write_bytes(sheet.read_bytes().replace(b"CC1", b"MOVED"))
        self.assertFalse(fix(project, plan, out, approve=True)["preconditionsPassed"])
        self.assertFalse(out.exists())

    def test_cleaning_never_replaces_a_concurrently_created_file(self):
        target = self.root / "output.csv"
        link = os.link

        def publish(source, dest):
            target.write_bytes(b"reserved")
            return link(source, dest)

        with patch("pcb_doctor.preorder.os.link", side_effect=publish) as create:
            result = clean_cpl(self.dnp, CPL, target, approve=True, project_path=PROJECT)
        create.assert_called_once()
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(target.read_bytes(), b"reserved")
        self.assertEqual(list(self.root.iterdir()), [target])

    def test_cpl_cleanup_does_not_publish_partial_or_replace_existing(self):
        rows = CPL.read_bytes().decode("utf-16").splitlines(keepends=True)
        bad = self.root / "missing.csv"
        bad.write_bytes("".join(r for r in rows if not r.startswith('"C1"')).encode("utf-16"))
        target = self.root / "output.csv"
        for approve in (False, True):
            result = clean_cpl(self.dnp, bad, target, approve=approve, project_path=PROJECT)
            self.assertFalse(result["preconditionsPassed"])
            self.assertFalse(target.exists())
        target.write_bytes(b"existing output")
        for path in (CPL, bad):
            r = clean_cpl(self.dnp, path, target, approve=True, project_path=PROJECT)
            self.assertEqual(r["status"], "rejected")
            self.assertEqual(target.read_bytes(), b"existing output")

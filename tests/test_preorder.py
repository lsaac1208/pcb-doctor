"""Pre-order gate: Gerber ZIP completeness, isolated CPL cleanup, merged report."""

import hashlib
import json
import stat
import sys
import tempfile
import unittest
import zipfile
from html.parser import HTMLParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_doctor.pack_check import check_production_pack
from pcb_doctor.pcb_sync import inspect_project_pcb
from pcb_doctor.preorder import (
    GERBER_RULE_ID,
    PREORDER_SCHEMA,
    check_gerber_archive,
    clean_cpl,
    run_preorder,
)
from pcb_doctor.report_html import render_html_report


DEMO = ROOT / "examples" / "demo-board"
PROJ = DEMO / "project" / "PCB Doctor USB-C Power Demo.eprj3"
BASIS_PATH = DEMO / "basis.json"
DNP_PATH = DEMO / "r2-dnp.json"
CPL = DEMO / "cpl-basis-utf16.csv"
GERBER = DEMO / "gerber.zip"
OTHER_REFS = ("C1", "C2", "C3", "C4", "J1", "U1", "R3", "LED1", "R4", "LED2", "J2")

GERBER_BYTES = b"G04 demo*\n%FSLAX46Y46*%\n%MOMM*%\n%ADD10C,0.25*%\nD10*\nX0Y0D02*\nX1000Y0D01*\nM02*\n"
DRILL_BYTES = b"M48\nMETRIC,LZ\nT01C0.30000\n%\nT01\nX10Y10\nM30\n"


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


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def assert_html(testcase, report):
    page = render_html_report(report)
    testcase.assertIn("<!DOCTYPE html>", page)
    testcase.assertIn(PREORDER_SCHEMA, page)
    parser = _Balance()
    parser.feed(page)
    parser.close()
    testcase.assertEqual(parser.errors, [])
    return page


def write_zip(directory, name, members):
    path = Path(directory) / name
    with zipfile.ZipFile(path, "w") as archive:
        for member_name, payload in members.items():
            archive.writestr(member_name, payload)
    return path


def standard_members(**overrides):
    members = {
        "board-F_Cu.gbr": GERBER_BYTES,
        "board-B_Cu.gbr": GERBER_BYTES,
        "board-F_Mask.gbr": GERBER_BYTES,
        "board-B_Mask.gbr": GERBER_BYTES,
        "board-Edge_Cuts.gbr": GERBER_BYTES,
        "board-F_SilkS.gbr": GERBER_BYTES,
        "board.drl": DRILL_BYTES,
    }
    members.update(overrides)
    return members


def rebuild_demo(directory, *, drop=(), replace=None):
    replace = replace or {}
    path = Path(directory) / "modified.zip"
    with zipfile.ZipFile(GERBER) as source, zipfile.ZipFile(path, "w") as target:
        for info in source.infolist():
            if info.filename in drop:
                continue
            target.writestr(info.filename, replace.get(info.filename, source.read(info)))
    return path


def patch_sizes(path, declared):
    data = bytearray(path.read_bytes())
    cursor = 0
    found = False
    while True:
        index = data.find(b"PK\x01\x02", cursor)
        if index < 0:
            break
        data[index + 24:index + 28] = int(declared).to_bytes(4, "little")
        found = True
        cursor = index + 4
    if not found:
        raise AssertionError("central directory missing")
    path.write_bytes(data)


def encrypt_flag(path):
    data = bytearray(path.read_bytes())

    def mark(signature, flag_at):
        cursor = 0
        while True:
            index = data.find(signature, cursor)
            if index < 0:
                return
            flags = int.from_bytes(data[index + flag_at:index + flag_at + 2], "little") | 0x1
            data[index + flag_at:index + flag_at + 2] = flags.to_bytes(2, "little")
            cursor = index + 4

    mark(b"PK\x03\x04", 6)
    mark(b"PK\x01\x02", 8)
    path.write_bytes(data)


class GerberArchiveTests(unittest.TestCase):
    def test_demo_board_archive_passes(self):
        report = check_gerber_archive(GERBER)
        self.assertEqual(report["schema"], PREORDER_SCHEMA)
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["healthScore"], 100)
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["summary"]["unknown"], 0)
        self.assertGreaterEqual(report["summary"]["totalChecks"], 7)
        self.assertTrue(report["checks"])
        self.assertTrue(all(item["ruleId"] == GERBER_RULE_ID for item in report["checks"]))
        self.assertEqual(GERBER_RULE_ID, "R-GERBER-PACK")
        page = assert_html(self, report)
        self.assertIn("R-GERBER-PACK", page)
        self.assertIn("已覆盖检查通过", page)

    def test_kicad_and_altium_names_pass(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            kicad = write_zip(root, "kicad.zip", {
                "fab/board-F_Cu.gbr": GERBER_BYTES,
                "fab/board-B_Cu.gbr": GERBER_BYTES,
                "fab/board-F_Mask.gbr": GERBER_BYTES,
                "fab/board-B_Mask.gbr": GERBER_BYTES,
                "fab/board-Edge_Cuts.gbr": GERBER_BYTES,
                "fab/board-F_SilkS.gbr": GERBER_BYTES,
                "fab/board.xln": DRILL_BYTES,
            })
            altium = write_zip(root, "altium.zip", {
                "board.GTL": GERBER_BYTES,
                "board.GBL": GERBER_BYTES,
                "board.GTS": GERBER_BYTES,
                "board.GBS": GERBER_BYTES,
                "board.GM1": GERBER_BYTES,
                "board.GTO": GERBER_BYTES,
                "ncdrill.txt": DRILL_BYTES,
            })
            layered = write_zip(root, "layers.zip", {
                "TopLayer.gbr": GERBER_BYTES,
                "BottomLayer.gbr": GERBER_BYTES,
                "board-F_Mask.gbr": GERBER_BYTES,
                "board-B_Mask.gbr": GERBER_BYTES,
                "BoardOutline.gbr": GERBER_BYTES,
                "F_Silk.gbr": GERBER_BYTES,
                "board.drl": DRILL_BYTES,
            })
            for path in (kicad, altium, layered):
                report = check_gerber_archive(path)
                self.assertEqual((path.name, report["status"], report["healthScore"]), (path.name, "pass", 100), report["checks"])

    def test_solder_mask_name_does_not_count_as_copper(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = write_zip(Path(temporary), "mask-only.zip", {
                "Gerber_TopSolderMaskLayer.GTS": GERBER_BYTES,
                "Gerber_BottomLayer.GBL": GERBER_BYTES,
                "Gerber_BottomSolderMaskLayer.GBS": GERBER_BYTES,
                "Gerber_BoardOutlineLayer.GKO": GERBER_BYTES,
                "Gerber_TopSilkscreenLayer.GTO": GERBER_BYTES,
                "Drill_PTH_Through.DRL": DRILL_BYTES,
            })
            report = check_gerber_archive(path)
            self.assertEqual(report["status"], "fail")
            copper = next(item for item in report["checks"] if item["id"] == "GERBER-TOP-CU")
            self.assertEqual(copper["status"], "fail")
            self.assertEqual(copper["severity"], "critical")

    def test_missing_outline_drill_and_silk(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            no_outline = rebuild_demo(root, drop={"Gerber_BoardOutlineLayer.GKO"})
            outline = check_gerber_archive(no_outline)
            self.assertEqual(outline["status"], "fail")
            self.assertEqual(outline["healthScore"], 75)
            self.assertEqual(
                next(item["status"] for item in outline["checks"] if item["id"] == "GERBER-OUTLINE"),
                "fail",
            )

            no_drill = rebuild_demo(root, drop={
                "Drill_PTH_Through.DRL",
                "Drill_NPTH_Through.DRL",
                "Drill_PTH_Through_Via.DRL",
            })
            drill = check_gerber_archive(no_drill)
            self.assertEqual(drill["status"], "fail")
            failed = next(item for item in drill["checks"] if item["id"] == "GERBER-DRILL")
            self.assertEqual(failed["status"], "fail")
            self.assertIn("钻孔", failed["message"])

            no_silk = rebuild_demo(root, drop={"Gerber_TopSilkscreenLayer.GTO"})
            silk = check_gerber_archive(no_silk)
            self.assertEqual(silk["status"], "fail")
            self.assertEqual(silk["healthScore"], 90)
            warning = next(item for item in silk["checks"] if item["id"] == "GERBER-TOP-SILK")
            self.assertEqual((warning["status"], warning["severity"]), ("fail", "warning"))

    def test_empty_and_fake_gerber_content_fail(self):
        with tempfile.TemporaryDirectory() as temporary:
            empty = rebuild_demo(Path(temporary), replace={"Gerber_TopLayer.GTL": b""})
            text = rebuild_demo(Path(temporary), replace={"Gerber_TopLayer.GTL": b"this is a plain text file\n"})
            for path in (empty, text):
                report = check_gerber_archive(path)
                self.assertEqual(report["status"], "fail")
                copper = next(item for item in report["checks"] if item["id"] == "GERBER-TOP-CU")
                self.assertEqual(copper["status"], "fail")
                self.assertEqual(copper["severity"], "critical")
                self.assertLess(report["healthScore"], 100)

    def test_zip_slip_encryption_bomb_and_corrupt_archives(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "escaped.GTL"
            slip = write_zip(root, "slip.zip", {
                "../escaped.GTL": GERBER_BYTES,
                "board.GBL": GERBER_BYTES,
            })
            nested = write_zip(root, "nested.zip", {"fab/../../escaped.GTL": GERBER_BYTES})
            absolute = write_zip(root, "absolute.zip", {"/tmp/escaped.GTL": GERBER_BYTES})
            windows = write_zip(root, "windows.zip", {"..\\escaped.GTL": GERBER_BYTES})
            for path in (slip, nested, absolute, windows):
                report = check_gerber_archive(path)
                self.assertIn(report["status"], {"fail", "unknown"})
                self.assertNotEqual(report["status"], "pass")
                self.assertLess(report["healthScore"], 100)
                self.assertFalse(outside.exists())

            corrupt = root / "corrupt.zip"
            corrupt.write_bytes(b"PK\x03\x04this is not a zip")
            empty = root / "empty.zip"
            empty.write_bytes(b"")
            missing = root / "missing.zip"
            for path in (corrupt, empty, missing):
                report = check_gerber_archive(path)
                self.assertEqual(report["status"], "unknown")
                self.assertLessEqual(report["healthScore"], 85)
                assert_html(self, report)

            encrypted = write_zip(root, "encrypted.zip", standard_members())
            encrypt_flag(encrypted)
            secret = check_gerber_archive(encrypted)
            self.assertEqual(secret["status"], "unknown")
            self.assertIn("加密", secret["checks"][0]["message"])

            bomb = write_zip(root, "bomb.zip", {"board.GTL": GERBER_BYTES})
            patch_sizes(bomb, 17 * 1024 * 1024)
            hostile = check_gerber_archive(bomb)
            self.assertIn(hostile["status"], {"fail", "unknown"})
            self.assertNotEqual(hostile["status"], "pass")

    def test_symlink_member_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "link.zip"
            info = zipfile.ZipInfo("board.GTL")
            info.external_attr = stat.S_IFLNK << 16
            info.compress_type = zipfile.ZIP_STORED
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr(info, b"target")
            report = check_gerber_archive(path)
            self.assertEqual(report["status"], "fail")
            self.assertIn("符号链接", report["checks"][0]["message"])

    def test_multi_role_filename_header_only_and_bzip2_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # Single filename trying to satisfy multiple roles must not pass.
            ambiguous = write_zip(root, "multi-role.zip", {
                "f_cu_b_cu_f_mask_b_mask_edge_cuts.gbr": GERBER_BYTES,
                "board.drl": DRILL_BYTES,
            })
            ambiguous_report = check_gerber_archive(ambiguous)
            self.assertEqual(ambiguous_report["status"], "fail")
            self.assertEqual(
                next(item["status"] for item in ambiguous_report["checks"] if item["id"] == "GERBER-TOP-CU"),
                "fail",
            )

            # EOF-only or header-only Gerber and hole-less drill must fail.
            eof_only = write_zip(root, "eof-only.zip", standard_members(**{"board-F_Cu.gbr": b"M02*\n"}))
            self.assertEqual(check_gerber_archive(eof_only)["status"], "fail")
            no_draw = write_zip(root, "no-draw.zip", standard_members(**{
                "board-F_Cu.gbr": b"%FSLAX46Y46*%\n%MOMM*%\nM02*\n",
            }))
            self.assertEqual(check_gerber_archive(no_draw)["status"], "fail")
            no_holes = write_zip(root, "no-holes.zip", standard_members(**{
                "board.drl": b"M48\nMETRIC,LZ\n%\nM30\n",
            }))
            self.assertEqual(check_gerber_archive(no_holes)["status"], "fail")

            # BZIP2 compression must be rejected before unbounded decompression.
            bzip_path = root / "bzip2.zip"
            with zipfile.ZipFile(bzip_path, "w", compression=zipfile.ZIP_BZIP2) as archive:
                for member_name, payload in standard_members().items():
                    archive.writestr(member_name, payload)
            bzip_report = check_gerber_archive(bzip_path)
            self.assertEqual(bzip_report["status"], "fail")
            self.assertIn("压缩算法", bzip_report["checks"][0]["message"])


class CleanCplTests(unittest.TestCase):
    def setUp(self):
        self.basis = load(BASIS_PATH)
        self.dnp = load(DNP_PATH)

    def test_dry_run_removes_nothing_on_disk(self):
        before = CPL.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "nested" / "cleaned.csv"
            result = clean_cpl(self.dnp, CPL, destination, approve=False, project_path=PROJ)
            self.assertEqual(result["status"], "dry-run")
            self.assertTrue(result["preconditionsPassed"])
            self.assertEqual(result["encoding"], "utf-16-le")
            self.assertEqual(result["keptCount"], 12)
            self.assertEqual(CPL.read_bytes(), before)
            self.assertEqual(result["sourceSha256Before"], hashlib.sha256(before).hexdigest())
            self.assertEqual(
                [(item["line"], item["designator"]) for item in result["removedRows"]],
                [(8, "R2")],
            )
            self.assertIn("不装配", result["removedRows"][0]["reason"])
            self.assertFalse(destination.exists())
            self.assertFalse(destination.parent.exists())

    def test_approve_strips_r2_and_keeps_utf16_tab(self):
        pcb = inspect_project_pcb(PROJ)
        before_report = check_production_pack(self.dnp, CPL, pcb_data=pcb)
        self.assertEqual((before_report["status"], before_report["healthScore"]), ("fail", 50))
        source_bytes = CPL.read_bytes()
        source_text = source_bytes.decode("utf-16")
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "out" / "cleaned.csv"
            result = clean_cpl(self.dnp, CPL, destination, approve=True, project_path=PROJ)
            self.assertEqual(result["status"], "pass")
            self.assertTrue(result["preconditionsPassed"])
            self.assertTrue(result["sourceUnchanged"])
            self.assertEqual(result["sourceSha256Before"], hashlib.sha256(source_bytes).hexdigest())
            self.assertEqual(CPL.read_bytes(), source_bytes)
            self.assertEqual((result["afterReport"]["status"], result["afterReport"]["healthScore"]), ("pass", 100))
            self.assertEqual(result["outputPath"], str(destination))
            payload = destination.read_bytes()
            self.assertEqual(result["outputSha256"], hashlib.sha256(payload).hexdigest())
            self.assertTrue(payload.startswith(b"\xff\xfe"))
            self.assertEqual(payload[:4], b"\xff\xfeD\x00")
            text = payload.decode("utf-16")
            self.assertNotIn("\n", text.replace("\r\n", ""))
            self.assertIn("\t", text.splitlines()[0])
            kept = [line for index, line in enumerate(source_text.splitlines(), 1) if index != 8]
            self.assertEqual(text.splitlines(), kept)
            self.assertTrue(text.endswith("\r\n"))
            self.assertFalse(any(line.startswith('"R2"') for line in text.splitlines()))
            self.assertTrue(any(line.startswith('"R1"') for line in text.splitlines()))
            names = [path.name for path in destination.parent.iterdir()]
            self.assertEqual(names, ["cleaned.csv"])

    def test_clean_board_and_rotation_are_not_rewritten(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "unused.csv"
            clean = clean_cpl(self.basis, CPL, destination, approve=True, project_path=PROJ)
            self.assertEqual(clean["status"], "rejected")
            self.assertFalse(clean["preconditionsPassed"])
            self.assertFalse(destination.exists())
            self.assertIn("无需清洗", clean["message"])

            raw = CPL.read_bytes()
            text = raw.decode("utf-16")
            lines = text.splitlines()
            self.assertIn('"R1"', lines[6])
            lines[6] = lines[6].replace('\t"0"\t"Yes"', '\t"90"\t"Yes"', 1)
            drifted = root / "drift.csv"
            drifted.write_bytes(b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le"))
            drifted_out = root / "drift-out.csv"
            refused = clean_cpl(self.basis, drifted, drifted_out, approve=True, project_path=PROJ)
            self.assertEqual(refused["status"], "rejected")
            self.assertFalse(refused["preconditionsPassed"])
            self.assertFalse(drifted_out.exists())
            self.assertIn("R-CPL-PLACEMENT", refused["message"])
            self.assertIn("未写出", refused["message"])

    def test_ghost_designator_is_removed(self):
        text = CPL.read_bytes().decode("utf-16")
        ghost = text.splitlines()[7].replace('"R2"', '"U6"', 1)
        self.assertTrue(text.endswith("\r\n"))
        payload = text + ghost + "\r\n"
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "with-u6.csv"
            source.write_bytes(b"\xff\xfe" + payload.encode("utf-16-le"))
            destination = Path(temporary) / "cleaned.csv"
            preview = clean_cpl(self.basis, source, destination, approve=False)
            self.assertEqual(
                [(item["line"], item["designator"]) for item in preview["removedRows"]],
                [(15, "U6")],
            )
            self.assertIn("幽灵", preview["removedRows"][0]["reason"])
            result = clean_cpl(self.basis, source, destination, approve=True, project_path=PROJ)
            self.assertEqual((result["status"], result["afterReport"]["healthScore"]), ("pass", 100))
            cleaned = destination.read_bytes().decode("utf-16")
            self.assertFalse(any(line.startswith('"U6"') for line in cleaned.splitlines()))
            self.assertTrue(any(line.startswith('"R2"') for line in cleaned.splitlines()))
            self.assertEqual(source.read_bytes(), b"\xff\xfe" + payload.encode("utf-16-le"))

    def test_encoding_and_newline_are_preserved(self):
        body = "Designator\tMid X\tMid Y\tLayer\tRotation\r\nR1\t1mm\t2mm\tTop\t0\r\nR2\t3mm\t4mm\tTop\t90\r\n"
        body += "".join(f"{ref}\t0mm\t0mm\tTop\t0\r\n" for ref in OTHER_REFS)
        cases = {
            "utf-16-le": b"\xff\xfe" + body.encode("utf-16-le"),
            "utf-16-be": b"\xfe\xff" + body.encode("utf-16-be"),
            "utf-8-sig": body.replace("\r\n", "\n").encode("utf-8-sig"),
            "utf-8": body.replace("\r\n", "\n").encode("utf-8"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for encoding, raw in cases.items():
                source = root / f"{encoding}.csv"
                source.write_bytes(raw)
                destination = root / f"{encoding}-out.csv"
                result = clean_cpl(self.dnp, source, destination, approve=True)
                self.assertTrue(result["preconditionsPassed"], result["message"])
                self.assertEqual(result["encoding"], encoding)
                written = destination.read_bytes()
                if encoding == "utf-16-le":
                    self.assertTrue(written.startswith(b"\xff\xfe"))
                    text = written.decode("utf-16")
                    self.assertIn("\r\n", text)
                elif encoding == "utf-16-be":
                    self.assertTrue(written.startswith(b"\xfe\xff"))
                    text = written.decode("utf-16")
                elif encoding == "utf-8-sig":
                    self.assertTrue(written.startswith(b"\xef\xbb\xbf"))
                    text = written.decode("utf-8-sig")
                    self.assertNotIn("\r", text)
                else:
                    self.assertFalse(written.startswith(b"\xef\xbb\xbf"))
                    text = written.decode("utf-8")
                    self.assertNotIn("\r", text)
                self.assertIn("\t", text.splitlines()[0])
                self.assertFalse(any(line.startswith("R2") for line in text.splitlines()))
                self.assertTrue(any(line.startswith("R1") for line in text.splitlines()))
                self.assertEqual(source.read_bytes(), raw)

    def test_invalid_evidence_and_coordinates_do_not_write(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "out.csv"
            fake = clean_cpl(
                {"basisBom": "not,a,bom\n", "effectiveBom": "still,not\n", "omittedRefs": []},
                CPL, destination, approve=True,
            )
            self.assertEqual(fake["status"], "rejected")
            self.assertFalse(fake["preconditionsPassed"])
            self.assertFalse(destination.exists())

            preview = clean_cpl({"omittedRefs": []}, CPL, destination, approve=False)
            self.assertEqual(preview["status"], "dry-run")
            self.assertFalse(preview["preconditionsPassed"])
            self.assertFalse(destination.exists())

            text = CPL.read_bytes().decode("utf-16")
            lines = text.splitlines()
            lines[6] = lines[6].replace('\t"13.716mm"\t', '\t"nope"\t', 1)
            broken = root / "broken.csv"
            broken.write_bytes(b"\xff\xfe" + ("\r\n".join(lines) + "\r\n").encode("utf-16-le"))
            refused = clean_cpl(self.basis, broken, destination, approve=True)
            self.assertEqual(refused["status"], "rejected")
            self.assertFalse(destination.exists())
            self.assertIn("非法", refused["message"])

    def test_symlink_overwrite_and_project_directory_are_refused(self):
        source_bytes = CPL.read_bytes()
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            copied = root / "source.csv"
            copied.write_bytes(source_bytes)
            destination = root / "out.csv"

            source_link = root / "source-link.csv"
            source_link.symlink_to(copied)
            linked_source = clean_cpl(self.dnp, source_link, destination, approve=True)
            self.assertEqual(linked_source["status"], "rejected")
            self.assertFalse(destination.exists())

            target = root / "existing.csv"
            target.write_bytes(b"keep-me")
            output_link = root / "output-link.csv"
            output_link.symlink_to(target)
            linked_output = clean_cpl(self.dnp, copied, output_link, approve=True)
            self.assertEqual(linked_output["status"], "rejected")
            self.assertEqual(target.read_bytes(), b"keep-me")

            dangling = root / "dangling.csv"
            dangling.symlink_to(root / "missing.csv")
            dangling_result = clean_cpl(self.dnp, copied, dangling, approve=False)
            self.assertEqual(dangling_result["status"], "dry-run")
            self.assertFalse(dangling_result["preconditionsPassed"])
            self.assertTrue(dangling.is_symlink())

            overwritten = clean_cpl(self.dnp, copied, copied, approve=True)
            self.assertEqual(overwritten["status"], "rejected")
            self.assertEqual(copied.read_bytes(), source_bytes)

            project = root / "project"
            project.mkdir()
            index = project / "Board.eprj3"
            index.write_text("{}", encoding="utf-8")
            inside = project / "pcb" / "placed.csv"
            contained = clean_cpl(self.dnp, copied, inside, approve=True, project_path=index)
            self.assertEqual(contained["status"], "rejected")
            self.assertFalse(inside.exists())
            self.assertIn("源工程目录", contained["message"])

            escaped = root / "alias"
            escaped.symlink_to(project, target_is_directory=True)
            via_parent = clean_cpl(self.dnp, copied, escaped / "placed.csv", approve=True, project_path=project)
            self.assertEqual(via_parent["status"], "rejected")
            self.assertFalse((project / "placed.csv").exists())

            folder = root / "directory-output"
            folder.mkdir()
            not_a_file = clean_cpl(self.dnp, copied, folder, approve=True)
            self.assertEqual(not_a_file["status"], "rejected")
            self.assertEqual(list(folder.iterdir()), [])
            self.assertEqual(copied.read_bytes(), source_bytes)


class PreorderTests(unittest.TestCase):
    def test_basis_bundle_passes(self):
        report = run_preorder(
            load(BASIS_PATH),
            project_path=PROJ,
            bom_path=DEMO / "bom-basis.csv",
            cpl_path=CPL,
            gerber_path=GERBER,
        )
        self.assertEqual(report["schema"], PREORDER_SCHEMA)
        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
        self.assertEqual(set(report["stages"]), {"audit", "pcb-sync", "order-bom", "pack-check", "gerber"})
        self.assertEqual(report["completeness"], "full")
        self.assertEqual(report["missingStages"], [])
        for stage in report["stages"].values():
            self.assertEqual((stage["status"], stage["healthScore"]), ("pass", 100))
        self.assertEqual(report["summary"]["failed"], 0)
        self.assertEqual(report["summary"]["unknown"], 0)
        identifiers = [item["id"] for item in report["checks"]]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        self.assertTrue(any(item["ruleId"] == GERBER_RULE_ID for item in report["checks"]))
        page = assert_html(self, report)
        self.assertIn("已覆盖检查通过", page)
        self.assertIn("R-GERBER-PACK", page)
        self.assertIn("发单核验通过", page)
        self.assertNotIn("整单未核验", page)

    def test_audit_only_bundle_is_partial(self):
        report = run_preorder(load(BASIS_PATH))
        self.assertEqual((report["status"], report["healthScore"]), ("pass", 100))
        self.assertEqual(set(report["stages"]), {"audit"})
        self.assertEqual(report["completeness"], "partial")
        self.assertEqual(report["missingStages"], ["pcb-sync", "order-bom", "pack-check", "gerber"])
        self.assertEqual(report["stages"]["audit"]["status"], "pass")
        page = assert_html(self, report)
        self.assertIn("局部通过，整单未核验", page)
        self.assertIn('class="badge badge-unknown">PARTIAL', page)
        self.assertNotIn('class="gauge-band">通过区间', page)
        self.assertNotIn("证据支持放行", page)

    def test_r2_dnp_bundle_fails_and_renders(self):
        report = run_preorder(
            load(DNP_PATH),
            project_path=PROJ,
            cpl_path=CPL,
            gerber_path=GERBER,
        )
        self.assertEqual(report["status"], "fail")
        self.assertEqual(report["healthScore"], 25)
        failed = {item["ruleId"] for item in report["checks"] if item["status"] == "fail"}
        self.assertTrue({"R-USBC-CC", "R-CPL-DNP", "R-CPL-SYNC"} <= failed)
        self.assertEqual(report["stages"]["audit"]["status"], "fail")
        self.assertEqual(report["stages"]["pack-check"]["status"], "fail")
        self.assertEqual(report["stages"]["gerber"]["status"], "pass")
        self.assertEqual(report["stages"]["pcb-sync"]["status"], "pass")
        self.assertTrue(report["repairPlan"]["applicable"])
        self.assertEqual(report["summary"]["fixableCount"], 1)
        identifiers = [item["id"] for item in report["checks"]]
        self.assertEqual(len(identifiers), len(set(identifiers)))
        page = assert_html(self, report)
        self.assertIn("存在未通过项", page)
        self.assertIn("R-USBC-CC", page)
        self.assertIn("R-CPL-DNP", page)
        self.assertIn("R-CPL-SYNC", page)

    def test_unreadable_optional_stage_stays_unknown(self):
        with tempfile.TemporaryDirectory() as temporary:
            missing = Path(temporary) / "missing.zip"
            report = run_preorder(load(BASIS_PATH), gerber_path=missing)
            self.assertEqual(report["status"], "unknown")
            self.assertEqual(report["stages"]["audit"]["status"], "pass")
            self.assertEqual(report["stages"]["gerber"]["status"], "unknown")
            self.assertNotIn("pcb-sync", report["stages"])
            self.assertNotIn("pack-check", report["stages"])
            assert_html(self, report)

            broken_project = Path(temporary) / "no-such.eprj3"
            inspected = run_preorder(load(BASIS_PATH), project_path=broken_project, cpl_path=CPL)
            self.assertEqual(inspected["status"], "unknown")
            self.assertTrue(any(item["id"] == "CPL-PCB-INSPECT" for item in inspected["checks"]))

    def test_cli_preorder_and_pack_fix_end_to_end(self):
        import subprocess
        import sys

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            html_out = root / "preorder.html"
            run = subprocess.run(
                [
                    sys.executable, "-B", "-m", "pcb_doctor", "pre-order",
                    str(BASIS_PATH),
                    "--project", str(PROJ),
                    "--cpl", str(CPL),
                    "--gerber", str(GERBER),
                    "--html-out", str(html_out),
                ],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(run.stdout)
            self.assertEqual((payload["status"], payload["healthScore"]), ("pass", 100))
            self.assertTrue(html_out.is_file())
            self.assertIn("R-GERBER-PACK", html_out.read_text(encoding="utf-8"))

            clean_out = root / "cleaned-cpl.csv"
            dry = subprocess.run(
                [
                    sys.executable, "-B", "-m", "pcb_doctor", "pack-fix",
                    str(DNP_PATH), str(CPL), "--out", str(clean_out),
                    "--project", str(PROJ), "--dry-run",
                ],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(dry.returncode, 0, dry.stderr)
            self.assertEqual(json.loads(dry.stdout)["status"], "dry-run")
            self.assertFalse(clean_out.exists())

            approved = subprocess.run(
                [
                    sys.executable, "-B", "-m", "pcb_doctor", "pack-fix",
                    str(DNP_PATH), str(CPL), "--out", str(clean_out),
                    "--project", str(PROJ), "--approve",
                ],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(approved.returncode, 0, approved.stderr)
            approved_data = json.loads(approved.stdout)
            self.assertEqual(approved_data["status"], "pass")
            self.assertTrue(approved_data["sourceUnchanged"])
            self.assertTrue(clean_out.is_file())

    def test_unicode_line_separator_and_existing_output_protection(self):
        import os
        import subprocess
        from unittest import mock

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            # U+2028 in a preceding row must not shift line numbers or drop valid R1.
            text = (
                "Designator\tMid X\tMid Y\tLayer\tRotation\tComment\r\n"
                "R1\t1mm\t2mm\tTop\t0\tline1\u2028\r\n"
                "R2\t3mm\t4mm\tTop\t90\tdnp\r\n"
            )
            text += "".join(f"{ref}\t0mm\t0mm\tTop\t0\tok\r\n" for ref in OTHER_REFS)
            src = root / "u2028.csv"
            src.write_bytes(text.encode("utf-8"))
            out = root / "u2028-clean.csv"
            cleaned = clean_cpl(load(DNP_PATH), src, out, approve=True)
            self.assertTrue(cleaned["preconditionsPassed"], cleaned["message"])
            out_text = out.read_text(encoding="utf-8")
            self.assertIn("R1\t1mm\t2mm", out_text)
            self.assertNotIn("R2\t3mm", out_text)

            # Write failure must preserve any pre-existing destination file untouched.
            existing = root / "keep-existing.csv"
            existing.write_bytes(b"precious-old-output")
            with mock.patch("pcb_doctor.preorder.atomic_write_bytes", side_effect=OSError("disk full")):
                failed = clean_cpl(load(DNP_PATH), CPL, existing, approve=True)
            self.assertEqual(failed["status"], "rejected")
            self.assertEqual(existing.read_bytes(), b"precious-old-output")

            # Basis variant with non-empty omittedRefs must be rejected in preview too.
            bad_basis = load(DNP_PATH)
            bad_basis["variant"] = {"value": "basis", "text": "Default"}
            inconsistent = clean_cpl(bad_basis, CPL, root / "never.csv", approve=False)
            self.assertFalse(inconsistent["preconditionsPassed"])
            self.assertIn("basis", inconsistent["message"])

            # CLI pre-order --html-out and pack-fix --out must refuse overwriting evidence or hardlinks.
            ev_copy = root / "ev.json"
            ev_copy.write_text(BASIS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            ev_before = ev_copy.read_bytes()
            clobber_html = subprocess.run(
                [sys.executable, "-B", "-m", "pcb_doctor", "pre-order", str(ev_copy), "--html-out", str(ev_copy)],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(clobber_html.returncode, 2)
            self.assertEqual(ev_copy.read_bytes(), ev_before)

            dnp_copy = root / "dnp.json"
            dnp_copy.write_text(DNP_PATH.read_text(encoding="utf-8"), encoding="utf-8")
            dnp_before = dnp_copy.read_bytes()
            clobber_cpl = subprocess.run(
                [
                    sys.executable, "-B", "-m", "pcb_doctor", "pack-fix",
                    str(dnp_copy), str(CPL), "--out", str(dnp_copy), "--approve",
                ],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(clobber_cpl.returncode, 2)
            self.assertEqual(dnp_copy.read_bytes(), dnp_before)

            proj_dir = root / "proj"
            proj_dir.mkdir()
            proj_file = proj_dir / "Board.eprj3"
            proj_file.write_text("{}", encoding="utf-8")
            hardlink_out = root / "outside-hardlink.html"
            try:
                os.link(proj_file, hardlink_out)
            except OSError:
                return
            hl_run = subprocess.run(
                [
                    sys.executable, "-B", "-m", "pcb_doctor", "pre-order",
                    str(ev_copy), "--project", str(proj_file), "--html-out", str(hardlink_out),
                ],
                cwd=str(ROOT), capture_output=True, encoding="utf-8", check=False,
            )
            self.assertEqual(hl_run.returncode, 2)
            self.assertEqual(proj_file.read_text(encoding="utf-8"), "{}")


if __name__ == "__main__":
    unittest.main()

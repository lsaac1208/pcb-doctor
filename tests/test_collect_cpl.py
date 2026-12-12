import base64
import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from pcb_doctor import EvidenceError
from pcb_doctor.pack_check import check_production_pack, parse_cpl_file
from pcb_doctor.repair import schematic_digest
from scripts import pcb_doctor as cli


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
USB = EXAMPLES / "usb-c-cc"
CPL = EXAMPLES / "pack-cpl" / "usbc-basis-utf16.csv"


class CollectCplTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source_dir = self.root / "source"
        shutil.copytree(USB / "project", self.source_dir)
        self.basis = json.loads((USB / "basis.json").read_text(encoding="utf-8"))
        self.basis["schematicSha256"] = schematic_digest(self.source_dir)
        self.dnp = json.loads((USB / "r2-dnp.json").read_text(encoding="utf-8"))
        self.project = self.source_dir / self.basis["project"]
        self.cli = self.root / "LCEDA-Pro"
        self.cli.touch()
        self.cpl_out = self.root / "exports" / "placement.csv"
        self.cpl_bytes = CPL.read_bytes()
        self.cpl_response = {"cplBase64": base64.b64encode(self.cpl_bytes).decode("ascii")}
        self.raw = {
            **{key: self.basis[key] for key in ("edaVersion", "schematic", "netlist", "basisBom")},
            "variants": [self.basis["variant"], self.dnp["variant"]],
            "schematicId": "7b8a9999ffc2462b",
            "pageId": "37b3d8ca8f4b0850",
            "refs": {"64441e980b7b28fa": "R2"},
        }

    def run_collect(self, *args):
        argv = ["pcb_doctor", "collect", str(self.project), "--schematic", self.basis["schematic"],
                "--eda-cli", str(self.cli), *map(str, args)]
        stdout = io.StringIO()
        with patch.object(sys, "argv", argv), contextlib.redirect_stdout(stdout):
            code = cli.main()
        return code, json.loads(stdout.getvalue())

    def fake_eda_call(self, executable, command, *args):
        self.assertEqual(executable, self.cli)
        if command == "open":
            self.scratch = Path(args[args.index("--path") + 1])
            self.assertNotEqual(self.scratch, self.project)
            self.assertEqual(self.scratch.read_bytes(), self.project.read_bytes())
            return {"sessionId": "session-1", "path": str(self.scratch)}
        if command == "invoke":
            self.assertEqual(args[args.index("--session") + 1], "session-1")
            params = json.loads(args[args.index("--args") + 1])
            if params.get("includeCpl"):
                return self.cpl_response
            if "omit" in params:
                self.assertEqual(params, {"pageId": self.raw["pageId"], "omit": self.raw["refs"]})
                return self.dnp["effectiveBom"]
            return self.raw
        self.assertEqual((command, *args), ("session", "close", "--session", "session-1", "--destroy"))
        return {}

    def invoke_args(self, eda):
        return [call.args[2:] for call in eda.call_args_list if call.args[1] == "invoke"]

    def assert_startup_hint(self, code, result):
        self.assertEqual((code, result["status"]), (2, "unknown"))
        for hint in ("LCEDA-Pro doctor", "LCEDA-Pro stop", "打开一次嘉立创 EDA 专业版客户端"):
            self.assertIn(hint, result["message"])

    def test_collect_writes_original_cpl_bytes_and_keeps_assembly_schema(self):
        with patch.object(cli, "eda_call", side_effect=self.fake_eda_call) as eda:
            code, result = self.run_collect("--cpl-out", self.cpl_out, "--pcb", "PCB1")

        self.assertEqual((code, result), (0, self.basis))
        self.assertEqual(self.cpl_out.read_bytes(), self.cpl_bytes)
        self.assertTrue(self.cpl_bytes.startswith(b"\xff\xfe"))
        parsed = parse_cpl_file(self.cpl_out)
        self.assertEqual((parsed["encoding"], parsed["delimiter"]), ("utf-16-le", "\t"))
        self.assertEqual(parsed["malformed"], [])
        self.assertEqual(parsed["placements"], parse_cpl_file(CPL)["placements"])
        self.assertEqual(check_production_pack(result, self.cpl_out)["status"], "pass")
        cpl_args = self.invoke_args(eda)[-1]
        self.assertEqual(json.loads(cpl_args[-1]), {"includeCpl": True, "pcb": "PCB1"})
        self.assertFalse(self.scratch.parent.exists())

    def test_no_cpl_option_preserves_schema_and_schematic_only_invocation(self):
        with patch.object(cli, "eda_call", side_effect=self.fake_eda_call) as eda:
            code, result = self.run_collect()

        self.assertEqual((code, result), (0, self.basis))
        args, = self.invoke_args(eda)
        self.assertEqual(json.loads(args[-1]), {
            "schematic": self.basis["schematic"], "projectPath": str(self.scratch),
        })
        self.assertFalse(self.cpl_out.parent.exists())

    def test_all_invocations_use_eda_extension_and_cpl_follows_variant_bom(self):
        with patch.object(cli, "eda_call", side_effect=self.fake_eda_call) as eda:
            code, result = self.run_collect("--variant", "R2-DNP", "--cpl-out", self.cpl_out)

        self.assertEqual(code, 0)
        self.assertEqual(result["effectiveBom"], self.dnp["effectiveBom"])
        self.assertEqual(result["omittedRefs"], ["R2"])
        basis_args, variant_args, cpl_args = self.invoke_args(eda)
        for args in (basis_args, variant_args, cpl_args):
            self.assertEqual(args[args.index("--ext-uuid") + 1], "eda")
        self.assertEqual(json.loads(cpl_args[-1]), {"includeCpl": True})

    def test_rejects_source_paths_including_a_symlinked_parent(self):
        alias = self.root / "source-alias"
        alias.symlink_to(self.source_dir, target_is_directory=True)
        original = self.project.read_bytes()
        candidates = [self.project, alias / self.project.name, self.source_dir / "new" / "cpl.csv"]
        for destination in candidates:
            with self.subTest(destination=destination), patch.object(cli, "eda_call") as eda:
                code, result = self.run_collect("--cpl-out", destination)
                self.assertEqual((code, result["status"]), (2, "unknown"))
                self.assertIn("源工程目录", result["message"])
                eda.assert_not_called()
        self.assertEqual(self.project.read_bytes(), original)
        self.assertFalse((self.source_dir / "new").exists())

    def test_rejects_existing_and_dangling_output_symlinks(self):
        for existing in (True, False):
            linked = self.root / f"linked-{existing}.csv"
            target = self.root / f"target-{existing}.csv"
            with self.subTest(existing=existing), patch.object(cli, "eda_call") as eda:
                if existing:
                    target.write_bytes(b"existing")
                linked.symlink_to(target)
                try:
                    code, result = self.run_collect("--cpl-out", linked)
                    self.assertEqual((code, result["status"]), (2, "unknown"))
                    self.assertIn("符号链接", result["message"])
                    raw_link = str(linked.readlink()).removeprefix("\\\\?\\").removeprefix("//?/")
                    self.assertEqual(Path(raw_link), target)
                    if existing:
                        self.assertEqual(target.read_bytes(), b"existing")
                    else:
                        self.assertFalse(target.exists())
                    eda.assert_not_called()
                finally:
                    linked.unlink(missing_ok=True)

    def test_invalid_bom_blocks_cpl_export_before_output_creation(self):
        self.raw["basisBom"] = ""
        with patch.object(cli, "eda_call", side_effect=self.fake_eda_call) as eda:
            code, result = self.run_collect("--cpl-out", self.cpl_out)

        self.assertEqual((code, result["status"]), (2, "unknown"))
        self.assertIn("BOM", result["message"])
        self.assertEqual(len(self.invoke_args(eda)), 1)
        self.assertFalse(self.cpl_out.parent.exists())

    def test_empty_or_invalid_base64_does_not_create_output_directory(self):
        for response in ({}, {"cplBase64": ""}, {"cplBase64": "QQ==\n!"}):
            with self.subTest(response=response):
                self.cpl_response = response
                with patch.object(cli, "eda_call", side_effect=self.fake_eda_call):
                    code, result = self.run_collect("--cpl-out", self.cpl_out)
                self.assertEqual((code, result["status"]), (2, "unknown"))
                self.assertIn("贴片坐标", result["message"])
                self.assertFalse(self.cpl_out.parent.exists())

    def test_failed_atomic_replace_preserves_existing_file(self):
        self.cpl_out.parent.mkdir()
        self.cpl_out.write_bytes(b"existing")
        with patch.object(cli, "eda_call", side_effect=self.fake_eda_call), patch.object(
            Path, "replace", side_effect=PermissionError("cannot publish CPL")
        ):
            code, result = self.run_collect("--cpl-out", self.cpl_out)

        self.assertEqual((code, result["status"]), (2, "unknown"))
        self.assertEqual(self.cpl_out.read_bytes(), b"existing")
        self.assertEqual(list(self.cpl_out.parent.iterdir()), [self.cpl_out])

    def test_timeout_returns_startup_guidance(self):
        error = subprocess.TimeoutExpired(cmd=[str(self.cli), "open"], timeout=75)
        with patch.object(cli.subprocess, "run", side_effect=error):
            code, result = self.run_collect("--cpl-out", self.cpl_out)

        self.assert_startup_hint(code, result)
        self.assertIn("超时", result["message"])
        self.assertFalse(self.cpl_out.parent.exists())

    def test_darwin_open_uses_files_and_keeps_cli_output(self):
        def run(command, **kwargs):
            self.assertTrue(kwargs["start_new_session"])
            self.assertNotIn("capture_output", kwargs)
            kwargs["stdout"].write(b'{"ok":true,"value":{"sessionId":"fresh"}}')
            return subprocess.CompletedProcess(command, 0)
        with patch.object(cli.sys, "platform", "darwin"), patch.object(cli.subprocess, "run", side_effect=run):
            self.assertEqual(cli.eda_call(self.cli, "open"), {"sessionId": "fresh"})

    def test_open_failure_only_recovers_owned_headless_session(self):
        closed = []

        def fake(executable, command, *args, **kwargs):
            if command == "open":
                raise EvidenceError("timeout")
            if command == "doctor":
                return {"connected": True}
            if args[0] == "list":
                row = dict(status="alive", origin="cli", headless=True, path=str(self.project))
                return [dict(row, sessionId="owned"),
                        dict(row, sessionId="other-project", path=str(self.cli)),
                        dict(row, sessionId="editor", origin="ui"),
                        dict(row, sessionId="visible", headless=False),
                        dict(row, sessionId="finished", status="closed")]
            closed.append(args)
        with patch.object(cli, "eda_call", side_effect=fake):
            with self.assertRaisesRegex(EvidenceError, "timeout"):
                cli._open_scratch(self.cli, self.project)
        self.assertEqual(closed, [("close", "--session", "owned", "--destroy")])

    def test_command_space_missing_returns_startup_guidance(self):
        errors = ({"code": "command-space-missing", "message": "command space unavailable"},
                  {"code": "EXECUTION_ERROR", "message": "command-space-missing"})
        cases = [(json.dumps({"ok": False, "error": error}), "", error["message"]) for error in errors]
        cases.append(("", "command-space-missing", "command-space-missing"))
        for stdout, stderr, message in cases:
            with self.subTest(stdout=stdout, stderr=stderr):
                response = subprocess.CompletedProcess(
                    [str(self.cli), "open"], 1, stdout, stderr,
                )
                with patch.object(cli.subprocess, "run", return_value=response):
                    code, result = self.run_collect("--cpl-out", self.cpl_out)
                self.assert_startup_hint(code, result)
                self.assertIn(message, result["message"])
                self.assertFalse(self.cpl_out.parent.exists())

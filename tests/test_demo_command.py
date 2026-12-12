import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT / "examples" / "demo-board"
BASIS = BOARD / "basis.json"
PROJECT_HTML = BOARD / "project" / "leak.html"


def run_demo(*args, cwd):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONPATH"] = str(ROOT)
    return subprocess.run(
        [sys.executable, "-B", "-m", "pcb_doctor", "demo", *args],
        cwd=cwd,
        capture_output=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


class DemoCommandTests(unittest.TestCase):
    def test_default_json_runs_both_cases_without_writing(self):
        before = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (
                BASIS,
                BOARD / "bom-r2-dnp.csv",
                BOARD / "bom-basis.csv",
                BOARD / "cpl-basis-utf16.csv",
                BOARD / "gerber.zip",
            )
        }
        with tempfile.TemporaryDirectory() as folder:
            run = run_demo(cwd=folder)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(list(Path(folder).iterdir()), [])
            data = json.loads(run.stdout)
        self.assertEqual(data["schema"], "pcb-doctor/demo/v1")
        mixed = data["mixedCase"]
        self.assertEqual(mixed["status"], "fail")
        self.assertIs(mixed["orderVerified"], False)
        self.assertEqual(mixed["classification"], "mixed")
        self.assertIn("R2", mixed["failedDesignators"])
        self.assertIn("R-ORDER-BOM-MISSING", mixed["failedRuleIds"])
        self.assertTrue(any(
            item.get("designator") == "R2" and "R-ORDER-BOM-MISSING" in item.get("ruleIds", [])
            for item in mixed["rootCauses"]
        ))
        healthy = data["healthyCase"]
        self.assertEqual((healthy["status"], healthy["healthScore"]), ("pass", 100))
        self.assertIs(healthy["orderVerified"], True)
        self.assertNotIn("htmlOutput", data)
        after = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in before
        }
        self.assertEqual(after, before)

    def test_text_and_html_out(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            html_out = root / "nested" / "demo.html"
            text = run_demo("--text", cwd=folder)
            self.assertEqual(text.returncode, 0, text.stderr)
            self.assertIn("混包：", text.stdout)
            self.assertIn("classification=mixed", text.stdout)
            self.assertIn("健康单：", text.stdout)
            self.assertFalse(text.stdout.lstrip().startswith("{"))
            self.assertFalse(html_out.exists())

            both = run_demo("--html-out", str(html_out), cwd=folder)
            self.assertEqual(both.returncode, 0, both.stderr)
            payload = json.loads(both.stdout)
            self.assertEqual(payload["htmlOutput"], str(html_out))
            page = html_out.read_text(encoding="utf-8")
            self.assertIn('id="root-cause-summary"', page)
            self.assertIn("禁止投板 · orderVerified: 否", page)
            self.assertIn("R2", page)
            self.assertIn("default-src 'none'", page)

    def test_html_out_rejects_examples_project_and_overwrite(self):
        before = BASIS.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            overwrite = run_demo("--html-out", str(BASIS), cwd=folder)
            self.assertNotEqual(overwrite.returncode, 0)
            self.assertEqual(BASIS.read_bytes(), before)

            traversed = BOARD / "not-allowed.html"
            self.assertFalse(traversed.exists())
            escaped = run_demo(
                "--html-out",
                str(BOARD / ".." / "demo-board" / "not-allowed.html"),
                cwd=folder,
            )
            self.assertNotEqual(escaped.returncode, 0)
            self.assertFalse(traversed.exists())

            self.assertFalse(PROJECT_HTML.exists())
            inside = run_demo("--html-out", str(PROJECT_HTML), cwd=folder)
            self.assertNotEqual(inside.returncode, 0)
            self.assertFalse(PROJECT_HTML.exists())

            # Symlink aliases pointing to examples/ must be rejected on all OSes.
            symlink_alias = Path(folder) / "examples-link"
            try:
                symlink_alias.symlink_to(ROOT / "examples", target_is_directory=True)
            except OSError:
                symlink_alias = None
            if symlink_alias is not None:
                sym_target = symlink_alias / "demo-board" / "symlink-alias-leak.html"
                sym_run = run_demo("--html-out", str(sym_target), cwd=folder)
                self.assertNotEqual(sym_run.returncode, 0)
                self.assertFalse((BOARD / "symlink-alias-leak.html").exists())

            # Case-insensitive path alias (e.g. EXAMPLES/ on macOS/Windows) must also be rejected.
            case_dir = ROOT / "EXAMPLES"
            if case_dir.exists() and (ROOT / "examples").samefile(case_dir):
                case_alias = case_dir / "demo-board" / "case-alias-leak.html"
                self.assertFalse((BOARD / "case-alias-leak.html").exists())
                alias_run = run_demo("--html-out", str(case_alias), cwd=folder)
                self.assertNotEqual(alias_run.returncode, 0)
                self.assertFalse((BOARD / "case-alias-leak.html").exists())


if __name__ == "__main__":
    unittest.main()

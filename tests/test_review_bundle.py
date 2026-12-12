"""Verify the release helper without redistributing any third-party firmware."""
from pathlib import Path
import tarfile
import tempfile
import unittest

from tools.package_firmware_review import FILES, package


class ReviewBundleTests(unittest.TestCase):
    def test_only_replay_inputs_are_shipped_and_existing_outputs_are_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "firmware-review"
            first, second = root / "one.tgz", root / "two.tgz"
            for name in (*FILES, ".DS_Store", "._stock-order.csv", "stock/notes.txt"):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(name.encode())
            package(source, first)
            with tarfile.open(first) as bundle:
                self.assertEqual(len(bundle.getmembers()), 23)
                self.assertEqual(bundle.getnames(), ["firmware-review/" + n for n in sorted(FILES)])
                for name in FILES:
                    with bundle.extractfile("firmware-review/" + name) as item:
                        self.assertEqual(item.read(), name.encode())
                self.assertTrue(all(item.isfile() and not item.mtime for item in bundle))
            (source / "stock/notes.txt").write_bytes(b"private")
            package(source, second)
            with self.assertRaises(FileExistsError):
                package(source, first)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            (source / "stock/zephyr.elf").unlink()
            with self.assertRaises(FileNotFoundError):
                package(source, root / "incomplete.tgz")
            self.assertFalse((root / "incomplete.tgz").exists())

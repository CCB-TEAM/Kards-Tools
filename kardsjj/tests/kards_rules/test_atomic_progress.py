"""A held Windows read handle must not interrupt pause/resume."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from kards_rules import storage


class AtomicProgressTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.pointer = Path(folder.name) / "active.json"
        storage.save(self.pointer, {"phase": "inspect"})

    @unittest.skipUnless(os.name == "nt", "Windows read sharing")
    def test_reader_closes_between_rename_attempts(self):
        with self.pointer.open("rb") as reader:
            def release(delay):
                self.assertEqual(storage.read(self.pointer), {"phase": "inspect"})
                reader.close()
            with patch.object(storage.time, "sleep", side_effect=release) as retry:
                storage.save(self.pointer, {"phase": "complete"})
                self.assertTrue(retry.called)
        self.assertEqual(storage.read(self.pointer), {"phase": "complete"})

    def test_permanent_error_leaves_last_pointer_and_no_partial(self):
        for code, expected in ((5, 7), (32, 7), (33, 7), (112, 1)):
            problem = OSError("file error")
            problem.winerror = code
            with patch.object(storage.os, "replace", side_effect=problem) as op, patch.object(storage.time, "sleep"):
                with self.assertRaises(OSError):
                    storage.save(self.pointer, {"phase": "complete"})
                self.assertEqual(op.call_count, expected)
            self.assertEqual(storage.read(self.pointer), {"phase": "inspect"})
            self.assertEqual(list(self.pointer.parent.iterdir()), [self.pointer])

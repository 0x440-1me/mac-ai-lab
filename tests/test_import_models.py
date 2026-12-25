import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

path = Path(__file__).resolve().parents[1] / "import_models.py"
spec = importlib.util.spec_from_file_location("import_models", path)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="AI Lab test ")
        d = Path(self.temp.name)
        self.root, self.source = d / "AI Lab", d / "Model Library"
        self.root.mkdir()
        self.source.mkdir()
        self.namespace = "fixture"
        marker = {"format": m.FORMAT, "root": str(self.root), "owner": os.getuid()}
        (self.root / ".ai-lab-owned.json").write_text(json.dumps(marker))
        self.data = b"GGUF" + os.urandom(7000)
        self.split = Path("Test model") / "model-00001-of-00002.gguf"
        (self.source / self.split).parent.mkdir()
        (self.source / self.split).write_bytes(self.data)
        (self.source / "Test model/model-00002-of-00002.gguf").write_bytes(b"GGUF-second")
        (self.source / "Test model/config.json").write_text('{"test":true}')
        (self.source / "HF model").mkdir()
        (self.source / "HF model/model.safetensors").write_bytes(b"tensor fixture")
        (self.source / "empty dir").mkdir()
        self.dest = self.root / "models/library"
        self.stage = self.root / "tmp/import-parts" / hashlib.sha256(self.namespace.encode()).hexdigest()[:16]

    def tearDown(self):
        self.temp.cleanup()

    def test_dry_run_and_complete_tree(self):
        m.transfer(self.source, self.root, self.namespace, dry_run=True)
        self.assertFalse((self.dest / self.split).exists())
        n, _ = m.transfer(self.source, self.root, self.namespace)
        self.assertEqual(n, 4)
        for path in self.source.rglob("*"):
            dest = self.dest / path.relative_to(self.source)
            self.assertTrue(dest.exists())
            if path.is_file():
                self.assertEqual(dest.read_bytes(), path.read_bytes())
        # Re-run is idempotent and verifies existing files.
        m.transfer(self.source, self.root, self.namespace)
        self.assertEqual((self.source / self.split).read_bytes(), self.data)

    def test_resume_and_corrupt_partial(self):
        for correct in (True, False):
            p = self.stage / self.split
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(self.data[:100] if correct else b"x"*100)
            m.transfer(self.source, self.root, self.namespace)
            self.assertEqual((self.dest / self.split).read_bytes(), self.data)
            self.assertFalse(p.exists())
            (self.dest / self.split).unlink()

    def test_existing_conflict_not_overwritten(self):
        m.transfer(self.source, self.root, self.namespace)
        conflict = b"x" * len(self.data)
        (self.dest / self.split).write_bytes(conflict)
        with self.assertRaises(m.ImportError_):
            m.transfer(self.source, self.root, self.namespace)
        self.assertEqual((self.dest / self.split).read_bytes(), conflict)
        self.assertEqual((self.source / self.split).read_bytes(), self.data)

    def test_symlink_source_rejected(self):
        (self.source / "escape").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(m.ImportError_):
            m.transfer(self.source, self.root, self.namespace)
        self.assertFalse((self.dest / self.split).exists())

    def test_symlink_destination_rejected(self):
        (self.root / "models").mkdir()
        (self.root / "models/library").symlink_to(self.source, target_is_directory=True)
        with self.assertRaises(m.ImportError_):
            m.transfer(self.source, self.root, self.namespace)

    def test_case_alias_rejected_on_case_sensitive_source(self):
        p1, p2 = self.source / "CaseFile", self.source / "casefile"
        p1.write_bytes(b"1")
        p2.write_bytes(b"2")
        if os.path.samefile(p1,p2):
            self.skipTest("Test volume is case-insensitive")
        with self.assertRaises(m.ImportError_):
            m.transfer(self.source, self.root, self.namespace)

    def test_public_entry_point(self):
        env = dict(os.environ, AI_LAB_ROOT=str(self.root))
        command = ["bash", str(path.with_name("import-models.sh")), "--mounted", str(self.source)]
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Import verified: 4 files", result.stdout)
        self.assertEqual((self.dest / self.split).read_bytes(), self.data)
        # Root ownership sentinel is mandatory.
        (self.root / ".ai-lab-owned.json").unlink()
        result = subprocess.run(command, env=env, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()

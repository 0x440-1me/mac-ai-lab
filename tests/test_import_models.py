import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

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

    def test_no_server_defaults_and_stable_namespace(self):
        url, relative, namespace = m.smb_connection("NAS.EXAMPLE.INVALID", "Model Library", "sample account", "volume\\Models")
        self.assertEqual(url, "//sample%20account@nas.example.invalid/Model%20Library")
        self.assertEqual(relative, Path("volume/Models"))
        self.assertEqual((url, relative, namespace),
                         m.smb_connection("nas.example.invalid", "Model Library", "sample account", "volume/Models"))
        self.assertEqual(m.smb_connection("2001:db8::1", "share", "user", "")[:2],
                         ("//user@[2001:db8::1]/share", Path(".")))
        self.assertFalse(hasattr(m, "SERVER"))
        self.assertFalse(hasattr(m, "REMOTE_RELATIVE"))

    def test_reject_urls_passwords_traversal_and_control_chars(self):
        valid = ["nas.example.invalid", "models", "sample-user", "folder/assets"]
        for idx, value in ((0,"smb://nas.example.invalid/share"),(0,"user:secret@nas.example.invalid"),
                           (0,"host:445"),(0,"fe80::1%en0"),(1,"../../models"),(1,"folder/models"),
                           (1,""),(2,"user:password"),(2,""),(3,"../models"),(3,"/models"),
                           (3,"folder/../../models"),(3,"C:\\models"),(3,"folder/"),(3,"foo\nbar")):
            args = valid.copy(); args[idx] = value
            with self.subTest(field=idx, sample=value), self.assertRaises(m.ImportError_):
                m.smb_connection(*args)

    def test_prompt_each_connection_without_password_or_saved_default(self):
        with mock.patch.object(m.sys,"platform","darwin"), mock.patch.object(m.sys.stdin,"isatty",return_value=True), \
                mock.patch("builtins.input",side_effect=["nas.example.invalid","share","volume/models","user"]) as prompt:
            url, relative, namespace = m.prompt_smb()
        self.assertEqual(url,"//user@nas.example.invalid/share")
        self.assertEqual(relative,Path("volume/models"))
        self.assertEqual(prompt.call_count,4)
        self.assertTrue(all("password" not in p.args[0].lower() and "[" not in p.args[0] for p in prompt.call_args_list))
        self.assertEqual(list(self.root.iterdir()),[self.root/".ai-lab-owned.json"])

    def test_noninteractive_does_not_request_server_credentials(self):
        with mock.patch.object(m.sys,"platform","darwin"), mock.patch.object(m.sys.stdin,"isatty",return_value=False), \
                mock.patch("builtins.input") as prompt, self.assertRaises(m.ImportError_):
            m.prompt_smb()
        prompt.assert_not_called()

    def test_native_mount_readonly_and_unmount_no_password_argument(self):
        url, relative, _ = m.smb_connection("nas.example.invalid","share","user","volume/models")
        def fake_native(cmd, **kwargs):
            point = Path(cmd[-1])
            if cmd[0] == "/sbin/mount_smbfs":
                self.assertEqual(cmd[1:-1],["-s","-o","nobrowse,rdonly",url])
                (point/relative).mkdir(parents=True)
            else:
                self.assertEqual(cmd[0],"/sbin/umount")
                (point/relative).rmdir()
                (point/relative.parent).rmdir()
            return SimpleNamespace(returncode=0)
        with mock.patch.object(m.subprocess,"run",side_effect=fake_native) as native, \
                mock.patch.object(m.os,"statvfs",return_value=SimpleNamespace(f_flag=getattr(os,"ST_RDONLY",1))):
            with m.mounted_smb(self.root,url,relative) as folder:
                self.assertTrue(folder.is_dir())
            self.assertEqual(native.call_count,2)
            self.assertFalse(folder.exists())

    def test_mount_error_does_not_report_connection_arguments(self):
        url, relative, _ = m.smb_connection("nas.example.invalid","share","user","volume/models")
        error = subprocess.CalledProcessError(1,["/sbin/mount_smbfs",url])
        with mock.patch.object(m.subprocess,"run",side_effect=error), \
                self.assertRaises(m.ImportError_) as stopped:
            with m.mounted_smb(self.root,url,relative):
                self.fail("Failed mount must not yield the source")
        self.assertNotIn(url,str(stopped.exception))


if __name__ == "__main__":
    unittest.main()

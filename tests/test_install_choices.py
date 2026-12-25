"""Offline tests; macOS platform services are mocked, never disabled by the installer."""
import json
import os
from pathlib import Path
import pty
import select
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import labctl
import vscode_install as vs


class Choices(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        for f in ("lab", "install.sh", "labctl.py", "env.sh", "vscode_install.py"):
            shutil.copy2(REPO / f, self.repo / f)
        self.root = self.base / "custom folder"
        self.env = dict(os.environ, AI_LAB_USER_HOME=str(self.base / "home"), PYTHONDONTWRITEBYTECODE="1")
        self.env.pop("AI_LAB_ROOT", None)

    def cli(self, *args, env=None):
        return subprocess.run([str(self.repo / args[0]), *args[1:]], capture_output=True, text=True,
                              env=env or self.env, stdin=subprocess.DEVNULL, timeout=10)

    def test_selected_root_survives_and_env_override_does_not_replace_it(self):
        first = self.cli("install.sh", "--studio-only", "--root", str(self.root), "--noninteractive")
        self.assertEqual(first.returncode, 0, first.stderr)
        saved = self.repo / ".ai-lab-location"
        self.assertEqual(json.loads(saved.read_text())["root"], str(self.root))
        result = self.cli("lab", "run", "/bin/sh", "-c", 'printf "%s" "$AI_LAB_ROOT"')
        self.assertEqual((result.returncode, result.stdout), (0, str(self.root)))
        alternate = self.base / "untouched selection"
        other = self.cli("install.sh", "--studio-only", env=dict(self.env, AI_LAB_ROOT=str(alternate)))
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertEqual(json.loads(saved.read_text())["root"], str(self.root))
        check = self.cli("install.sh", "--studio-only", "--noninteractive")
        self.assertIn(str(self.root), check.stdout)

    def test_nonempty_refused_and_pointer_not_written(self):
        self.root.mkdir()
        (self.root / "existing").write_text("keep")
        result = self.cli("install.sh", "--studio-only", "--root", str(self.root))
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual((self.root / "existing").read_text(), "keep")
        self.assertFalse((self.repo / ".ai-lab-location").exists())

    def test_pointer_is_data_and_missing_saved_disk_fails(self):
        saved = self.repo / ".ai-lab-location"
        saved.write_text(json.dumps({"root":str(self.root)}))
        self.assertNotEqual(self.cli("install.sh", "--studio-only", "--noninteractive").returncode, 0)
        self.assertFalse(self.root.exists())
        saved.unlink()
        saved.symlink_to(self.base / "outside")
        self.assertNotEqual(self.cli("install.sh", "--studio-only", "--noninteractive").returncode, 0)
        self.assertFalse((self.base / "outside").exists())

    def test_interactive_install_launch(self):
        master, slave = pty.openpty()
        try:
            proc = subprocess.Popen([str(self.repo / "install.sh"), "--studio-only"], env=self.env,
                                    stdin=slave, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            os.write(master, (str(self.root) + "\n").encode())
            stdout, stderr = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, stderr)
            self.assertIn(b"AI install folder", stdout)
            self.assertTrue((self.root / ".ai-lab-owned.json").is_file())
        finally:
            os.close(slave)
            os.close(master)

    def test_noninteractive_default_and_explicit_uninstall(self):
        result = self.cli("install.sh", "--studio-only", "--noninteractive")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue((self.base / "home/AI-Lab/.ai-lab-owned.json").is_file())
        self.assertNotEqual(self.cli("lab", "uninstall").returncode, 0)

class Editor(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.apps = Path(temp.name)
        for target, val in (("APPLICATIONS", self.apps),):
            patcher = mock.patch.object(vs, target, val); patcher.start(); self.addCleanup(patcher.stop)
        for target, val in ((vs.platform, ("system", "Darwin")), (vs.platform, ("machine","arm64")), (vs.os, ("getuid", 501))):
            patcher = mock.patch.object(target, val[0], return_value=val[1]); patcher.start(); self.addCleanup(patcher.stop)

    def test_existing_bundle_verified_but_never_replaced(self):
        dest = self.apps / vs.APP_NAME
        dest.mkdir()
        with mock.patch.object(vs, "verify_app") as verify, mock.patch.object(vs, "fetch_bundle") as fetch:
            vs.install()
            verify.assert_called_once_with(dest)
            fetch.assert_not_called()
            verify.side_effect = OSError("bad signature")
            with self.assertRaisesRegex(OSError, "bad signature"):
                vs.install()
            fetch.assert_not_called()
            self.assertTrue(dest.is_dir())

    def test_not_writable_supplies_manual_step_before_download(self):
        with mock.patch.object(vs.os, "access", return_value=False), mock.patch.object(vs, "fetch_bundle") as fetch:
            with self.assertRaisesRegex(PermissionError, "Finder"):
                vs.install()
            fetch.assert_not_called()

    def test_new_bundle_staged_verified_then_exclusively_published(self):
        def fetch(tmp):
            path = tmp / vs.APP_NAME; path.mkdir(); return path
        def ditto(cmd, check):
            self.assertEqual(cmd[0], "/usr/bin/ditto")
            shutil.copytree(cmd[1], cmd[2])
        def place(source, dest):
            self.assertEqual(source.parent.parent, self.apps)
            self.assertFalse(dest.exists())
            source.rename(dest)
        with mock.patch.object(vs, "fetch_bundle", side_effect=fetch), mock.patch.object(vs, "verify_app") as verify, \
                mock.patch.object(vs.subprocess, "run", side_effect=ditto), mock.patch.object(vs, "place_exclusive", side_effect=place):
            vs.install()
            self.assertEqual(verify.call_count, 2)
            self.assertEqual(list(self.apps.iterdir()), [self.apps / vs.APP_NAME])

    def test_default_full_only_installs_editor(self):
        for args, expect in (([], True), (["--all"], True), (["llama"], False), (["--no-vscode"], False),
                             (["--studio-only"], False)):
            parsed = labctl.parser().parse_args(["install", "--noninteractive", *args])
            with mock.patch.object(labctl, "check_platform"), mock.patch.object(labctl, "choose_root", return_value=False), \
                    mock.patch.object(labctl, "initialize"), mock.patch.object(labctl, "do_engines"), mock.patch.object(vs, "install") as install, mock.patch("nvim_setup.install"), mock.patch.object(labctl, "build_native_app") as native:
                labctl.install(parsed)
                self.assertEqual(install.called, expect, args)
                self.assertEqual(native.called, args in ([], ["--all"], ["--no-vscode"]), args)

if __name__ == "__main__":
    unittest.main()

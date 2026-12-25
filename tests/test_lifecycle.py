"""Run with python3 -B -m unittest discover -s tests -p test_lifecycle.py."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import threading
from unittest import mock
import sys
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import labctl

class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="lab-ctl-test-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "Lab with spaces"
        self.env = dict(os.environ, AI_LAB_ROOT=str(self.root))
    def cli(self, program, *args, **kwargs):
        return subprocess.run([str(REPO / program), *args], env=self.env, text=True,
                              capture_output=True, timeout=20, **kwargs)
    def initialize(self):
        proc = self.cli("install.sh", "--studio-only")
        self.assertEqual(proc.returncode, 0, proc.stderr)
    def test_vllm_failure_allows_other_requested_native_installs_but_no_false_success(self):
        attempted=[]
        def fake_install(cmd,**kwargs):
            attempted.append(cmd[-1])
            if cmd[-1]=="vllm": raise subprocess.CalledProcessError(1,cmd)
        fd=os.open(os.devnull,os.O_RDONLY)
        with mock.patch.object(labctl,"verify"), mock.patch.object(labctl,"is_running",return_value=False), \
                mock.patch.object(labctl,"file_lock",return_value=fd), mock.patch.object(labctl,"ensure_hermes_stopped"), \
                mock.patch.object(labctl,"env",return_value={}), mock.patch.object(labctl.subprocess,"run",side_effect=fake_install):
            with self.assertRaisesRegex(labctl.LabError,"vLLM Metal failed"):
                labctl.do_engines(["llama","mlx","vllm","hermes","hermes-desktop"])
        self.assertEqual(attempted,["llama","mlx","vllm","hermes","hermes-desktop"])
        for names,mode in ((["vllm"],None),(["vllm","hermes"],"update")):
            fd=os.open(os.devnull,os.O_RDONLY)
            attempted.clear()
            with mock.patch.object(labctl,"verify"), mock.patch.object(labctl,"is_running",return_value=False), \
                    mock.patch.object(labctl,"file_lock",return_value=fd), mock.patch.object(labctl,"ensure_hermes_stopped"), \
                    mock.patch.object(labctl,"env",return_value={}), mock.patch.object(labctl.subprocess,"run",side_effect=fake_install):
                with self.assertRaises(subprocess.CalledProcessError):
                    labctl.do_engines(names,mode)
            self.assertEqual(attempted,["vllm"])
    def test_initialization_and_idempotence(self):
        self.initialize()
        marker = self.root / ".ai-lab-owned.json"
        data = json.loads(marker.read_text())
        self.assertEqual(data["root"], str(self.root.resolve()))
        innocent = self.root / "data" / "existing.txt"
        innocent.write_text("preserve me")
        self.initialize()
        self.assertEqual(innocent.read_text(), "preserve me")
    def test_environment_isolation(self):
        self.initialize()
        proc = self.cli("lab", "run", "/bin/bash", "-c",
                        'printf "%s\n%s\n%s\n%s\n" "$HOME" "$XDG_CONFIG_HOME" "$HF_HOME" "$HERMES_HOME"')
        self.assertEqual(proc.returncode, 0, proc.stderr)
        suffixes = ("home", "config", "models/huggingface", "data/hermes")
        expected = [str(self.root.resolve() / suffix) for suffix in suffixes]
        self.assertEqual(proc.stdout.splitlines(), expected)
    def test_unowned_nonempty_and_link_rejected(self):
        self.root.mkdir()
        marker = self.root / "dont-touch"
        marker.write_text("user data")
        proc = self.cli("install.sh", "--studio-only")
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual(marker.read_text(), "user data")
        target = Path(self.temp.name) / "linked"
        target.symlink_to(self.root, target_is_directory=True)
        self.env["AI_LAB_ROOT"] = str(target)
        self.assertNotEqual(self.cli("install.sh", "--studio-only").returncode, 0)
    def test_protected_paths_rejected(self):
        for root in (str(REPO), str(REPO.parent), str(Path.home()), "/"):
            self.env["AI_LAB_ROOT"] = root
            self.assertNotEqual(self.cli("install.sh", "--studio-only").returncode, 0, root)
    def test_exact_uninstall_confirmation_required(self):
        self.initialize()
        self.assertNotEqual(self.cli("lab", "uninstall", "wrong path").returncode, 0)
        self.assertNotEqual(self.cli("lab", "uninstall", str(self.root.resolve())).returncode, 0)
        self.assertTrue(self.root.is_dir())
    def test_hermes_missing_engine(self):
        self.initialize()
        proc = self.cli("lab", "hermes-ui")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Hermes is not installed", proc.stderr)
    def test_dashboard_state_requires_all_engines_and_matching_root(self):
        replies = {"root": str(self.root), "csrf": "not for the CLI", "engines":
                   {"llama": {"status":"offline", "endpoint":"http://127.0.0.1:8080/v1"},
                    "vllm": {"status":"offline", "endpoint":"http://127.0.0.1:8082/v1"},
                   "mlx": {"status":"offline", "endpoint":"http://127.0.0.1:8081/v1"}}}
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(replies).encode())
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.object(labctl, "STUDIO_PORT", server.server_address[1]), mock.patch.object(labctl, "ROOT", self.root):
                state = labctl.dashboard_state()
                self.assertEqual(set(state), {"llama", "vllm", "mlx"})
                self.assertEqual(state["vllm"]["endpoint"], "http://127.0.0.1:8082/v1")
                replies["root"] = "/unexpected"
                self.assertIsNone(labctl.dashboard_state())
                replies["root"] = str(self.root)
                replies["engines"].pop("mlx")
                self.assertIsNone(labctl.dashboard_state())
        finally:
            server.shutdown()
            server.server_close()
            thread.join(1)
    def test_removed_engine_not_installed_and_legacy_files_preserved(self):
        self.assertEqual(labctl.ENGINES, ("llama", "mlx", "vllm", "hermes", "hermes-desktop"))
        self.assertNotEqual(self.cli("install.sh", "ollama").returncode, 0)
        self.assertFalse(self.root.exists())
        self.initialize()
        legacy = self.root / "models" / "ollama"
        self.assertFalse(legacy.exists())
        legacy.mkdir()
        saved = legacy / "existing-model"
        saved.write_text("preserve me")
        self.initialize()
        self.assertEqual(saved.read_text(), "preserve me")
        result = self.cli("lab", "status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("ollama", result.stdout)
        self.assertNotEqual(self.cli("lab", "update", "ollama").returncode, 0)
        self.assertNotEqual(self.cli("lab", "rollback", "ollama").returncode, 0)
        self.assertEqual(saved.read_text(), "preserve me")
    def test_unknown_engine(self):
        proc = self.cli("install.sh", "misspelled")
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse(self.root.exists())
    def test_marker_mutation(self):
        self.initialize()
        (self.root / ".ai-lab-owned.json").write_text('{"format":"fake"}')
        self.assertNotEqual(self.cli("lab", "status").returncode, 0)
    def test_symlink_subdir_refused(self):
        self.initialize()
        (self.root / "logs").rmdir()
        (self.root / "logs").symlink_to(self.root / "data", target_is_directory=True)
        self.assertNotEqual(self.cli("lab", "status").returncode, 0)

if __name__ == "__main__":
    unittest.main()

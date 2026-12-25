"""Portable bundle/ownership tests with native build subprocesses mocked.

The snapshot lifecycle is exercised using the real local dashboard, not a
fixture HTTP response. AppKit/Swift compilation still needs an Apple Mac.
"""
import hashlib
import http.client
import json
import os
from pathlib import Path
import plistlib
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
import labctl
import mac_app


class NativeBundleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="native-app-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "AI Lab with spaces"
        self.root.mkdir(); (self.root / "packages").mkdir()
        self.stage = self.base / "stage"; self.stage.mkdir()
        self.commands = []

    def fake_run(self, cmd, **kw):
        self.commands.append(cmd)
        if cmd[0] == "/usr/bin/xcrun":
            self.assertIn("arm64-apple-macosx15.0", cmd)
            binary = Path(cmd[cmd.index("-o")+1]); binary.write_bytes(b"not a native executable, mocked test only")
            binary.chmod(0o700)
        return subprocess.CompletedProcess(cmd, 1 if cmd[0] == "/usr/bin/pgrep" else 0)

    def fake_exclusive(self, source, dest):
        self.assertFalse(os.path.lexists(dest))
        source.rename(dest)

    def test_plist_icon_and_build_copy(self):
        info = mac_app.plist()
        self.assertEqual(info["CFBundlePackageType"], "APPL")
        self.assertEqual(info["CFBundleExecutable"], mac_app.EXECUTABLE)
        self.assertEqual(info["NSAppTransportSecurity"], {"NSExceptionDomains":{"127.0.0.1":{"NSExceptionAllowsInsecureHTTPLoads": True}}})
        icon = (REPO / "native/RibbonAI.icns").read_bytes()
        self.assertEqual(icon[:4], b"icns"); self.assertEqual(struct.unpack(">I", icon[4:8])[0], len(icon))
        index=8; chunks={}
        while index<len(icon):
            n=struct.unpack(">I", icon[index+4:index+8])[0]
            self.assertGreater(n,8); chunks[icon[index:index+4]]=n; index+=n
        self.assertEqual(index,len(icon)); self.assertIn(b"ic10",chunks)
        with mock.patch.object(mac_app.subprocess, "run", side_effect=self.fake_run):
            digest=mac_app.fingerprint(REPO); app=mac_app.build_bundle(REPO, self.stage, digest)
        for file in mac_app.RUNTIME_FILES:
            src=REPO/file; dst=app/"Contents/Resources/runtime"/file
            self.assertEqual(hashlib.sha256(src.read_bytes()).digest(),hashlib.sha256(dst.read_bytes()).digest())
        self.assertEqual(plistlib.loads((app/"Contents/Info.plist").read_bytes()),info)
        self.assertEqual(json.loads(mac_app.receipt(app).read_text())["fingerprint"],digest)
        self.assertTrue(any(c[:2]==["/usr/bin/codesign","--sign"] for c in self.commands))
        self.assertTrue(any(c[:2]==["/usr/bin/codesign","--verify"] for c in self.commands))
        self.assertFalse(any("-r" in c or "--master-disable" in c for c in self.commands))

    def test_reuse_update_archive_and_stop_guard(self):
        if os.getuid()==0: self.skipTest("Ordinary-user installation fixture")
        with mock.patch.object(mac_app.platform,"system",return_value="Darwin"), mock.patch.object(mac_app.platform,"machine",return_value="arm64"), \
             mock.patch.object(mac_app.subprocess,"run",side_effect=self.fake_run), mock.patch.object(mac_app,"place_exclusive",side_effect=self.fake_exclusive):
            app=mac_app.install(self.root,REPO)
            before=json.loads(mac_app.receipt(app).read_text())
            count=len([x for x in self.commands if x[0]=="/usr/bin/xcrun"])
            self.assertEqual(mac_app.install(self.root,REPO),app)
            self.assertEqual(len([x for x in self.commands if x[0]=="/usr/bin/xcrun"]),count)
            with mock.patch.object(mac_app,"fingerprint",return_value="a"*64):
                with self.assertRaisesRegex(OSError,"stop Studio"):
                    mac_app.install(self.root,REPO,studio_running=True)
                self.assertEqual(json.loads(mac_app.receipt(app).read_text()),before)
                mac_app.install(self.root,REPO)
            backup=list((self.root/"packages").iterdir()); self.assertEqual(len(backup),1)
            self.assertEqual(json.loads(mac_app.receipt(backup[0]).read_text()),before)
            self.assertEqual(json.loads(mac_app.receipt(app).read_text())["fingerprint"],"a"*64)

    def test_unknown_or_linked_bundle_never_replaced(self):
        if os.getuid()==0: self.skipTest("Ordinary-user installation fixture")
        app=self.root/mac_app.APP_NAME; app.mkdir(); (app/"keep").write_text("unmanaged")
        with mock.patch.object(mac_app.platform,"system",return_value="Darwin"), mock.patch.object(mac_app.platform,"machine",return_value="arm64"), \
             mock.patch.object(mac_app,"build_bundle") as build:
            with self.assertRaisesRegex(OSError,"Unexpected bundle path"):
                mac_app.install(self.root,REPO)
            self.assertEqual((app/"keep").read_text(),"unmanaged"); build.assert_not_called()

    def test_app_only_mode_does_not_install_editors_or_engines(self):
        args=labctl.parser().parse_args(["install","--mac-app-only","--noninteractive"])
        with mock.patch.object(labctl,"check_platform"), mock.patch.object(labctl,"choose_root",return_value=False), \
             mock.patch.object(labctl,"initialize"), mock.patch.object(labctl,"build_native_app") as build, \
             mock.patch.object(labctl,"do_engines") as engines, mock.patch("nvim_setup.install") as nvim, mock.patch("vscode_install.install") as vscode:
            labctl.install(args); build.assert_called_once(); engines.assert_not_called(); nvim.assert_not_called(); vscode.assert_not_called()


class SnapshotLifecycleTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix="app-controller-"); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)/"Selected AI Lab"
        self.env=dict(os.environ,AI_LAB_ROOT=str(self.root),PYTHONNOUSERSITE="1")
        self.env.pop("PYTHONPATH",None)
        result=subprocess.run([str(REPO/"install.sh"),"--studio-only"],env=self.env,capture_output=True,text=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr)
        self.snapshot=self.root/mac_app.APP_NAME/"Contents/Resources/runtime"
        for file in mac_app.RUNTIME_FILES:
            dst=self.snapshot/file; dst.parent.mkdir(parents=True,exist_ok=True); shutil.copyfile(REPO/file,dst)

    def invoke(self,*args, snapshot=None):
        return subprocess.run([sys.executable,"-B",str((snapshot or self.snapshot)/"labctl.py"),*args],env=self.env,capture_output=True,text=True,timeout=65)

    def test_only_exact_bundled_runtime_and_owned_root_allowed(self):
        self.assertIn("separate directories", self.invoke("uninstall",str(self.root)).stderr)
        elsewhere=self.root/"arbitrary"; elsewhere.mkdir(); shutil.copyfile(self.snapshot/"labctl.py",elsewhere/"labctl.py")
        self.assertIn("separate directories",self.invoke("app-stop",snapshot=elsewhere).stderr)
        self.assertEqual(self.invoke("app-stop").returncode,0)
        (self.root/".ai-lab-owned.json").write_text('{"format":"other"}')
        self.assertNotEqual(self.invoke("app-stop").returncode,0)

    def test_foreign_local_port_refuses_to_open(self):
        with socket.socket() as sock:
            try: sock.bind(("127.0.0.1",8787)); sock.listen(1)
            except OSError: self.skipTest("Port 8787 in use by other process")
            result=self.invoke("app-start")
            self.assertNotEqual(result.returncode,0)
            self.assertIn("already occupied",result.stderr)
            self.assertFalse((self.root/"run/studio.json").exists())

    def test_snapshot_starts_owns_and_stops_same_dashboard(self):
        with socket.socket() as sock:
            try: sock.bind(("127.0.0.1",8787))
            except OSError: self.skipTest("Port 8787 in use by other process")
        try:
            started=self.invoke("app-start"); self.assertEqual(started.returncode,0,started.stderr)
            self.assertIn("Verified managed Studio",started.stdout)
            conn=http.client.HTTPConnection("127.0.0.1",8787,timeout=3)
            try:
                conn.request("GET","/api/state"); response=conn.getresponse(); obj=json.loads(response.read()); self.assertEqual(response.status,200)
                self.assertEqual(obj["root"],str(self.root.resolve())); self.assertEqual(set(obj["engines"]),{"llama","mlx","vllm"})
            finally: conn.close()
            repeated=self.invoke("app-start"); self.assertEqual(repeated.returncode,0,repeated.stderr)
        finally:
            stopped=self.invoke("app-stop"); self.assertEqual(stopped.returncode,0,stopped.stderr)
        self.assertEqual(json.loads((self.root/"run/studio.json").read_text())["status"],"stopped")

if __name__=="__main__": unittest.main()

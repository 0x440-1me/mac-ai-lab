import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(REPO))
import nvim_setup as nv
import labctl

class Profile(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup); self.home=Path(tmp.name)
        for ctx in (mock.patch.object(nv.platform,"system",return_value="Darwin"),
                    mock.patch.object(nv.platform,"machine",return_value="arm64"),
                    mock.patch.object(nv.os,"getuid",return_value=501),
                    mock.patch.object(Path,"home",return_value=self.home),
                    mock.patch.dict(os.environ,{"HOME":str(self.home)},clear=True)):
            ctx.start(); self.addCleanup(ctx.stop)
        self.config=self.home/".config/nvim"

    def test_maximum_scope_and_no_overwrite(self):
        self.config.mkdir(parents=True); init=self.config/"init.lua"; init.write_text("local edits")
        with mock.patch.object(nv,"run") as run, self.assertRaisesRegex(OSError,"untouched"):
            nv.install()
        run.assert_not_called(); self.assertEqual(init.read_text(),"local edits")
        self.assertFalse((self.home/".local/opt/juri-lazyvim").exists())

    def test_orphan_data_preserved_without_network(self):
        path=self.home/".local/share/nvim/lazy"; path.mkdir(parents=True)
        with mock.patch.object(nv,"run") as run, self.assertRaisesRegex(OSError,"data left untouched"):
            nv.install()
        run.assert_not_called(); self.assertTrue(path.is_dir())

    def test_not_inside_disposable_root(self):
        with mock.patch.object(nv,"run") as run, self.assertRaisesRegex(OSError,"separate"):
            nv.install(self.home/".local")
        run.assert_not_called()

    def test_known_omarchy_only_files_adapted(self):
        plug=self.home/"lua/plugins"; plug.mkdir(parents=True)
        target=plug/"theme.lua"; target.symlink_to(nv.THEME_LINK)
        conf=self.home/"lua/config"; conf.mkdir()
        pal=conf/"juri_palette.lua"; pal.write_text('  for _, line in ipairs(vim.fn.readfile(file)) do\n')
        unchanged=self.home/"init.lua"; unchanged.write_text("require('config.lazy')")
        nv.adapt(self.home)
        self.assertFalse(target.is_symlink()); self.assertIn("tokyonight",target.read_text())
        self.assertIn("return colors end",pal.read_text())
        self.assertEqual(unchanged.read_text(),"require('config.lazy')")

    def test_refuses_unexpected_link_without_following(self):
        plug=self.home/"lua/plugins"; plug.mkdir(parents=True)
        outside=self.home/"keep"; outside.write_text("user file")
        (plug/"theme.lua").symlink_to(outside)
        with self.assertRaisesRegex(OSError,"link changed"): nv.adapt(self.home)
        self.assertEqual(outside.read_text(),"user file")

    def test_clone_uses_anonymous_https_and_pinned_revision(self):
        def fake(cmd,**kwargs):
            if "checkout" in cmd:
                for file in ("init.lua","lazy-lock.json","lua/config/lazy.lua","lua/juri/init.lua"):
                    dest=stage/file; dest.parent.mkdir(parents=True,exist_ok=True); dest.write_text("")
                (stage/".git").mkdir()
        for i, origin in enumerate(("https://github.com/0x440-1me/mac-ai-lab", "git@github.com:0x440-1me/mac-ai-lab.git")):
            stage=self.home/str(i)
            inherited={"GH_TOKEN":"test-placeholder","GITHUB_TOKEN":"test-placeholder",
                       "GIT_ASKPASS":"/inherited/helper", "GIT_CONFIG_GLOBAL":"/inherited/config",
                       "GIT_CONFIG_COUNT":"1", "GIT_CONFIG_KEY_0":"url.ssh://git@github.com/.insteadOf",
                       "GIT_CONFIG_VALUE_0":"https://github.com/", "GIT_DIR":"/unrelated/repo",
                       "SSH_ASKPASS":"/inherited/ssh-helper"}
            with mock.patch.dict(nv.os.environ,inherited), \
                    mock.patch.object(nv.subprocess,"check_output",return_value=origin) as origin_lookup, \
                    mock.patch.object(nv,"run",side_effect=fake) as run, mock.patch.object(nv,"adapt"):
                nv.clone_profile(stage)
                cmds=[args.args[0] for args in run.call_args_list]; url=cmds[0][-2]
                origin_lookup.assert_not_called()
                self.assertEqual(url,"https://github.com/"+nv.REPO_NAME+".git")
                self.assertEqual(run.call_args_list[0].kwargs["cwd"],stage.parent)
                self.assertIn("credential.helper=",cmds[0])
                for call in run.call_args_list:
                    env = call.kwargs["env"]
                    self.assertEqual(env["GIT_CONFIG_GLOBAL"],os.devnull)
                    self.assertEqual(env["GIT_CONFIG_NOSYSTEM"],"1")
                    self.assertEqual(env["GIT_TERMINAL_PROMPT"],"0")
                    self.assertEqual(env["GIT_ASKPASS"],"/usr/bin/false")
                    for key in ("GH_TOKEN","GITHUB_TOKEN","GIT_CONFIG_COUNT","GIT_CONFIG_KEY_0",
                                "GIT_CONFIG_VALUE_0","GIT_DIR","SSH_ASKPASS"):
                        self.assertNotIn(key,env)
                self.assertIn("merge-base",cmds[1])
                self.assertIn(nv.REV,cmds[1])
                self.assertIn(nv.REV,cmds[2]); self.assertEqual((stage/".git/juri-lab-profile").read_text().strip(),nv.REV)

    def test_public_clone_failure_does_not_fall_back_to_credentials(self):
        stage=self.home/"failed"
        with mock.patch.object(nv,"run",side_effect=subprocess.CalledProcessError(128,["git"])) as run, \
                mock.patch.object(nv,"adapt") as adapt, self.assertRaisesRegex(OSError,"Anonymous HTTPS"):
            nv.clone_profile(stage)
        self.assertEqual(run.call_count,1)
        adapt.assert_not_called()
        self.assertFalse(stage.exists())

    def test_checksum_failure_does_not_publish(self):
        def bad(cmd,**kwargs):
            if cmd[0]=="/usr/bin/curl": Path(cmd[cmd.index("--output")+1]).write_bytes(b"not a real release")
            else: self.fail("Attempted extraction before checksum passed")
        tool=self.home/"tools/editor"
        with mock.patch.object(nv,"run",side_effect=bad), self.assertRaisesRegex(OSError,"SHA-256 mismatch"):
            nv.install_tools(tool)
        self.assertFalse(tool.exists())

    def test_interrupted_restore_can_resume_without_recloning(self):
        def fake_clone(stage):
            (stage/".git").mkdir(parents=True); (stage/".git/juri-lab-profile").write_text(nv.REV+"\n")
        def error_once(cmd,**kw):
            if "+Lazy! restore" in cmd: raise subprocess.CalledProcessError(1,cmd)
        with mock.patch.object(nv,"clone_profile",side_effect=fake_clone) as clone, \
                mock.patch.object(nv,"install_tools"), mock.patch.object(nv,"place_exclusive",side_effect=lambda src,dst:src.rename(dst)), \
                mock.patch.object(nv,"run",side_effect=error_once) as run:
            with self.assertRaises(subprocess.CalledProcessError): nv.install()
            self.assertFalse((self.config/".git/juri-lab-ready").exists()); self.assertEqual(clone.call_count,1)
            run.side_effect=None; run.reset_mock(); nv.install()
            self.assertEqual(clone.call_count,1); self.assertTrue((self.config/".git/juri-lab-ready").is_file())
            self.assertIn("+Lazy! restore",run.call_args_list[1].args[0])
            run.reset_mock(); nv.install(); self.assertEqual(run.call_count,1)  # only Xcode prerequisite
            self.assertTrue((self.home/".local/bin/nvim").is_file())

    def test_cli_modes(self):
        for argv,ai,do_editor in (([],True,True),(["--lazyvim-only"],False,True), (["--no-lazyvim"],True,False),
                                   (["--studio-only"],True,False),(["llama"],True,False)):
            a=labctl.parser().parse_args(["install","--noninteractive",*argv])
            with mock.patch.object(labctl,"check_platform"), mock.patch.object(labctl,"choose_root",return_value=False), \
                 mock.patch.object(labctl,"initialize") as init, mock.patch.object(labctl,"build_native_app"), mock.patch.object(labctl,"do_engines"), \
                 mock.patch("vscode_install.install"), mock.patch.object(nv,"install") as editor:
                labctl.install(a); self.assertEqual(init.called,ai); self.assertEqual(editor.called,do_editor)

"""Consent routing only; macOS SSH service is never touched by these tests."""
from pathlib import Path
import sys
import unittest
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import labctl

class Choices(unittest.TestCase):
    def check_install(self, cli, tty, answer, expected):
        args = labctl.parser().parse_args(["install", "--no-vscode", "--no-lazyvim", "--no-import", *cli])
        with mock.patch.object(labctl, "check_platform"), mock.patch.object(labctl, "choose_root", return_value=False), \
             mock.patch.object(labctl, "initialize"), mock.patch.object(labctl, "build_native_app"), mock.patch.object(labctl, "do_engines"), \
             mock.patch.object(labctl.sys.stdin, "isatty", return_value=tty), \
             mock.patch("builtins.input", return_value=answer) as ask, \
             mock.patch.object(labctl, "configure_remote_login") as enable:
            labctl.install(args)
            if expected is None:
                enable.assert_not_called()
            else:
                enable.assert_called_once_with(noninteractive=expected)
            return ask.call_count

    def test_interactive_full_yes_and_no(self):
        self.assertEqual(self.check_install([], True, "y", False), 1)
        self.assertEqual(self.check_install([], True, "", None), 1)
        self.assertEqual(self.check_install(["--all"], True, "n", None), 1)
    def test_noninteractive_unchanged(self):
        self.assertEqual(self.check_install([], False, "yes", None), 0)
        self.assertEqual(self.check_install(["--noninteractive"], True, "yes", None), 0)
    def test_opt_out_and_focused_install_skip_prompt(self):
        self.assertEqual(self.check_install(["--no-remote-login"], True, "yes", None), 0)
        self.assertEqual(self.check_install(["llama"], True, "yes", None), 0)
        self.assertEqual(self.check_install(["--studio-only"], True, "yes", None), 0)
    def test_explicit_enable_focused_and_full(self):
        self.assertEqual(self.check_install(["llama", "--enable-remote-login"], False, "", True), 0)
        self.assertEqual(self.check_install(["--enable-remote-login", "--noninteractive"], True, "", True), 0)
    def test_invalid_modes_reject_before_changes(self):
        for mode in ("--studio-only", "--lazyvim-only"):
            args = labctl.parser().parse_args(["install", mode, "--enable-remote-login"])
            with self.assertRaises(labctl.LabError), mock.patch.object(labctl, "configure_remote_login") as enable:
                labctl.install(args)
            enable.assert_not_called()
    def test_direct_enable_requires_explicit_consent(self):
        with mock.patch.object(labctl.sys.stdin, "isatty", return_value=False), mock.patch.object(labctl, "configure_remote_login") as enable:
            with self.assertRaises(labctl.LabError):
                labctl.remote_login("enable")
            enable.assert_not_called()
            labctl.remote_login("enable", True)
            enable.assert_called_once_with(noninteractive=True)
        with mock.patch.object(labctl.sys.stdin, "isatty", return_value=True), mock.patch("builtins.input", return_value=""), mock.patch.object(labctl, "configure_remote_login") as enable:
            labctl.remote_login("enable")
            enable.assert_not_called()
    def test_install_failure_never_enables_remote_login(self):
        args = labctl.parser().parse_args(["install","--no-vscode","--no-lazyvim","--enable-remote-login"])
        with mock.patch.object(labctl, "check_platform"), mock.patch.object(labctl, "choose_root", return_value=False), mock.patch.object(labctl,"initialize"), mock.patch.object(labctl,"build_native_app"), mock.patch.object(labctl,"do_engines",side_effect=labctl.LabError("engine failed")), mock.patch.object(labctl,"configure_remote_login") as enable:
            with self.assertRaises(labctl.LabError):
                labctl.install(args)
            enable.assert_not_called()

if __name__ == "__main__":
    unittest.main()

"""Mocked macOS commands/policies only; never invoke real sudo or SSH setup."""
import contextlib
import io
import plistlib
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ssh_setup as ssh

USER=ssh.Account("juri",501,"12345678-1234-1234-1234-123456789abc")
ONLY=ssh.AccessList((USER.name,), (USER.guid,), (), 399)
EMPTY=ssh.AccessList((), (), (), 399)
SHARED=ssh.AccessList((USER.name,"other"), (USER.guid,), (), 399)

class FakeMac:
    def __init__(self, *, enabled=False, acl=None, conflicts=False, failure=None):
        self.on=enabled; self.acl=acl; self.conflicts=conflicts; self.failure=failure; self.actions=[]
    def account(self): return USER
    def authorize(self):
        self.actions.append("authorize")
        if self.failure=="authorization":raise ssh.SetupError("Denied")
    def login_enabled(self, elevated=False):
        self.actions.append("status")
        if self.failure=="post-status" and self.on:raise ssh.SetupError("Unreadable")
        return self.on
    def current_acl(self):
        self.actions.append("read-acl")
        return self.acl
    def conflicting_acl(self): return self.conflicts
    def verify_native_sacl(self):
        self.actions.append("verify-pam")
        if self.failure=="pam":raise ssh.SetupError("Customized")
    def primary_group_users(self,acl):
        return ("other",) if self.failure=="primary" else ()
    def create_acl(self):
        self.actions.append("create")
        if self.acl is not None:raise AssertionError("must not replace existing ACL")
        self.acl=EMPTY
    def add_account(self,account):
        self.actions.append("add")
        assert account==USER and self.acl==EMPTY
        if self.failure=="add":raise ssh.SetupError("Denied")
        self.acl=ONLY
    def confirm_member(self,account):return self.acl==ONLY
    def enable_login(self):
        self.actions.append("enable")
        assert self.acl==ONLY and not self.on
        if self.failure=="enable-off":raise ssh.SetupError("privacy policy denied")
        self.on=True
        if self.failure=="enable-error":raise ssh.SetupError("partial failure")
        if self.failure=="post-acl":self.acl=SHARED
    def rollback_login(self):
        self.actions.append("rollback");self.on=False

class RemoteSetupTests(unittest.TestCase):
    def activate(self,system):
        with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
            return ssh.activate(system)
    def test_fresh_acl_then_enable(self):
        s=FakeMac();self.assertTrue(self.activate(s))
        self.assertTrue(s.on);self.assertEqual(s.acl,ONLY)
        self.assertLess(s.actions.index("create"),s.actions.index("add"))
        self.assertLess(s.actions.index("add"),s.actions.index("enable"))
        self.assertGreater(s.actions.count("verify-pam"),1)
    def test_existing_exact_off_reused(self):
        s=FakeMac(acl=ONLY);self.assertTrue(self.activate(s))
        self.assertTrue(s.on);self.assertNotIn("create",s.actions);self.assertNotIn("add",s.actions)
    def test_existing_on_never_changed(self):
        for acl in (ONLY,SHARED,None):
            s=FakeMac(enabled=True,acl=acl)
            self.assertEqual(self.activate(s),acl==ONLY)
            self.assertTrue(s.on);self.assertEqual(s.acl,acl)
            self.assertFalse(set(s.actions)&{"create","add","enable","rollback"})
    def test_other_empty_nested_or_disabled_policy_preserved(self):
        for acl,conflicts in [(SHARED,False),(EMPTY,False),(None,True),
                              (ssh.AccessList((USER.name,),(),("nested",),399),False)]:
            s=FakeMac(acl=acl,conflicts=conflicts)
            self.assertFalse(self.activate(s));self.assertFalse(s.on);self.assertEqual(s.acl,acl)
            self.assertFalse(set(s.actions)&{"create","add","enable","rollback"})
    def test_permission_or_pam_unknown_no_writes(self):
        for cause in ("authorization","pam"):
            s=FakeMac(failure=cause);self.assertFalse(self.activate(s));self.assertIsNone(s.acl)
            self.assertFalse(set(s.actions)&{"create","add","enable","rollback"})
    def test_primary_group_and_failed_add_deny_enable(self):
        for cause in ("primary","add"):
            s=FakeMac(failure=cause)
            self.assertFalse(self.activate(s));self.assertFalse(s.on)
            self.assertNotIn("enable",s.actions);self.assertEqual(s.acl,EMPTY)
    def test_tcc_enable_denied_keeps_service_off(self):
        s=FakeMac(failure="enable-off")
        self.assertFalse(self.activate(s));self.assertFalse(s.on);self.assertEqual(s.acl,ONLY)
        self.assertNotIn("rollback",s.actions)
    def test_post_enable_failures_rollback_only_new_activation(self):
        for cause in ("enable-error","post-acl","post-status"):
            s=FakeMac(failure=cause)
            self.assertFalse(self.activate(s));self.assertFalse(s.on)
            self.assertEqual(s.actions.count("rollback"),1)
    def test_plist_group_parsing(self):
        attrs={"dsAttrTypeStandard:RecordName":[ssh.GROUP],
               "dsAttrTypeStandard:PrimaryGroupID":["399"],
               "dsAttrTypeStandard:GroupMembership":[USER.name],
               "dsAttrTypeStandard:GroupMembers":[USER.guid.upper()]}
        parsed=ssh.parse_directory_record(plistlib.dumps(attrs).decode())
        self.assertEqual(ssh.access_list(parsed),ONLY)
        attrs["dsAttrTypeStandard:NestedGroups"]=[USER.guid]
        self.assertFalse(ssh.access_list(attrs).is_only(USER))
        with self.assertRaises(ssh.SetupError):ssh.parse_directory_record("not a plist")
    def test_absent_search_vs_shadow_conflict(self):
        s=ssh.MacSystem()
        with patch.object(s,"group_names",side_effect=[{"staff"},{"staff"}]):
            self.assertIsNone(s.current_acl())
        with patch.object(s,"group_names",side_effect=[{"staff"},{ssh.GROUP}]):
            with self.assertRaises(ssh.SetupError):s.current_acl()
        with patch.object(s,"group_names",side_effect=[{"staff"},{ssh.ALL_SERVICES_GROUP}]):
            self.assertTrue(s.conflicting_acl())
    def test_exact_system_status_and_no_shell(self):
        s=ssh.MacSystem()
        with patch.object(ssh.subprocess,"run",return_value=subprocess.CompletedProcess([],0,"Remote Login: Off\n","")) as run:
            self.assertFalse(s.login_enabled(elevated=True))
            args,kwargs=run.call_args
            self.assertEqual(args[0],[ssh.SUDO,"-n",ssh.SYSTEMSETUP,"-getremotelogin"])
            self.assertNotIn("shell",kwargs)
            self.assertEqual(kwargs["stdin"],subprocess.DEVNULL)
        with patch.object(s,"_checked",return_value="Remote Login: Unknown"):
            with self.assertRaises(ssh.SetupError):s.login_enabled()
    def test_non_mac_fails_closed(self):
        with patch.object(ssh.sys,"platform","linux"), patch.object(ssh.subprocess,"run") as run:
            with contextlib.redirect_stdout(io.StringIO()),contextlib.redirect_stderr(io.StringIO()):
                self.assertFalse(ssh.configure_remote_login(noninteractive=True))
            run.assert_not_called()

if __name__=="__main__":unittest.main()

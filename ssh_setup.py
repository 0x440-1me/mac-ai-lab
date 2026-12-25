"""Opt-in macOS Remote Login. Never run a system-changing command by default.

Apple's systemsetup is the supported switch. The macOS SSH PAM service uses
the local Service ACL (SACL). Only construct/extend an unambiguous empty,
disabled service configuration, then verify one-account access before and
after switching it on. An existing enabled/shared/custom policy is not
rewritten. When macOS refuses the CLI, use System Settings instead.
"""
from __future__ import annotations

import os
import plistlib
import pwd
import re
import subprocess
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

SYSTEMSETUP = "/usr/sbin/systemsetup"
DSCL = "/usr/bin/dscl"
DSEDITGROUP = "/usr/sbin/dseditgroup"
SSHD = "/usr/sbin/sshd"
SUDO = "/usr/bin/sudo"
SSH_KEYGEN = "/usr/bin/ssh-keygen"
NODE = "/Local/Default"
SEARCH_NODE = "/Search"
GROUP = "com.apple.access_ssh"
DISABLED_GROUP = "com.apple.access_ssh-disabled"
ALL_SERVICES_GROUP = "com.apple.access_all_services"
SSH_PAM = Path("/etc/pam.d/sshd")
HOST_KEY = Path("/etc/ssh/ssh_host_ed25519_key.pub")


class SetupError(RuntimeError):
    pass


@dataclass(frozen=True)
class Account:
    name: str
    uid: int
    guid: str


@dataclass(frozen=True)
class AccessList:
    direct_names: tuple[str, ...]
    direct_guids: tuple[str, ...]
    nested_groups: tuple[str, ...]
    primary_gid: int

    def empty(self) -> bool:
        return not (self.direct_names or self.direct_guids or self.nested_groups)

    def is_only(self, account: Account) -> bool:
        return (not self.nested_groups
                and bool(self.direct_names or self.direct_guids)
                and set(self.direct_names) <= {account.name}
                and set(self.direct_guids) <= {account.guid})


def _values(record: dict, name: str) -> tuple[str, ...]:
    key = "dsAttrTypeStandard:" + name
    if key in record and name in record and record[key] != record[name]:
        raise SetupError(f"Ambiguous directory attribute: {name}")
    value = record.get(key, record.get(name, []))
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)) or not all(isinstance(v, str) for v in value):
        raise SetupError(f"Unrecognized directory attribute: {name}")
    return tuple(value)


def _guid(value: str) -> str:
    try:
        return str(uuid.UUID(value)).lower()
    except (AttributeError, ValueError) as exc:
        raise SetupError("Unrecognized directory UUID") from exc


def parse_directory_record(raw: str) -> dict:
    if len(raw) > 512 * 1024:
        raise SetupError("Unexpectedly large local directory record")
    try:
        result = plistlib.loads(raw.encode())
    except (ValueError, plistlib.InvalidFileException, OverflowError) as exc:
        raise SetupError("Could not verify Apple's structured directory record") from exc
    if not isinstance(result, dict):
        raise SetupError("Unrecognized local directory record")
    return result


def access_list(record: dict) -> AccessList:
    names = _values(record, "RecordName")
    if names != (GROUP,):
        raise SetupError("SSH ACL record name is ambiguous")
    gids = _values(record, "PrimaryGroupID")
    if len(gids) != 1 or not re.fullmatch(r"[0-9]{1,10}", gids[0]):
        raise SetupError("SSH ACL primary group ID is unknown")
    gid = int(gids[0])
    if gid < 1:
        raise SetupError("Unexpected SSH ACL group ID")
    # Both representations may be present. No other names, UUIDs or nested
    # groups can be accepted as a single-account ACL.
    return AccessList(_values(record, "GroupMembership"),
                      tuple(_guid(v) for v in _values(record, "GroupMembers")),
                      _values(record, "NestedGroups"), gid)


class MacSystem:
    """A narrow, fixed-argv interface to Apple system commands."""
    def __init__(self, noninteractive=False):
        self.noninteractive = noninteractive

    @staticmethod
    def require_mac():
        if sys.platform != "darwin":
            raise SetupError("Remote Login setup is only available on macOS.")

    def _cmd(self, argv, *, elevated=False, answer=None):
        # The parent process is never root. No shell, inherited sudo commands,
        # passwords, alternate executables, or configurable OS command args.
        cmd = ([SUDO, "-n"] if elevated else []) + list(argv)
        env = dict(os.environ, LC_ALL="C", LANG="C")
        kwargs = {"input": answer} if answer is not None else {"stdin": subprocess.DEVNULL}
        try:
            return subprocess.run(cmd, text=True, capture_output=True,
                                  env=env, timeout=30, check=False, **kwargs)
        except (OSError, subprocess.SubprocessError) as exc:
            raise SetupError(f"Could not run {Path(argv[0]).name}") from exc

    def _checked(self, argv, *, elevated=False, answer=None):
        result = self._cmd(argv, elevated=elevated, answer=answer)
        if result.returncode != 0:
            raise SetupError(f"{Path(argv[0]).name} did not complete (exit {result.returncode}).")
        return result.stdout

    def authorize(self):
        self.require_mac()
        if os.getuid() == 0:
            raise SetupError("Run the installer as your own normal Mac account, not sudo.")
        # In a local Terminal let the operating system ask for authorization
        # normally, even when the caller selected noninteractive installation.
        # Headless calls require an existing sudo ticket; never pipe a password.
        command = [SUDO, "-v"] if sys.stdin.isatty() else [SUDO, "-n", "-v"]
        try:
            result = subprocess.run(command, check=False)
        except OSError as exc:
            raise SetupError("Could not request native macOS administrator authorization.") from exc
        if result.returncode:
            raise SetupError("Administrator authorization was declined or unavailable.")

    def record(self, path: str, node=NODE):
        result = self._cmd([DSCL, "-plist", node, "-read", path])
        if result.returncode:
            # Do not mistake denial, an unavailable node or parse failure for
            # an absent record and then create/overwrite something.
            error = result.stderr + "\n" + result.stdout
            if "eDSRecordNotFound" in error or re.search(r"DS Error:\s*-14136\b", error):
                return None
            raise SetupError("Could not inspect the local SSH service access list.")
        return parse_directory_record(result.stdout)

    def account(self):
        self.require_mac()
        real_uid = os.getuid()
        if real_uid < 501 or os.geteuid() != real_uid:
            raise SetupError("Run setup from a normal Mac user's own local session.")
        try:
            if Path("/dev/console").stat().st_uid != real_uid:
                raise SetupError("Run Remote Login setup in the local Mac console session, not a remote SSH/admin session.")
            name = pwd.getpwuid(real_uid).pw_name
        except (OSError, KeyError) as exc:
            raise SetupError("Could not verify the local console account.") from exc
        if not re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}", name):
            raise SetupError("The local account name is not safely supported by the automatic setup.")
        value = self.record("/Users/" + name)
        if value is None or _values(value, "UniqueID") != (str(real_uid),):
            raise SetupError("The active account lacks a verified local directory record.")
        names = _values(value, "RecordName")
        gids = _values(value, "GeneratedUID")
        if name not in names or len(gids) != 1:
            raise SetupError("The local console account identity is ambiguous.")
        identity = Account(name, real_uid, _guid(gids[0]))
        # Ensure the system search policy resolves the same UID and UUID.
        effective = self.record("/Users/" + name, SEARCH_NODE)
        if effective is None or _values(effective, "UniqueID") != (str(real_uid),):
            raise SetupError("The console account is shadowed in the search directory.")
        eg = _values(effective, "GeneratedUID")
        if len(eg)!=1 or _guid(eg[0])!=identity.guid:
            raise SetupError("The console account's search identity differs from its local record.")
        return identity

    def login_enabled(self, elevated=False):
        out = self._checked([SYSTEMSETUP, "-getremotelogin"], elevated=elevated).strip()
        match = re.fullmatch(r"Remote Login:\s*(On|Off)", out, re.I)
        if not match:
            raise SetupError("The current Remote Login status is unrecognized.")
        return match[1].lower() == "on"

    def verify_native_sacl(self):
        # Apple's account stack must remain intact. A customized sufficient or
        # include rule could short-circuit the SACL; refuse rather than edit.
        try:
            pam = SSH_PAM.read_text()
        except OSError as exc:
            raise SetupError("Could not verify macOS's native SSH account access check.") from exc
        account_lines = []
        for line in pam.splitlines():
            parts = line.partition("#")[0].split()
            if parts and parts[0] == "account":
                if len(parts) < 3:
                    raise SetupError("SSH has an unverified PAM account rule.")
                account_lines.append((parts[1], Path(parts[2]).name, *parts[3:]))
        expected = [("required", "pam_nologin.so"),
                    ("required", "pam_sacl.so", "sacl_service=ssh"),
                    ("required", "pam_opendirectory.so")]
        if account_lines != expected:
            raise SetupError("SSH has a customized/unverified PAM account policy.")
        # This can fail on a completely fresh Mac without generated host
        # keys. Fall back to Sharing rather than generating or replacing keys.
        config = self._checked([SSHD, "-T"], elevated=True)
        if not re.search(r"(?m)^usepam\s+yes\s*$", config):
            raise SetupError("The effective SSH configuration does not verify native PAM restrictions.")

    def group_names(self, node):
        raw = self._checked([DSCL, node, "-list", "/Groups"])
        # Exact lookup, with successful directory listing. Unknown output must
        # not be interpreted as missing groups.
        if not raw.strip() or len(raw)>2*1024*1024:
            raise SetupError("Could not verify the local/search directory group list.")
        names = tuple(line.strip() for line in raw.splitlines() if line.strip())
        if not all(re.fullmatch(r"[^\s:/]+", name) for name in names):
            raise SetupError("Could not safely parse local/search directory groups.")
        return set(names)

    def current_acl(self):
        local_names = self.group_names(NODE)
        search_names = self.group_names(SEARCH_NODE)
        if GROUP not in local_names and GROUP not in search_names:
            return None
        if GROUP not in local_names or GROUP not in search_names:
            raise SetupError("SSH access group resolves differently in local and search directories.")
        value = self.record("/Groups/" + GROUP)
        effective = self.record("/Groups/" + GROUP, SEARCH_NODE)
        if value is None or effective is None:
            raise SetupError("SSH access group disappeared during inspection.")
        local_guid = _values(value, "GeneratedUID")
        search_guid = _values(effective, "GeneratedUID")
        if len(local_guid)!=1 or len(search_guid)!=1 or _guid(local_guid[0])!=_guid(search_guid[0]):
            raise SetupError("SSH access group is shadowed by another directory record.")
        local = access_list(value)
        if local != access_list(effective):
            raise SetupError("SSH membership differs between local and search directories.")
        return local

    def conflicting_acl(self):
        groups = self.group_names(NODE) | self.group_names(SEARCH_NODE)
        return bool({DISABLED_GROUP, ALL_SERVICES_GROUP,
                     ALL_SERVICES_GROUP+"-disabled"} & groups)

    def primary_group_users(self, group: AccessList):
        # Primary-group membership and directory shadowing are other ways an
        # account could be a group member, even with an empty direct list.
        users = set()
        for node in (NODE, SEARCH_NODE):
            out = self._checked([DSCL, node, "-search", "/Users", "PrimaryGroupID", str(group.primary_gid)])
            for line in out.splitlines():
                if not line.strip():
                    continue
                parts = line.split()
                if len(parts) != 2 or parts[1] != str(group.primary_gid):
                    raise SetupError("Could not interpret local/search primary-group membership.")
                users.add(parts[0])
        return tuple(sorted(users))

    def create_acl(self):
        # No option to overwrite. The initial absence check is repeated and
        # stdin is closed; an unexpected existing-record prompt cannot be
        # confirmed by the script.
        if self.current_acl() is not None or self.conflicting_acl():
            raise SetupError("An SSH access policy appeared; not replacing it.")
        self._checked([DSEDITGROUP, "-o", "create", "-n", NODE, "-r", "Remote Login Group", "-T", "group", GROUP], elevated=True)

    def add_account(self, account):
        self._checked([DSEDITGROUP, "-o", "edit", "-n", NODE, "-a", account.name, "-t", "user", GROUP],
                      elevated=True)

    def confirm_member(self, account):
        out = self._checked([DSEDITGROUP, "-o", "checkmember", "-n", NODE, "-m", account.name, GROUP])
        return bool(re.match(r"(?i)^yes(?:\s|$)", out.strip()))

    def enable_login(self):
        self._checked([SYSTEMSETUP, "-setremotelogin", "on"], elevated=True)

    def rollback_login(self):
        # Only used when our own on-call left a previously OFF service with
        # an unverified access list. This is run at the local console. sudo -n
        # means the literal confirmation is not interpreted as a password.
        self._checked([SYSTEMSETUP, "-setremotelogin", "off"], elevated=True, answer="yes\n")
        if self.login_enabled(elevated=True):
            raise SetupError("Could not confirm that the service was switched off.")

    def fingerprint(self):
        if not HOST_KEY.is_file():
            return None
        result = self._cmd([SSH_KEYGEN, "-lf", str(HOST_KEY)])
        if result.returncode:
            return None
        # Report the public fingerprint, never a private key or password.
        match = re.search(r"\bSHA256:[A-Za-z0-9+/=]+\b", result.stdout)
        return match[0] if match else None


def _manual(reason):
    print("Remote Login: not changed further. " + reason, file=sys.stderr)
    print("Finish locally in System Settings → General → Sharing → Remote Login.")
    print("Choose Only these users and select your intended Mac account; preserve any users you already rely on.")
    print("Do not turn on full disk access for remote users for AI Lab. Do not expose the dashboard or inference ports.")
    print("See docs/remote-access.md or run ./lab remote-login status.")
    return False


def _verified_single(system, acl, account):
    return (acl is not None and acl.is_only(account)
            and not system.conflicting_acl()
            and set(system.primary_group_users(acl)) <= {account.name}
            and system.confirm_member(account))


def activate(system: MacSystem):
    """Returns True only after verifying the restrictive service state."""
    changed_acl = False
    attempted_enable = False
    def fallback(reason):
        if changed_acl:
            print("Setup may have created the restricted group or added your account while SSH was off; existing users were not removed.")
        return _manual(reason)
    try:
        account = system.account()
        print("Remote Login opt-in: local account " + account.name)
        system.authorize()
        was_on = system.login_enabled(elevated=True)
        acl = system.current_acl()
        if was_on:
            # Never rewrite an existing live policy or add users to it.
            if _verified_single(system, acl, account):
                system.verify_native_sacl()
                print("Remote Login is already on for the selected account; existing configuration unchanged.")
                return True
            return fallback("Remote Login is already on with an existing or unverified access policy. It was left untouched.")
        if system.conflicting_acl():
            return fallback("An existing disabled/shared SSH service access policy needs review; it was left untouched.")
        system.verify_native_sacl()
        if acl is not None and not acl.is_only(account):
            return fallback("The existing SSH allowlist is empty, shared, nested or otherwise not solely this account; it was left untouched.")
        if acl is None:
            # Explicit user consent permits creating only this service ACL;
            # do not amend existing access lists, disabled records or groups.
            if system.login_enabled(elevated=True):
                return fallback("Remote Login changed while checking; no mutation was attempted.")
            changed_acl = True
            system.create_acl()
            acl = system.current_acl()
        if acl is None or not (acl.empty() or acl.is_only(account)) or system.conflicting_acl():
            return fallback("Could not establish a verified empty or single-account SSH access group; SSH was not enabled.")
        if set(system.primary_group_users(acl)) - {account.name}:
            return fallback("The access group's primary ID belongs to another account; SSH was not enabled.")
        if acl.empty():
            if system.login_enabled(elevated=True):
                return fallback("Remote Login changed while checking; no membership was added.")
            changed_acl = True
            system.add_account(account)
            acl = system.current_acl()
        if not _verified_single(system, acl, account):
            return fallback("Single-account SSH access could not be verified; SSH was not enabled.")
        # One last fresh status + account-list check before changing Apple's
        # actual Remote Login switch. Existing groups are never deleted.
        if system.login_enabled(elevated=True):
            return fallback("Remote Login changed while checking; the existing live state was left alone.")
        attempted_enable = True
        system.enable_login()
        if not system.login_enabled(elevated=True) or not _verified_single(system, system.current_acl(), account):
            raise SetupError("The new Remote Login state or one-account restriction could not be confirmed.")
        system.verify_native_sacl()
        print("Remote Login: On; verified only the intended local account in the SSH service ACL.")
        return True
    except SetupError as exc:
        # Only after our attempted change from initially confirmed Off:
        # restore Off even if the follow-up status cannot be read. A CLI
        # error is not proof that the SSH daemon did not start.
        if attempted_enable:
            try:
                current_on = system.login_enabled(elevated=True)
            except SetupError:
                current_on = None
            try:
                if current_on is not False:
                    system.rollback_login()
                    print("Rolled back this setup's Remote Login switch; verified Off.")
                else:
                    print("Remote Login remains Off.")
            except SetupError:
                print("WARNING: Could not verify or restore the Remote Login switch. Check Sharing immediately at the local Mac console; turn Remote Login off if the access list is not verified.",
                      file=sys.stderr)
        if changed_acl:
            print("This setup may have created the restricted group or added your account while SSH was off; existing groups/users were not removed. Review Sharing before enabling.")
        return _manual(str(exc))


def configure_remote_login(noninteractive=False):
    """Called only after the installer or standalone command receives consent."""
    system = MacSystem(noninteractive=noninteractive)
    try:
        system.require_mac()
    except SetupError as exc:
        return _manual(str(exc))
    success = activate(system)
    if success:
        try:
            fp = system.fingerprint()
        except SetupError:
            fp = None
        print("Mac's locally observed SSH host fingerprint:", fp or "not yet available; check the public key on the Mac before pairing.")
        print("Use Ribbon AI Lab on your Windows PC with strict host-key verification; forward only dashboard port 8787.")
    return success


def remote_login_status():
    """Read-only. Never silently request administrator authorization."""
    system = MacSystem()
    try:
        system.require_mac()
        try:
            enabled = system.login_enabled()
        except SetupError:
            enabled = system.login_enabled(elevated=True)  # sudo -n only
        print("Remote Login:", "On" if enabled else "Off")
        acl = system.current_acl()
        if system.conflicting_acl() or acl is None:
            print("Access: no verified single-account SSH service list. Inspect Sharing before pairing.")
        else:
            account = system.account()
            if _verified_single(system, acl, account):
                print("SSH service ACL: only " + account.name + " (directory membership verified)")
            else:
                print("SSH service ACL is not verified as single-account. Review Only these users in Sharing.")
        fp = system.fingerprint()
        if fp:
            print("Local SSH host fingerprint:", fp)
        return True
    except SetupError as exc:
        print("Remote Login status not verified: " + str(exc), file=sys.stderr)
        print("Check System Settings → General → Sharing, or run sudo systemsetup -getremotelogin locally.")
        return False

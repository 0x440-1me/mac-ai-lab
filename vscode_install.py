"""Install the normal macOS app. This deliberately never uses the managed AI Lab home."""
import ctypes
import os
from pathlib import Path
import platform
import subprocess
import tempfile
import zipfile

APPLICATIONS = Path("/Applications")
APP_NAME = "Visual Studio Code.app"
URL = "https://update.code.visualstudio.com/latest/darwin-arm64/stable"
REQUIREMENT = 'anchor apple generic and identifier "com.microsoft.VSCode" and certificate leaf[subject.OU] = "UBF8T346G9"'
MANUAL = "Download Apple silicon VS Code from https://code.visualstudio.com/download and drag Visual Studio Code.app into /Applications using Finder (authenticate if asked). Then rerun setup."

def verify_app(app):
    if app.is_symlink() or not app.is_dir():
        raise OSError(f"Not a regular VS Code app bundle: {app}. Nothing replaced.")
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=" + REQUIREMENT, str(app)], check=True)
    subprocess.run(["/usr/sbin/spctl", "--assess", "--type", "execute", str(app)], check=True)
    # Accept both native arm64 and a previous universal binary, not Intel-only.
    import plistlib
    with (app / "Contents/Info.plist").open("rb") as f:
        executable = plistlib.load(f).get("CFBundleExecutable", "")
    if not executable or Path(executable).name != executable or executable in (".", ".."):
        raise OSError("Invalid VS Code executable in signed app.")
    subprocess.run(["/usr/bin/lipo", str(app / "Contents/MacOS" / executable), "-verify_arch", "arm64"], check=True)

def place_exclusive(src, dst):
    # Both paths live on the same Applications volume. Never replace a bundle
    # even if another installer created it after our existence check.
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(os.fsencode(src), os.fsencode(dst), 4) != 0:  # Darwin RENAME_EXCL
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(dst))

def fetch_bundle(folder):
    archive = folder / "vscode.zip"
    subprocess.run(["/usr/bin/curl", "-q", "--fail", "--location", "--proto", "=https",
                    "--proto-redir", "=https", "--retry", "2", "--connect-timeout", "20",
                    "--output", str(archive), URL], check=True)
    if not zipfile.is_zipfile(archive):
        raise OSError("Microsoft did not return the expected VS Code ZIP; nothing installed.")
    extracted = folder / "unpacked"
    extracted.mkdir()
    subprocess.run(["/usr/bin/ditto", "-x", "-k", str(archive), str(extracted)], check=True)
    return extracted / APP_NAME

def install():
    if platform.system() != "Darwin" or platform.machine() != "arm64" or os.getuid() == 0:
        raise OSError("Use a native arm64 Terminal as your normal user on the Mac to install VS Code.")
    app = APPLICATIONS / APP_NAME
    if os.path.lexists(app):
        verify_app(app)
        print(f"Verified existing VS Code; left it unchanged: {app}", flush=True)
        return
    if not os.access(APPLICATIONS, os.W_OK):
        raise PermissionError(MANUAL)
    with tempfile.TemporaryDirectory(prefix="mac-ai-lab-vscode-") as tmp:
        source = fetch_bundle(Path(tmp))
        verify_app(source)
        try:
            with tempfile.TemporaryDirectory(prefix=".mac-ai-lab-vscode-", dir=APPLICATIONS) as staging:
                staged = Path(staging) / APP_NAME
                # Keep the signed bundle, links, and extended attributes intact.
                subprocess.run(["/usr/bin/ditto", str(source), str(staged)], check=True)
                verify_app(staged)
                place_exclusive(staged, app)
        except PermissionError as exc:
            raise PermissionError(MANUAL) from exc
    print(f"Installed verified VS Code: {app}", flush=True)

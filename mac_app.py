"""Build the local Apple Silicon GUI inside the owned AI Lab, never /Applications."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import shutil
import subprocess
import tempfile
import time
import uuid

APP_NAME = "Ribbon AI Lab.app"
BUNDLE_ID = "com.ribbon.ailab"
EXECUTABLE = "RibbonAILab"
FORMAT = "ribbon-ai-lab-app-v1"
RUNTIME_FILES = ("labctl.py", "studio.py", "llama_engine.py", "mlx_engine.py", "vllm_engine.py", "gguf_catalog.py", "lan_bridge.py", "model_gateway.py", "model_profiles.py", "model_tuning.py", "env.sh",
                 "web/index.html", "web/studio.js", "web/studio.css", "web/icon.svg")
BUILD_FILES = ("mac_app.py", "native/main.swift", "native/RibbonAI.icns")


def fingerprint(repo):
    result = hashlib.sha256()
    for name in RUNTIME_FILES + BUILD_FILES:
        path = repo / name
        if path.is_symlink() or not path.is_file():
            raise OSError(f"Missing regular app source: {name}")
        result.update(name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


def plist():
    return {"CFBundleName": "Ribbon AI Lab", "CFBundleDisplayName": "Ribbon AI Lab", "CFBundleExecutable": EXECUTABLE,
            "CFBundleIdentifier": BUNDLE_ID, "CFBundlePackageType": "APPL", "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleShortVersionString": "1.0.0", "CFBundleVersion": "1", "CFBundleIconFile": "RibbonAI.icns",
            "LSMinimumSystemVersion": "15.0", "NSHighResolutionCapable": True, "NSPrincipalClass": "NSApplication",
            # macOS 14+ supports a single IP in ATS exception domains; don't allow arbitrary loads.
            "NSAppTransportSecurity": {"NSExceptionDomains": {"127.0.0.1": {"NSExceptionAllowsInsecureHTTPLoads": True}}}}


def receipt(app):
    return app / "Contents" / "Resources" / "build-receipt.json"


def verify_shape(app):
    if app.is_symlink() or not app.is_dir() or app.stat().st_uid != os.getuid():
        raise OSError(f"Not an owned Ribbon AI Lab app: {app}. Left unchanged.")
    for name in ("Contents", "Contents/MacOS", "Contents/Resources", "Contents/Resources/runtime"):
        path = app / name
        if path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid():
            raise OSError(f"Unexpected bundle path: {path}. Left unchanged.")
    plist_path = app / "Contents/Info.plist"
    exe = app / "Contents/MacOS" / EXECUTABLE
    if any(p.is_symlink() or not p.is_file() for p in (plist_path, exe, receipt(app))):
        raise OSError(f"Incomplete or linked App bundle: {app}. Left unchanged.")
    try:
        with plist_path.open("rb") as f:
            info = plistlib.load(f)
        data = json.loads(receipt(app).read_text())
    except (OSError, ValueError, plistlib.InvalidFileException) as exc:
        raise OSError(f"Invalid existing app receipt: {app}. Left unchanged.") from exc
    if not isinstance(info, dict) or info.get("CFBundleIdentifier") != BUNDLE_ID or info.get("CFBundleExecutable") != EXECUTABLE:
        raise OSError(f"Unrecognized app bundle at {app}. Left unchanged.")
    if not isinstance(data, dict) or data.get("format") != FORMAT or not isinstance(data.get("fingerprint"), str):
        raise OSError(f"Unrecognized app build receipt at {app}. Left unchanged.")
    subprocess.run(["/usr/bin/lipo", str(exe), "-verify_arch", "arm64"], check=True)
    subprocess.run(["/usr/bin/codesign", "--verify", "--deep", "--strict", "-R=identifier \""+BUNDLE_ID+"\"", str(app)], check=True)
    return data


def place_exclusive(src, dst):
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(os.fsencode(src), os.fsencode(dst), 4) != 0:  # Darwin RENAME_EXCL
        number = ctypes.get_errno()
        raise OSError(number, os.strerror(number), str(dst))


def build_bundle(repo, stage, digest):
    app = stage / APP_NAME
    contents = app / "Contents"
    binary = contents / "MacOS"
    resources = contents / "Resources"
    runtime = resources / "runtime"
    binary.mkdir(parents=True)
    runtime.mkdir(parents=True)
    for name in RUNTIME_FILES:
        dest = runtime / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(repo / name, dest)
    (contents / "Info.plist").write_bytes(plistlib.dumps(plist()))
    shutil.copyfile(repo / "native/RibbonAI.icns", resources / "RibbonAI.icns")
    receipt(app).write_text(json.dumps({"format": FORMAT, "fingerprint": digest}, sort_keys=True)+"\n")
    cache = stage / "module-cache"; cache.mkdir()
    tmp = stage / "swift-tmp"; tmp.mkdir()
    # Build from checked-in source with Apple's installed tools. No extra SDK,
    # interpreter, package manager, browser engine or download is needed.
    native_env = dict(os.environ, TMPDIR=str(tmp)+"/", CLANG_MODULE_CACHE_PATH=str(cache))
    subprocess.run(["/usr/bin/xcrun", "--sdk", "macosx", "swiftc", "-swift-version", "5", "-target", "arm64-apple-macosx15.0",
                    "-module-cache-path", str(cache), "-O", "-framework", "AppKit", "-framework", "WebKit",
                    str(repo / "native/main.swift"), "-o", str(binary / EXECUTABLE)], env=native_env, check=True)
    # This is a locally compiled and ad-hoc-signed app, not a notarized download.
    # No quarantine or Gatekeeper policy is changed.
    subprocess.run(["/usr/bin/codesign", "--sign", "-", "--identifier", BUNDLE_ID, str(app)], check=True)
    verify_shape(app)
    return app


def install(root, repo, studio_running=False):
    if platform.system() != "Darwin" or platform.machine() != "arm64" or os.getuid() == 0:
        raise OSError("Build Ribbon AI Lab on the Mac using an ordinary native arm64 Terminal account.")
    app = root / APP_NAME
    digest = fingerprint(repo)
    old = None
    if os.path.lexists(app):
        old = verify_shape(app)
        if old["fingerprint"] == digest:
            print(f"Verified existing Ribbon AI Lab app: {app}", flush=True)
            return app
        if studio_running:
            raise OSError("App update requires you to quit Ribbon AI Lab and stop Studio first (./lab stop). Existing app left unchanged.")
        result = subprocess.run(["/usr/bin/pgrep", "-x", EXECUTABLE], capture_output=True)
        if result.returncode == 0:
            raise OSError("Quit Ribbon AI Lab in every open window before updating the app. Existing app left unchanged.")
        if result.returncode != 1:
            raise OSError("Could not determine whether the app is open; existing app left unchanged.")
    with tempfile.TemporaryDirectory(prefix=".ribbon-app-", dir=root) as folder:
        staged = build_bundle(repo, Path(folder), digest)
        if old is not None:
            if verify_shape(app) != old:
                raise OSError("Installed app changed during update. Left it unchanged.")
            backup = root / "packages" / ("ribbon-app-retired-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
            place_exclusive(app, backup)
            try:
                place_exclusive(staged, app)
            except BaseException:
                if not os.path.lexists(app):
                    place_exclusive(backup, app)
                raise
            print(f"Previous managed app saved (not deleted): {backup}", flush=True)
        else:
            place_exclusive(staged, app)
    print(f"Installed native Ribbon AI Lab: {app}", flush=True)
    return app


def open_app(root):
    if platform.system() != "Darwin":
        raise OSError("Open the native app on the Mac, or use ./lab start and the local browser dashboard.")
    app = root / APP_NAME
    verify_shape(app)
    subprocess.run(["/usr/bin/open", str(app)], check=True)

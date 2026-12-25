#!/usr/bin/env python3
"""An isolated lab controller; only stdlib required. Never kills by saved PID."""
import argparse
import fcntl
import http.client
import json
import os
from pathlib import Path
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
import uuid

REPO = Path(__file__).resolve().parent
USER_HOME = Path(os.environ.get("AI_LAB_USER_HOME", str(Path.home()))).resolve()
POINTER = REPO / ".ai-lab-location"
RAW_ROOT = os.environ.get("AI_LAB_ROOT", str(USER_HOME / "AI-Lab"))
ROOT = Path(RAW_ROOT).expanduser().resolve()
MARKER = ROOT / ".ai-lab-owned.json"
DIRECTORIES = (
    "home", "bin", "envs", "tools", "python", "cache", "config", "data",
    "state", "tmp", "packages", "engines", "logs", "run", "studio",
    "models", "models/gguf", "models/library", "models/huggingface",
    "data/hermes", "data/hermes-desktop",
)
ENGINES = ("llama", "mlx", "vllm", "hermes", "hermes-desktop")
STUDIO_URL = "http://127.0.0.1:8787/"
LLAMA_PORT = 8080
MLX_PORT = 8081
VLLM_PORT = 8082
STUDIO_PORT = 8787
SHUTDOWN_SECONDS = 50
SYS_PYTHON = sys.executable

class LabError(Exception):
    pass

def fail(message):
    raise LabError(message)

def nested(a, b):
    return a == b or b in a.parents

def valid_bundled_runtime():
    """Only the locally compiled app snapshot may run within its own lab.

    This exception never allows an arbitrary nested Git checkout, or install,
    remove, import or remote-login commands issued from an app snapshot.
    """
    paths = [ROOT / "Ribbon AI Lab.app"]
    for name in ("Contents", "Resources", "runtime"):
        paths.append(paths[-1] / name)
    if REPO != paths[-1] or len(sys.argv) < 2 or sys.argv[1] not in ("app-start", "app-stop", "_supervise"):
        return False
    if os.environ.get("AI_LAB_ROOT") != str(ROOT):
        return False
    try:
        if any(p.is_symlink() or not p.is_dir() or p.stat().st_uid != os.getuid() for p in paths):
            return False
        if MARKER.is_symlink() or not MARKER.is_file() or MARKER.stat().st_uid != os.getuid():
            return False
        return json.loads(MARKER.read_text()) == metadata()
    except (OSError, ValueError):
        return False


def safe_root():
    raw = Path(RAW_ROOT).expanduser()
    if not RAW_ROOT or any(ord(ch) < 32 or ord(ch) == 127 for ch in RAW_ROOT):
        fail("Choose a dedicated folder, without control characters.")
    if ".." in raw.parts:
        fail("Use a direct path, without '..' components.")
    if nested(ROOT, Path("/Applications")) or nested(ROOT, Path("/System")) or nested(ROOT, Path("/Library")) or nested(ROOT, USER_HOME / "Library"):
        fail("Choose a data folder outside macOS application and Library directories.")
    if len(raw.parts) >= 2 and raw.parts[1] == "Volumes":
        if len(raw.parts) < 4 or not os.path.ismount(Path("/Volumes") / raw.parts[2]):
            fail("Choose a folder inside a currently mounted external volume, not the volume itself.")
    if not raw.is_absolute():
        fail("AI_LAB_ROOT must be an absolute path.")
    if raw.is_symlink():
        fail("AI_LAB_ROOT cannot be a symlink.")
    if ROOT == Path("/") or ROOT == USER_HOME or ROOT in USER_HOME.parents:
        fail("AI_LAB_ROOT cannot be your home directory or its ancestor.")
    if (nested(ROOT, REPO) or nested(REPO, ROOT)) and not valid_bundled_runtime():
        fail("The installation root and Git checkout must be separate directories.")
    if ROOT.exists() and os.path.ismount(ROOT):
        fail("The installation root cannot be a mounted volume itself; use a new folder inside it.")
    # Prevent critical OS roots and user profile directories from being taken over.
    if ROOT in tuple(Path(p) for p in ("/Applications", "/Library", "/System", "/Users", "/Volumes", "/tmp", "/var", "/private", "/opt", "/usr", "/etc", "/bin", "/sbin")):
        fail("Choose a dedicated subdirectory, not a system directory.")

def saved_location():
    no_symlink(POINTER)
    if not POINTER.exists():
        return None
    if not POINTER.is_file() or POINTER.stat().st_uid != os.getuid() or POINTER.stat().st_size > 8192:
        fail("Invalid checkout-local AI folder pointer: " + str(POINTER))
    data = read_json(POINTER)
    if not isinstance(data, dict) or not isinstance(data.get("root"), str) or not data["root"]:
        fail("Invalid checkout-local AI folder pointer: " + str(POINTER))
    return data["root"]

def choose_root(args=None):
    """Select this process's root; no shell exports or global preferences."""
    global ROOT, MARKER, RAW_ROOT
    flag = getattr(args, "root", None)
    env_root = os.environ.get("AI_LAB_ROOT")
    default = str(USER_HOME / "AI-Lab")
    prior = saved_location() if flag is None and env_root is None else None
    chosen = flag if flag is not None else env_root if env_root is not None else prior or default
    remember = flag is not None or env_root is None
    if args is not None and flag is None and env_root is None and not getattr(args, "noninteractive", False) and sys.stdin.isatty():
        try:
            answer = input(f"AI install folder [{chosen}]: ")
        except EOFError:
            fail("Folder selection cancelled.")
        if answer:
            chosen = answer
    if prior and chosen == prior and not Path(prior).is_dir():
        fail("Saved AI folder is unavailable. Reconnect the disk, or choose a new folder with ./install.sh --root PATH.")
    RAW_ROOT = chosen
    ROOT = Path(chosen).expanduser().resolve()
    MARKER = ROOT / ".ai-lab-owned.json"
    safe_root()
    return remember

def metadata():
    return {"format": "mac-ai-lab-v1", "root": str(ROOT), "owner": os.getuid()}

def no_symlink(p):
    if p.is_symlink():
        fail(f"Refusing symlink in managed root: {p}")

def initialize():
    safe_root()
    if not ROOT.exists():
        ROOT.mkdir(parents=True, mode=0o700)
    no_symlink(ROOT)
    if not ROOT.is_dir() or ROOT.stat().st_uid != os.getuid():
        fail("Root must be a directory owned by the current user.")
    if MARKER.exists() or MARKER.is_symlink():
        verify()
    else:
        if any(ROOT.iterdir()):
            fail(f"Refusing nonempty directory without AI Lab ownership marker: {ROOT}")
        with MARKER.open("x") as f:
            json.dump(metadata(), f)
            f.write("\n")
        MARKER.chmod(0o600)
    ROOT.chmod(0o700)
    for name in DIRECTORIES:
        p = ROOT / name
        no_symlink(p)
        p.mkdir(parents=True, exist_ok=True, mode=0o700)
    verify()

def verify():
    safe_root()
    no_symlink(MARKER)
    if not ROOT.is_dir() or ROOT.stat().st_uid != os.getuid() or not MARKER.is_file():
        fail(f"No owned AI Lab at {ROOT}. Run ./install.sh.")
    try:
        value = json.loads(MARKER.read_text())
    except (OSError, ValueError):
        fail("Invalid AI Lab ownership marker.")
    if value != metadata():
        fail("Ownership marker does not match this exact path and user.")
    for name in DIRECTORIES:
        path = ROOT / name
        no_symlink(path)
        if path.exists() and (not path.is_dir() or path.stat().st_uid != os.getuid() or os.path.ismount(path)):
            fail(f"Managed directory has unexpected ownership, type, or mount: {path}")

def env():
    verify()
    initial = dict(os.environ, AI_LAB_ROOT=str(ROOT), AI_LAB_USER_HOME=str(USER_HOME))
    # User shell is never edited. Bash sources only the checked-in env.sh.
    raw = subprocess.check_output(["/bin/bash", "-c", 'source "$1" && exec "$2" -B -c "import json,os; print(json.dumps(dict(os.environ)))"', "_", str(REPO / "env.sh"), SYS_PYTHON], env=initial)
    return json.loads(raw)

def write_json(path, obj):
    no_symlink(path)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex)
    with temp.open("x") as f:
        json.dump(obj, f)
    os.replace(temp, path)

def read_json(path):
    no_symlink(path)
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    except ValueError as exc:
        fail(f"Invalid state file {path}: {exc}")

def file_lock(name, nonblocking=False, shared=False):
    path = ROOT / "run" / name
    no_symlink(path)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        fcntl.flock(fd, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | (fcntl.LOCK_NB if nonblocking else 0))
    except BlockingIOError:
        os.close(fd)
        return None
    return fd

def is_running():
    fd = file_lock("studio.lock", nonblocking=True)
    if fd is None:
        return True
    os.close(fd)
    return False

def check_platform():
    if os.getuid() == 0:
        fail("Run this installer as your normal non-root macOS user, not sudo.")
    if sys.platform != "darwin" or platform.machine() != "arm64":
        fail("Native engines require Apple Silicon macOS. For UI-only test use --studio-only.")
    major = int(platform.mac_ver()[0].split(".")[0])
    if major < 15:
        fail("macOS 15 or newer is required for the full stack (particularly vLLM-Metal).")
    if subprocess.run(["/usr/bin/xcode-select", "-p"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode:
        fail("Install Apple's Command Line Tools with xcode-select --install, complete the prompts, then rerun.")

def confirm_remote_login():
    try:
        return input("Enable macOS Remote Login (SSH, system-level setting) for your local Mac account? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False

def configure_remote_login(noninteractive=False):
    try:
        import ssh_setup
        return ssh_setup.configure_remote_login(noninteractive=noninteractive)
    except RuntimeError as exc:
        fail(str(exc))

def remote_login(action, yes=False):
    if action == "status":
        if yes:
            fail("--yes is only for remote-login enable")
        import ssh_setup
        try:
            return ssh_setup.remote_login_status()
        except RuntimeError as exc:
            fail(str(exc))
    if yes:
        return configure_remote_login(noninteractive=not sys.stdin.isatty())
    if not sys.stdin.isatty():
        fail("Explicit noninteractive consent required: ./lab remote-login enable --yes")
    if confirm_remote_login():
        return configure_remote_login(noninteractive=False)
    print("Remote Login unchanged.")

def maybe_install_remote_login(args, full):
    if args.enable_remote_login:
        return configure_remote_login(noninteractive=args.noninteractive or not sys.stdin.isatty())
    if args.no_remote_login or not full or args.noninteractive or not sys.stdin.isatty():
        return
    if confirm_remote_login():
        return configure_remote_login(noninteractive=False)
    print("Remote Login unchanged.")

def build_native_app():
    verify()
    lock = file_lock("operation.lock", nonblocking=True)
    if lock is None:
        fail("Stop Studio and other lab operations before building or refreshing the native app (./lab stop).")
    try:
        from mac_app import install as install_app
        install_app(ROOT, REPO, studio_running=is_running())
    finally:
        os.close(lock)


def install(args):
    names = list(args.engines)
    if args.mac_app_only and (args.lazyvim_only or args.all or names or args.studio_only or args.no_mac_app or args.enable_remote_login):
        fail("--mac-app-only builds only the native app; do not combine it with engine or remote-login installation choices.")
    if args.enable_remote_login and (args.lazyvim_only or args.studio_only):
        fail("--enable-remote-login is only available with native AI installation.")
    full = args.all or not names
    invalid = [name for name in names if name not in ENGINES]
    if invalid:
        fail("Unknown engine(s): " + ", ".join(invalid) + ". Choose from " + ", ".join(ENGINES))
    if args.lazyvim_only:
        if args.all or names or args.studio_only or args.no_lazyvim or args.root:
            fail("--lazyvim-only cannot be combined with AI installation choices.")
        import nvim_setup
        nvim_setup.install()
        return
    if args.studio_only and (args.all or names):
        fail("--studio-only cannot be combined with engine names or --all.")
    if args.all and names:
        fail("--all cannot be combined with explicit names.")
    if not args.studio_only:
        check_platform()
        names = [] if args.mac_app_only else list(ENGINES) if args.all or not names else names
    remember = choose_root(args)
    initialize()
    if remember:
        write_json(POINTER, {"root": str(ROOT)})
    print("Owned installation root:", ROOT, flush=True)
    print("No global shell changes. No model downloads are performed by the native engine installation.", flush=True)
    if args.mac_app_only or (not args.studio_only and full and not args.no_mac_app):
        build_native_app()
        if args.mac_app_only:
            print("Open Ribbon AI Lab.app in your selected folder, or run ./lab open-app.", flush=True)
            return
    if not args.studio_only and not args.no_vscode and (args.all or not args.engines):
        import vscode_install
        vscode_install.install()
    if not args.studio_only and not args.no_lazyvim and (args.all or not args.engines):
        import nvim_setup
        nvim_setup.install(ROOT)
    if names:
        do_engines(names)
    else:
        print("Studio-only setup; no model engines installed.", flush=True)
    if not args.studio_only:
        if maybe_install_remote_login(args, full) is False:
            print("AI Lab installed; optional Remote Login needs manual review in Sharing, see docs/remote-access.md.")
    if not args.studio_only and not args.no_import and not args.noninteractive and sys.stdin.isatty():
        try:
            answer = input("Copy all discovered source-server models into AI Lab now? [y/N] ").strip().lower()
        except EOFError:
            answer = ""
        if answer in ("y", "yes"):
            run_tool(["/bin/bash", str(REPO / "import-models.sh")])
    if not args.studio_only and full and not args.no_mac_app:
        print(f"Native app: {ROOT / 'Ribbon AI Lab.app'}   (or ./lab open-app)", flush=True)
    print(f"Ready to open Studio in a browser: ./lab start     {STUDIO_URL}", flush=True)

def ensure_hermes_stopped():
    # Official Hermes writes gateway.pid in HERMES_HOME or a profile directory.
    # PID probing here only detects whether a process might be alive. We never
    # send that PID a terminating signal, as a PID could have been recycled.
    hermes_home = ROOT / "data" / "hermes"
    profiles = hermes_home / "profiles"
    no_symlink(profiles)
    candidates = [hermes_home / "gateway.pid"]
    if profiles.is_dir():
        for profile in profiles.iterdir():
            no_symlink(profile)
            if profile.is_dir():
                candidates.append(profile / "gateway.pid")
    for path in candidates:
        no_symlink(path)
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text())
            pid = data["pid"] if isinstance(data, dict) else data
            if type(pid) is not int or not (0 < pid <= 2**31 - 1):
                raise ValueError("invalid PID")
        except (OSError, ValueError, KeyError, TypeError):
            fail(f"Unknown Hermes gateway state at {path}; use its official scoped stop command before proceeding.")
        try:
            os.kill(pid, 0)  # liveness only, no signal
        except ProcessLookupError:
            continue
        except PermissionError:
            pass  # uncertain ownership: fail closed
        fail(f"Hermes gateway might still be active ({path}); use ./lab hermes-ui stop first.")

def do_engines(names, mode=None):
    verify()
    lock = file_lock("operation.lock", nonblocking=True)
    if lock is None:
        fail("Stop active supervised sessions and other lab operations first.")
    try:
        if is_running():
            fail("Stop Studio before installing or updating engines.")
        ensure_hermes_stopped()
        for name in names:
            cmd = ["/bin/bash", str(REPO / "engines.sh")] + (["--" + mode] if mode else []) + [name]
            subprocess.run(cmd, env=env(), check=True)
    finally:
        os.close(lock)

def run_tool(cmd):
    verify()
    lock = file_lock("operation.lock", nonblocking=True, shared=True)
    if lock is None:
        fail("An exclusive AI Lab operation is running.")
    try:
        subprocess.run(cmd, env=env(), check=True)
    finally:
        os.close(lock)

def port_free(port):
    with socket.socket() as s:
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False

def dashboard_state():
    """Only query the local managed dashboard. Never use shell proxy settings."""
    conn = http.client.HTTPConnection("127.0.0.1", STUDIO_PORT, timeout=1)
    try:
        conn.request("GET", "/api/state")
        response = conn.getresponse()
        if response.status != 200:
            return None
        raw = response.read(2 * 1024 * 1024 + 1)
        if len(raw) > 2 * 1024 * 1024:
            return None
        state = json.loads(raw)
        engines = state.get("engines")
        if state.get("root") != str(ROOT) or not isinstance(engines, dict):
            return None
        if not all(isinstance(engines.get(name), dict) for name in ("llama", "vllm", "mlx")):
            return None
        # Readiness checks and CLI output deliberately omit the dashboard's
        # CSRF token and any unrelated state.
        return {name: engines[name] for name in ("llama", "vllm", "mlx")}
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return None
    finally:
        conn.close()

def supervise(nonce, fd):
    verify()
    operation = file_lock("operation.lock", nonblocking=True, shared=True)
    if operation is None:
        fail("Another AI Lab operation is running.")
    status_path = ROOT / "run" / "studio.json"
    stop_path = ROOT / "run" / "studio-stop.json"
    stopping = False
    child = None
    stopped = False
    def ask_stop(_signal, _frame):
        nonlocal stopping
        stopping = True
    signal.signal(signal.SIGTERM, ask_stop)
    signal.signal(signal.SIGINT, ask_stop)
    result = {"nonce": nonce, "status": "starting", "pid": os.getpid(), "url": STUDIO_URL}
    write_json(status_path, result)
    try:
        if not port_free(8787):
            fail("127.0.0.1 port 8787 already in use; Studio will not replace another server.")
        logpath = ROOT / "logs" / "studio.log"
        no_symlink(logpath)
        with logpath.open("ab") as log:
            log.write(("\n--- Studio start " + time.strftime("%Y-%m-%d %H:%M:%S") + " ---\n").encode())
            child = subprocess.Popen([SYS_PYTHON, "-B", str(REPO / "studio.py")],
                                     env=env(), stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
            while child.poll() is None:
                if stopping or read_json(stop_path).get("nonce") == nonce:
                    stopped = True
                    break
                if result["status"] == "starting" and dashboard_state() is not None and child.poll() is None:
                    result["status"] = "running"
                    write_json(status_path, result)
                time.sleep(.2)
            if not stopped and child.poll() is not None:
                result.update(status="failed", detail=f"Studio exited ({child.returncode}); see {logpath}")
    except Exception as exc:
        result.update(status="failed", detail=str(exc))
        print(str(exc), file=sys.stderr)
    finally:
        if child is not None and child.poll() is None:
            child.terminate()  # This is our own unreaped child, not a saved arbitrary PID.
            try:
                child.wait(timeout=SHUTDOWN_SECONDS)
            except subprocess.TimeoutExpired:
                # Don't blindly kill the process: snapshot cleanup / owned model happens in Studio.
                child.wait()
        if stopped:
            if child is not None and child.returncode == 0:
                result["status"] = "stopped"
            else:
                result.update(status="failed", detail="Dashboard shutdown did not report success. See studio.log; no unrelated processes were touched.")
        write_json(status_path, result)
        os.close(operation)
        os.close(fd)

def start(foreground=False):
    verify()
    if not (REPO / "studio.py").exists():
        fail("Studio code is missing from this checkout.")
    fd = file_lock("studio.lock", nonblocking=True)
    if fd is None:
        print("Studio is already managed:", STUDIO_URL)
        return
    if not port_free(8787):
        os.close(fd)
        fail("Port 8787 is already occupied; no unrelated processes were changed.")
    nonce = uuid.uuid4().hex
    write_json(ROOT / "run" / "studio.json", {"status": "starting", "nonce": nonce, "url": STUDIO_URL})
    if foreground:
        print("Studio:", STUDIO_URL, "(Ctrl+C stops)", flush=True)
        supervise(nonce, fd)
        return
    log_path = ROOT / "logs" / "supervisor.log"
    no_symlink(log_path)
    with log_path.open("ab") as log:
        subprocess.Popen([SYS_PYTHON, "-B", str(__file__), "_supervise", nonce, str(fd)],
                         env=dict(os.environ, AI_LAB_ROOT=str(ROOT), AI_LAB_USER_HOME=str(USER_HOME)),
                         pass_fds=(fd,), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                         start_new_session=True)
    os.close(fd)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        state = read_json(ROOT / "run" / "studio.json")
        if state.get("nonce") == nonce and state.get("status") == "running":
            print("Studio:", STUDIO_URL)
            return
        if state.get("nonce") == nonce and state.get("status") == "failed":
            fail(state.get("detail", "Studio startup failed."))
        if not is_running():
            fail("Studio supervisor exited; see logs/supervisor.log.")
        time.sleep(.2)
    print("Studio startup pending; use ./lab status to check.", STUDIO_URL)

def start_for_app():
    """Do not open another local service simply because it occupies port 8787."""
    verify()
    start()
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if not is_running():
            fail("The managed Studio supervisor is not running. See logs/supervisor.log.")
        state = read_json(ROOT / "run" / "studio.json")
        if state.get("status") == "running" and state.get("nonce") and dashboard_state() is not None:
            print("Verified managed Studio:", STUDIO_URL, flush=True)
            return
        if state.get("status") == "failed":
            fail(state.get("detail", "Studio could not start."))
        time.sleep(.2)
    fail("Studio did not provide a verified ready response for this AI folder. Review logs before retrying.")


def stop():
    verify()
    if not is_running():
        old = read_json(ROOT / "run" / "studio.json")
        if old and old.get("status") != "stopped":
            print("No active dashboard supervisor. Last shutdown unconfirmed; check ./lab doctor and logs. No arbitrary PIDs were signaled.")
        else:
            print("Dashboard is already stopped.")
        return
    state = read_json(ROOT / "run" / "studio.json")
    nonce = state.get("nonce")
    if not isinstance(nonce, str) or not nonce:
        fail("Studio control state is missing; refusing to signal any process by PID.")
    write_json(ROOT / "run" / "studio-stop.json", {"nonce": nonce})
    deadline = time.monotonic() + SHUTDOWN_SECONDS + 5
    while time.monotonic() < deadline and is_running():
        time.sleep(.2)
    if is_running():
        fail("Studio is still shutting down. No forced process termination was attempted.")
    final = read_json(ROOT / "run" / "studio.json")
    if final.get("nonce") != nonce or final.get("status") != "stopped":
        fail(final.get("detail", "Dashboard shutdown could not be confirmed; review the logs."))
    print("Dashboard and its managed llama.cpp / vLLM / MLX-LM servers stopped.")

def status():
    verify()
    print("Root:", ROOT)
    active = is_running()
    state = read_json(ROOT / "run" / "studio.json")
    print("Studio:", state.get("status", "starting") if active else "not running")
    if state.get("detail"):
        print("Last dashboard detail:", state["detail"])
    engine_states = dashboard_state() if active else None
    for name, port in (("llama", LLAMA_PORT), ("vllm", VLLM_PORT), ("mlx", MLX_PORT)):
        info = engine_states.get(name, {}) if engine_states else {}
        endpoint = info.get("endpoint") or f"http://127.0.0.1:{port}/v1"
        label = info.get("status", "not reporting" if active else "not managed by dashboard")
        print(f"{name} server: {label}  {endpoint}")
        if info.get("model"):
            print("  model:", info["model"])
        if info.get("detail"):
            print("  detail:", info["detail"])
    print("Hermes default provider: http://127.0.0.1:8080/v1 (configured separately; not changed by dashboard)")
    for name, executable in (("llama", "llama-server"), ("mlx", "mlx_lm.server"), ("vllm", "vllm"), ("hermes", "hermes"), ("hermes-desktop", "hermes-desktop")):
        path = ROOT / "bin" / executable
        print(f"{name:8} {'installed' if path.is_file() and os.access(path, os.X_OK) else 'not installed'}")

def doctor():
    verify()
    status()
    print("Platform:", platform.platform(), platform.machine(), "Python", platform.python_version())
    print("Home isolation:", env()["HOME"])
    print("Storage free (GiB):", round(shutil.disk_usage(ROOT).free / 2**30, 1))
    print("GGUF model directory:", ROOT / "models" / "gguf")
    print("Logs:", ROOT / "logs")
    print("Port 8787:", "available" if port_free(8787) else "occupied")
    print("Port 8080 (default llama.cpp):", "available" if port_free(LLAMA_PORT) else "occupied")
    print("Port 8081 (default MLX-LM):", "available" if port_free(MLX_PORT) else "occupied")
    print("Port 8082 (default vLLM):", "available" if port_free(VLLM_PORT) else "occupied")
    print("Port 9120 (Hermes browser):", "available" if port_free(9120) else "occupied")
    print("Native engine support:", sys.platform == "darwin" and platform.machine() == "arm64")

def hermes_ui(action, no_open=False):
    verify()
    executable = ROOT / "bin" / "hermes"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail("Hermes is not installed; run ./install.sh hermes first.")
    cmd = [str(executable)]
    if action == "start":
        cmd += ["webapp", "--host", "127.0.0.1", "--port", "9120"]
        if no_open:
            cmd += ["--no-open"]
    elif action == "status":
        cmd += ["webapp", "--status"]
    else:
        cmd += ["gateway", "stop"]
    lock = file_lock("hermes-ui.lock", nonblocking=True)
    if lock is None:
        fail("Another Hermes UI is still active. Close it with Cmd+Q before switching interfaces.")
    try:
        run_tool(cmd)
    finally:
        os.close(lock)

def hermes_desktop():
    verify()
    executable = ROOT / "bin" / "hermes-desktop"
    if not executable.is_file() or not os.access(executable, os.X_OK):
        fail("Native Hermes Desktop is not installed; run ./install.sh hermes first.")
    if sys.platform != "darwin" or platform.machine() != "arm64":
        fail("Native Hermes Desktop requires an Apple Silicon Mac.")
    profile = ROOT / "data" / "hermes-desktop"
    no_symlink(profile)
    profile.mkdir(mode=0o700, exist_ok=True)
    lock = file_lock("hermes-ui.lock", nonblocking=True)
    if lock is None:
        fail("Another Hermes UI is currently active.")
    try:
        ensure_hermes_stopped()
        print("Launching native Hermes Desktop; Cmd+Q quits. Profile:", profile, flush=True)
        run_tool([str(executable)])  # installer wrapper sets the supported user-data-dir itself
    finally:
        os.close(lock)

def uninstall(exact):
    verify()
    if exact != str(ROOT):
        fail(f"Explicit path must exactly match the canonical installation root: {ROOT}")
    if not sys.stdin.isatty():
        fail("Uninstall requires interactive confirmation.")
    if is_running():
        fail("Run ./lab stop first.")
    ensure_hermes_stopped()
    # Fail closed while known runtime endpoints are in use; they may belong to
    # an untracked lab service or an unrelated service. Never kill them.
    occupied = [port for port in (8000, 8080, 8081, 8082, 8787, 9120) if not port_free(port)]
    if occupied:
        fail("Known runtime ports in use (" + ", ".join(map(str, occupied)) + "); stop your lab services first (including ./lab hermes-ui stop). Nothing was changed.")
    lock = file_lock("operation.lock", nonblocking=True)
    if lock is None:
        fail("Another managed operation is active; stop it before uninstalling.")
    try:
        # Keep all contents together, including models and sessions. Renaming is reversible.
        target = ROOT.with_name(ROOT.name + ".retired-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
        print("This moves the ENTIRE AI Lab directory (models, configs, chats, logs and binaries) from")
        print(ROOT)
        print("to", target)
        if input("Type the exact source path to confirm: ") != str(ROOT):
            fail("Uninstall cancelled: confirmation did not match.")
        verify()
        ROOT.rename(target)
        print("Retired root:", target)
        print("No files were deleted. To reclaim space, review and delete that retired folder yourself.")
    finally:
        os.close(lock)

def parser():
    p = argparse.ArgumentParser(description="Mac AI Lab: disposable local inference stack")
    actions = p.add_subparsers(dest="command")
    i = actions.add_parser("install", help="Initialize or install engines without overwriting user folders")
    i.add_argument("--lazyvim-only", action="store_true", help="Install only Juri's ordinary macOS Neovim setup (no AI lab)")
    i.add_argument("--no-lazyvim", action="store_true", help="Skip Juri's personal Neovim during full setup")
    i.add_argument("--mac-app-only", action="store_true", help="Build or refresh only the native macOS app inside the chosen AI folder")
    i.add_argument("--no-mac-app", action="store_true", help="Skip native macOS app build; browser Studio still works")
    i.add_argument("--root", metavar="PATH", help="Use and remember a dedicated absolute AI folder in this checkout")
    i.add_argument("--noninteractive", action="store_true", help="Skip folder and model-copy prompts; use saved folder or ~/AI-Lab")
    i.add_argument("--no-vscode", action="store_true", help="Skip the ordinary /Applications VS Code install during full setup")
    i.add_argument("--all", action="store_true")
    i.add_argument("--studio-only", action="store_true")
    i.add_argument("--no-import", action="store_true")
    ssh = i.add_mutually_exclusive_group()
    ssh.add_argument("--enable-remote-login", action="store_true", help="Explicitly opt into system-level macOS Remote Login after native installation")
    ssh.add_argument("--no-remote-login", action="store_true", help="Do not offer or enable macOS Remote Login (SSH)")
    i.add_argument("engines", nargs="*", metavar="ENGINE", help="One or more of: " + ", ".join(ENGINES))
    s = actions.add_parser("start"); s.add_argument("--foreground", action="store_true")
    actions.add_parser("open-app", help="Open the installed Ribbon AI Lab macOS app")
    actions.add_parser("app-start", help="Start and verify owned Studio (native app)")
    actions.add_parser("app-stop", help="Stop owned Studio (native app)")
    actions.add_parser("stop")
    actions.add_parser("status")
    actions.add_parser("doctor")
    remote = actions.add_parser("remote-login", help="Optional system-level macOS Remote Login (SSH)")
    remote.add_argument("action", choices=("status", "enable"))
    remote.add_argument("--yes", action="store_true", help="Explicitly consent to enabling Remote Login")
    h = actions.add_parser("hermes-ui", help="Official scoped Hermes browser UI on localhost:9120")
    h.add_argument("action", nargs="?", choices=("start", "status", "stop"), default="start")
    h.add_argument("--no-open", action="store_true")
    actions.add_parser("hermes-desktop", help="Launch the installed native Hermes desktop app with an isolated profile")
    u = actions.add_parser("update"); u.add_argument("engines", nargs="+", choices=ENGINES)
    b = actions.add_parser("rollback"); b.add_argument("engines", nargs="+", choices=ENGINES)
    r = actions.add_parser("run"); r.add_argument("args", nargs=argparse.REMAINDER)
    m = actions.add_parser("import-models"); m.add_argument("args", nargs=argparse.REMAINDER)
    a = actions.add_parser("uninstall"); a.add_argument("exact_path")
    return p

def main():
    os.umask(0o077)
    # Pass-through preserves options before the first positional argument.
    if len(sys.argv) > 1 and sys.argv[1] not in ("install", "remote-login", "-h", "--help"):
        choose_root()
    if len(sys.argv) > 1 and sys.argv[1] in ("run", "import-models"):
        cmd, args = sys.argv[1], sys.argv[2:]
        if args and args[0] == "--":
            args = args[1:]
        if cmd == "run" and not args:
            fail("Usage: ./lab run COMMAND [ARGUMENTS...]")
        return run_tool(args if cmd == "run" else ["/bin/bash", str(REPO / "import-models.sh"), *args])
    if len(sys.argv) == 4 and sys.argv[1] == "_supervise":
        return supervise(sys.argv[2], int(sys.argv[3]))
    p = parser()
    a = p.parse_args()
    if not a.command:
        p.print_help()
    elif a.command == "install":
        install(a)
    elif a.command == "start":
        start(a.foreground)
    elif a.command == "open-app":
        verify()
        from mac_app import open_app
        open_app(ROOT)
    elif a.command == "app-start":
        start_for_app()
    elif a.command in ("stop", "app-stop"):
        stop()
    elif a.command == "status":
        status()
    elif a.command == "doctor":
        doctor()
    elif a.command == "remote-login":
        if remote_login(a.action, a.yes) is False:
            sys.exit(1)
    elif a.command == "hermes-ui":
        hermes_ui(a.action, a.no_open)
    elif a.command == "hermes-desktop":
        hermes_desktop()
    elif a.command in ("update", "rollback"):
        check_platform(); do_engines(a.engines, mode=a.command)
    elif a.command == "uninstall":
        uninstall(a.exact_path)

if __name__ == "__main__":
    try:
        main()
    except (LabError, OSError, subprocess.CalledProcessError) as exc:
        print(f"AI Lab: {exc}", file=sys.stderr)
        sys.exit(1)

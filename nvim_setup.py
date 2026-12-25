"""Bootstrap Juri's existing Neovim profile outside the disposable AI install (macOS arm64)."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from vscode_install import place_exclusive

REPO_NAME = "0x440-1me/juri-nvim-setup"
REV = "c8e023f2dcbe340796c4aa181cfe9a1504b7c761"
THEME_LINK = "../../../../.local/state/omarchy/current/theme/neovim.lua"
TOKEN = "juri-editor-macos-arm64-v1"
# SHA-256 from the official releases. Nothing below runs before the hash matches.
ARTIFACTS = (
    ("nvim", "https://github.com/neovim/neovim/releases/download/v0.13.0/nvim-macos-arm64.tar.gz", "e7370c530d093f0e3091fb49a0251f541bfa2dcadc09f39acc78521e0f011c47", "nvim-macos-arm64/bin/nvim"),
    ("tree-sitter", "https://github.com/tree-sitter/tree-sitter/releases/download/v0.27.3/tree-sitter-macos-arm64.gz", "81bf1414c73c7256cf30bf4c82a9f962b1aee49fa610ff540c5459d02fffba28", ""),
    ("rg", "https://github.com/BurntSushi/ripgrep/releases/download/16.0.0/ripgrep-16.0.0-aarch64-apple-darwin.tar.gz", "5a145656d5067144001bfce6648767fd3254599aa736f1ffdb7fb907760b8ca1", "ripgrep-16.0.0-aarch64-apple-darwin/rg"),
    ("fd", "https://github.com/sharkdp/fd/releases/download/v10.5.2/fd-v10.5.2-aarch64-apple-darwin.tar.gz", "81bf98a16d3d7230e4a9123fcede243d71ea31a577113476ed43f1cdf4773162", "fd-v10.5.2-aarch64-apple-darwin/fd"),
    ("go", "https://go.dev/dl/go1.27.5.darwin-arm64.tar.gz", "fc3e42ad253316ca380b8c79650e5949a2070035240bcba14020400eef19d2b0", "go/bin/go"),
    ("node", "https://nodejs.org/dist/v24.24.0/node-v24.24.0-darwin-arm64.tar.gz", "a729e07b7a04780eaf657544ab0a6d6c25a64a06f835cbc4caf50d9fe4126e14", "node-v24.24.0-darwin-arm64/bin/node"),
)
def run(cmd, **kwargs):
    subprocess.run([str(s) for s in cmd], check=True, **kwargs)

def digest(file):
    out = hashlib.sha256()
    with file.open("rb") as r:
        for chunk in iter(lambda: r.read(1 << 20), b""):
            out.update(chunk)
    return out.hexdigest()

def exists(p):
    return os.path.lexists(p)

def install_tools(tool):
    if exists(tool):
        tag = tool / ".juri-editor"
        if tool.is_symlink() or not tag.is_file() or tag.is_symlink() or tag.read_text().strip() != TOKEN:
            raise OSError(f"Unmanaged tool directory left unchanged: {tool}")
        if not all((tool / "bin" / name).is_file() for name, *_ in ARTIFACTS):
            raise OSError(f"Incomplete tool directory, not replacing it: {tool}")
        return
    tool.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=tool.parent, prefix=".juri-editor-") as work:
        base = Path(work); payload = base / "payload"; payload.mkdir()
        binaries = payload / "bin"; binaries.mkdir()
        for name, url, sha, executable in ARTIFACTS:
            archive = base / name
            print("Downloading and verifying:", name, flush=True)
            run(["/usr/bin/curl","-q","--fail","--location","--proto","=https","--proto-redir","=https",
                 "--retry","2","--connect-timeout","20","--output",archive,url])
            if digest(archive) != sha:
                raise OSError(f"Publisher SHA-256 mismatch for {name}; not extracted.")
            if executable:
                run(["/usr/bin/tar","-xzf",archive,"-C",payload])
                target = payload / executable
                if not target.is_file(): raise OSError(f"Missing {name} in upstream archive.")
                (binaries/name).symlink_to(os.path.relpath(target, binaries))
                if name == "node":
                    for extra in ("npm", "npx"):
                        (binaries/extra).symlink_to(os.path.relpath(target.with_name(extra), binaries))
            else:
                target = binaries/name
                with gzip.open(archive,"rb") as inp, target.open("xb") as out:
                    shutil.copyfileobj(inp, out)
                target.chmod(0o755)
            run(["/usr/bin/lipo",target,"-verify_arch","arm64"])
            archive.unlink()  # Our own temporary download only.
        (payload/".juri-editor").write_text(TOKEN+"\n")
        place_exclusive(payload, tool)

def adapt(config):
    """Change only the freshly cloned pinned configuration, never the remote repository."""
    theme = config / "lua/plugins/theme.lua"
    if not theme.is_symlink() or os.readlink(theme) != THEME_LINK:
        raise OSError("Expected Omarchy-only theme link changed; nothing installed.")
    theme.unlink()  # This symlink is in our own staging clone; never follow it.
    theme.write_text('return { { "LazyVim/LazyVim", opts = { colorscheme = "tokyonight" } } }\n')
    palette = config / "lua/config/juri_palette.lua"
    old = '  for _, line in ipairs(vim.fn.readfile(file)) do'
    body = palette.read_text()
    if body.count(old) != 1: raise OSError("Unexpected palette format; not applying an unreviewed patch.")
    palette.write_text(body.replace(old,'  if vim.fn.filereadable(file) ~= 1 then return colors end\n'+old))

def clone_profile(staged):
    # The editor source is public. Do not inherit the private AI Lab checkout's
    # transport, URL rewrites, credential helpers, injected Git config or tokens.
    # Limit this clean environment to the three staging-repo commands.
    env = {key: value for key, value in os.environ.items()
           if not key.startswith("GIT_") and key not in ("GH_TOKEN", "GITHUB_TOKEN", "SSH_ASKPASS")}
    env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
               GIT_TERMINAL_PROMPT="0", GIT_ASKPASS="/usr/bin/false")
    url = "https://github.com/"+REPO_NAME+".git"
    git = ["/usr/bin/git", "-c", "credential.helper="]
    try:
        run(git+["clone","--no-recurse-submodules","--no-checkout","--single-branch","--branch","main",url,staged],
            env=env, cwd=staged.parent)
    except subprocess.CalledProcessError as exc:
        raise OSError("Anonymous HTTPS download of Juri's public Neovim config failed; check network access to github.com and retry.") from exc
    run(git+["-C",staged,"merge-base","--is-ancestor",REV,"origin/main"], env=env)
    run(git+["-C",staged,"checkout","-B","main",REV], env=env)
    for f in ("init.lua","lazy-lock.json","lua/config/lazy.lua","lua/juri/init.lua"):
        if not (staged/f).is_file() or (staged/f).is_symlink(): raise OSError("Incomplete pinned editor config: "+f)
    adapt(staged)
    (staged/".git/juri-lab-profile").write_text(REV+"\n")

def local_launch(binpath, tool):
    import shlex
    # No shell profiles changed; calling this wrapper also exposes its private tools to plugins.
    return ('#!/bin/sh\nexport PATH='+shlex.quote(str(tool/"bin"))+':"$PATH"\nexec '+
            shlex.quote(str(tool/"bin/nvim"))+' "$@"\n')

def profile_state(config):
    if not exists(config): return "new"
    marker = config/".git/juri-lab-profile"
    if config.is_symlink() or not marker.is_file() or marker.is_symlink() or marker.read_text().strip()!=REV:
        raise OSError(f"Existing Neovim config left untouched: {config}. Back it up yourself or keep it; no automatic merge or reset.")
    return "managed"

def install(ai_root=None):
    if platform.system()!="Darwin" or platform.machine()!="arm64" or os.getuid()==0:
        raise OSError("Use a native Apple-silicon macOS Terminal as your normal user.")
    home=Path.home()
    if os.environ.get("NVIM_APPNAME","nvim")!="nvim":
        raise OSError("Unset NVIM_APPNAME to install the default personal Neovim profile.")
    config=Path(os.environ.get("XDG_CONFIG_HOME") or home/".config")/"nvim"
    tool=home/".local/opt/juri-lazyvim"
    launcher=home/".local/bin/nvim"
    statepaths=[Path(os.environ.get(k) or home/p)/"nvim" for k,p in
                (("XDG_DATA_HOME",".local/share"),("XDG_STATE_HOME",".local/state"),("XDG_CACHE_HOME",".cache"))]
    for path in [config,tool,launcher]+statepaths:
        if not path.is_absolute(): raise OSError("Use absolute XDG paths.")
        if ai_root and (path.resolve()==ai_root or ai_root in path.resolve().parents or path.resolve() in ai_root.parents):
            raise OSError(f"AI Lab and the personal editor must be separate: {path}")
    state=profile_state(config)
    wrapper=local_launch(launcher,tool)
    if exists(launcher) and (launcher.is_symlink() or not launcher.is_file() or launcher.read_text(errors="replace")!=wrapper):
        raise OSError(f"Existing launcher left untouched: {launcher}; back it up yourself before proceeding.")
    if state=="new":
        for path in statepaths:
            if exists(path) and (path.is_symlink() or not path.is_dir() or any(path.iterdir())):
                raise OSError(f"Existing Neovim data left untouched: {path}. Review/back up that profile first.")
    run(["/usr/bin/xcode-select","-p"],stdout=subprocess.DEVNULL)
    config.parent.mkdir(parents=True, exist_ok=True)
    if state=="new":
        with tempfile.TemporaryDirectory(dir=config.parent,prefix=".juri-nvim-") as work:
            staged=Path(work)/"nvim"; clone_profile(staged)
            install_tools(tool)
            place_exclusive(staged, config)
    else:
        install_tools(tool)
    launcher.parent.mkdir(parents=True,exist_ok=True)
    if not exists(launcher):
        with launcher.open("x") as handle: handle.write(wrapper)
        launcher.chmod(0o755)
    complete=config/".git/juri-lab-ready"
    if not complete.is_file():
        # Restore (not update) this profile's committed plugin versions. Do not open a user project.
        check = ('lua if vim.fn.exists(":Lazy") ~= 2 or not pcall(require,"lazyvim.config") '
                 'or not pcall(require,"juri") then vim.cmd("cquit 1") end; '
                 'for _,p in pairs(require("lazy.core.config").plugins) do '
                 'if not p.virtual and not vim.uv.fs_stat(p.dir) then vim.cmd("cquit 2") end end')
        run([launcher,"--headless","+Lazy! restore","+qa"],cwd=home,timeout=1800)
        run([launcher,"--headless","+"+check,"+qa"],cwd=home,timeout=180)
        complete.write_text(REV+"\n")
    print(f"Juri’s personal LazyVim: {launcher}\nConfig: {config}\nUse :Juri in a normal editor session.",flush=True)

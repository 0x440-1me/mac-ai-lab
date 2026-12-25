#!/bin/bash
# Native, per-generation Apple Silicon engine installer. Run via lab, or source env.sh first.
set -euo pipefail
umask 077
REPO="$(cd -P -- "$(dirname -- "$0")" && pwd)"
fail() { printf 'engine install: %s\n' "$*" >&2; exit 1; }
log() { printf '%s\n' "$*" >&2; }
# This pure resolver is independently testable on Linux; no network or filesystem writes.
resolve_asset() {
  /usr/bin/env python3 - "$1" "$2" <<'PY'
import json, re, sys
from urllib.parse import urlparse
kind, meta_file = sys.argv[1:]
with open(meta_file, encoding="utf-8") as f:
    doc = json.load(f)
tag = doc.get("tag_name", "")
if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+-]{0,95}", tag):
    raise SystemExit("Missing or invalid release tag")
if doc.get("draft") or (doc.get("prerelease") and not (kind=="llama" and re.fullmatch(r"b[0-9]+",tag))):
    raise SystemExit("Refusing draft/prerelease")
if kind == "tag":
    print(tag)
    raise SystemExit(0)
if kind == "hermes-desktop":
    # Hermes publishes its signed native packages via the official Nous
    # release CDN, linked from the corresponding stable GitHub release notes.
    version=tag[1:] if tag.startswith("v") else tag
    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",version):
        raise SystemExit("Invalid stable Hermes version")
    links=set(re.findall(r"https://hermes-assets\.nousresearch\.com/releases/tag/[A-Za-z0-9._-]+/HermesBundled-"+re.escape(version)+r"-mac-arm64\.dmg",doc.get("body") or ""))
    if len(links)!=1:
        raise SystemExit("No unique signed Hermes Desktop asset linked in stable release notes")
    url=links.pop()
    name=url.rsplit("/",1)[1]
    print(tag);print(name);print(url);print("unpublished")
    raise SystemExit(0)
def rank(n):
    n = n.lower()
    if kind == "llama":
        if re.fullmatch(r"llama[-_.].*?(?:macos|darwin)[-_.](?:arm64|aarch64)\.(?:tar\.gz|tgz|zip)", n):
            return 100 if n.endswith((".tgz",".tar.gz")) else 90
    elif kind == "llama-pointer":
        return 100 if n == "nightly-tag.txt" else 0
    elif kind == "uv":
        return 100 if n == "uv-aarch64-apple-darwin.tar.gz" else 0
    elif kind == "vllm-metal":
        return 100 if re.fullmatch(r"vllm_metal-[^/]+-cp312-cp312-macosx_[^/]+_arm64\.whl", n) else 0
    elif kind == "vllm-core":
        return 100 if re.fullmatch(r"vllm-[^/]+\+cpu-cp38-abi3-macosx_[^/]+_arm64\.whl", n) else 0
    return 0
assets = []
for a in doc.get("assets", []):
    n, u = a.get("name",""),a.get("browser_download_url","")
    score=rank(n)
    if not score:
        continue
    if not re.fullmatch(r"[A-Za-z0-9._+-]+", n):
        continue
    p=urlparse(u)
    if p.scheme!="https" or p.netloc!="github.com" or "/releases/download/" not in p.path:
        continue
    digest=a.get("digest") or ""
    if digest and not re.fullmatch(r"sha256:[0-9a-fA-F]{64}", digest):
        raise SystemExit("Unknown release asset digest")
    assets.append((score,n,u,digest))
assets.sort(reverse=True)
if not assets or (len(assets)>1 and assets[0][0]==assets[1][0]):
    raise SystemExit("No unique compatible Apple Silicon release asset: " + kind)
_, n, u, d = assets[0]
print(tag);print(n);print(u);print(d or "unpublished")
PY
}
find_binary() {
  # With our private umask, a downloaded executable may be mode 0700.
  # find -perm -111 incorrectly requires all three execute bits and
  # -type f misses in-tree executable symlinks. Resolve securely instead.
  /usr/bin/env python3 - "$1" "$2" <<'PY_BINARY'
import os, re, sys
from pathlib import Path
root, name = Path(sys.argv[1]).resolve(strict=True), sys.argv[2]
if not root.is_dir() or not re.fullmatch(r"[A-Za-z0-9_.-]+", name) or name in (".", ".."):
    raise SystemExit("engine install: Invalid archive directory or executable name")
found = set()
for path in root.rglob(name):
    try:
        candidate = path.resolve(strict=True)
    except (OSError, RuntimeError):
        continue
    if root not in candidate.parents:
        raise SystemExit("engine install: Archive executable resolves outside extraction directory: " + name)
    if candidate.is_file() and os.access(candidate, os.X_OK):
        found.add(candidate)
if len(found) != 1:
    raise SystemExit("engine install: " + name + (" not found (or not executable) in archive" if not found else " has multiple distinct executable matches in archive"))
print(next(iter(found)))
PY_BINARY
}
if [ "${1:-}" = --resolve-asset ]; then
  [ "$#" -eq 3 ] || fail "usage: --resolve-asset kind release.json"
  resolve_asset "$2" "$3"
  exit
fi
if [ "${1:-}" = --find-binary ]; then
  [ "$#" -eq 3 ] || fail "usage: --find-binary extraction-directory executable-name"
  find_binary "$2" "$3"
  exit
fi
mode=install
case "${1:-}" in --update|--rollback) mode="${1#--}"; shift ;; esac
[ "$#" -eq 1 ] || fail "usage: engines.sh [--update|--rollback] llama|mlx|vllm|hermes|hermes-desktop"
kind="$1"
case "$kind" in
  llama|llama.cpp) kind=llama; entry=llama-server ;;
  mlx|mlx-lm) kind=mlx; entry=mlx_lm.server ;;
  vllm|vllm-metal) kind=vllm; entry=vllm ;;
  hermes) entry=hermes ;;
  hermes-desktop) entry=hermes-desktop ;;
  *) fail "unknown engine: $kind" ;;
esac
[ -n "${AI_LAB_ROOT:-}" ] || fail "AI_LAB_ROOT unset; initialize lab first"
ROOT="$AI_LAB_ROOT"
[ -d "$ROOT" ] && [ -f "$ROOT/.ai-lab-owned.json" ] && [ ! -L "$ROOT/.ai-lab-owned.json" ] || fail "Lab not initialized or missing ownership marker"
[ "$(uname -s)/$(uname -m)" = Darwin/arm64 ] || fail "Native Apple Silicon terminal required"
[ "$(id -u)" -ne 0 ] || fail "Do not run AI Lab as root"
[ "$(cd "$ROOT" && pwd -P)" = "$ROOT" ] || fail "Lab path must be canonical"
[ "$ROOT" != "$HOME" ] || fail "Lab cannot equal the active HOME"
case "$ROOT" in /|/Users|/var|/tmp|/Applications|/System|/Library|/Volumes) fail "Refusing system directory" ;; esac
# All upstream subprocesses receive scoped state even when directly called.
export HOME="$ROOT/home"
export XDG_CACHE_HOME="$ROOT/cache" XDG_CONFIG_HOME="$ROOT/config" XDG_DATA_HOME="$ROOT/data" XDG_STATE_HOME="$ROOT/state"
export TMPDIR="$ROOT/tmp" UV_CACHE_DIR="$ROOT/cache/uv" UV_PYTHON_INSTALL_DIR="$ROOT/python" UV_TOOL_DIR="$ROOT/tools" UV_TOOL_BIN_DIR="$ROOT/bin"
export UV_NO_MODIFY_PATH=1 UV_PYTHON_PREFERENCE=only-managed UV_LINK_MODE=copy
export PIP_CACHE_DIR="$ROOT/cache/pip" PIP_CONFIG_FILE=/dev/null PYTHONNOUSERSITE=1 PYTHONUSERBASE="$ROOT/tools/python-user"
export HF_HOME="$ROOT/models/huggingface" HF_HUB_CACHE="$ROOT/models/huggingface/hub" TORCH_HOME="$ROOT/cache/torch" HERMES_HOME="$ROOT/data/hermes"
export HERMES_RUNTIME_DIR="$HERMES_HOME/tools" HERMES_CONFIG_PATH="$HERMES_HOME/config.yaml"
export npm_config_cache="$ROOT/cache/npm" PNPM_HOME="$ROOT/tools/pnpm" CI=1
export GIT_TERMINAL_PROMPT=0 GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null
# Keep inherited Python/uv environment and alternate indexes away from install subprocess.
unset VIRTUAL_ENV PYTHONPATH PYTHONHOME UV_PROJECT_ENVIRONMENT UV_INDEX_URL UV_EXTRA_INDEX_URL UV_DEFAULT_INDEX UV_INDEX PIP_INDEX_URL PIP_EXTRA_INDEX_URL
for path in home cache config data state tmp python tools bin engines models; do
  [ ! -L "$ROOT/$path" ] || fail "Lab child is a symlink: $ROOT/$path"
  mkdir -p "$ROOT/$path"
done
export PATH="$ROOT/bin:/usr/bin:/bin:/usr/sbin:/sbin"
[ -x /usr/bin/python3 ] || fail "Run xcode-select --install if macOS prompts for developer tools"
root_check() {
  /usr/bin/python3 - "$ROOT" "$1" <<'PY'
import os,sys
root=os.path.realpath(sys.argv[1]); path=os.path.realpath(sys.argv[2])
if path==root or os.path.commonpath([root,path])!=root:
    raise SystemExit("Path not safely inside the lab")
PY
}
root_check "$ROOT/engines"
publish() {
  /usr/bin/python3 - "$ROOT" "$entry" "$1" <<'PY'
import os,sys
from pathlib import Path
root, entry, target = Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3])
target=target.resolve(strict=True)
if (root/"engines") not in target.parents or not os.access(target,os.X_OK):
    raise SystemExit("Unsafe executable target")
link=root/"bin"/entry; previous=root/"bin"/(entry+".previous")
for p in (link,previous):
    if p.exists() and not p.is_symlink():
        raise SystemExit(f"Refusing to replace {p}")
def swap(p,t):
    temp=p.with_name(p.name+".swap-"+str(os.getpid()))
    temp.symlink_to(t)
    os.replace(temp,p)
if link.is_symlink() and link.exists() and link.resolve()!=target:
    prior=link.resolve()
    if (root/"engines") not in prior.parents:
        raise SystemExit("Existing active link is outside engines")
    swap(previous,prior)
swap(link,target)
PY
}
if [ "$mode" = rollback ]; then
  previous="$ROOT/bin/$entry.previous"
  [ -L "$previous" ] && [ -x "$previous" ] || fail "No retained previous generation for $kind"
  publish "$previous"
  log "Rolled back $kind (other generation retained)"
  exit 0
fi
if [ "$mode" = install ] && [ -L "$ROOT/bin/$entry" ] && [ -x "$ROOT/bin/$entry" ]; then
  log "$kind already installed. Use --update $kind deliberately."
  exit 0
fi
lock="$ROOT/engines/.install-$kind"
mkdir "$lock" 2>/dev/null || fail "Another install for $kind is active, or previous interruption left $lock"
mounted=
cleanup() {
  if [ -n "$mounted" ]; then /usr/bin/hdiutil detach "$mounted" >/dev/null 2>&1 || true; fi
  rmdir "$lock" 2>/dev/null || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
stamp="$(date -u +%Y%m%dT%H%M%SZ)-$$"
dest="$ROOT/engines/$kind-$stamp"
mkdir "$dest"
receipt="$dest/receipt.txt"
printf 'engine=%s\ntime=%s\n' "$kind" "$stamp" > "$receipt"
fetch_release() {
  # Fixed public official repositories; no credentials in requests.
  local repo="$1" ref="$2"
  /usr/bin/curl --proto '=https' --tlsv1.2 -fLsS --retry 2 "https://api.github.com/repos/$repo/releases/$ref" -o "$3"
}
release_asset() {
  local repo="$1" selector="$2" ref="${3:-latest}"
  local metadata="$dest/$selector.release.json" parsed="$dest/$selector.release.txt"
  fetch_release "$repo" "$ref" "$metadata"
  if ! resolve_asset "$selector" "$metadata" > "$parsed"; then return 2; fi
  REL_TAG=$(sed -n '1p' "$parsed")
  REL_NAME=$(sed -n '2p' "$parsed")
  REL_URL=$(sed -n '3p' "$parsed")
  REL_DIGEST=$(sed -n '4p' "$parsed")
  log "Downloading $repo $REL_TAG ($REL_NAME)"
  /usr/bin/curl --proto '=https' --tlsv1.2 -fLsS --retry 2 "$REL_URL" -o "$dest/$REL_NAME"
  computed=$(/usr/bin/shasum -a 256 "$dest/$REL_NAME" | awk '{print $1}')
  if [ "$REL_DIGEST" != unpublished ]; then
    [ "$computed" = "${REL_DIGEST#sha256:}" ] || fail "Published SHA-256 mismatch: $REL_NAME"
  else
    log "Publisher did not supply an API digest. HTTPS source verified; local digest recorded."
  fi
  printf 'release=%s@%s asset=%s sha256=%s published_digest=%s\n' "$repo" "$REL_TAG" "$REL_NAME" "$computed" "$REL_DIGEST" >> "$receipt"
  REL_FILE="$dest/$REL_NAME"
}
extract() {
  mkdir -p "$2"
  case "$1" in
    *.tgz|*.tar.gz) /usr/bin/tar -xzf "$1" -C "$2" ;;
    *.zip) /usr/bin/ditto -x -k "$1" "$2" ;;
    *) fail "Unrecognized release archive $1" ;;
  esac
}
ensure_uv() (
  if [ -x "$ROOT/bin/uv" ]; then exit 0; fi
  mkdir "$ROOT/engines/.install-uv" 2>/dev/null || fail "Other uv installation is active"
  trap 'rmdir "$ROOT/engines/.install-uv" 2>/dev/null || true' EXIT
  dest="$ROOT/engines/uv-$stamp"
  receipt="$dest/receipt.txt"
  mkdir "$dest"
  release_asset astral-sh/uv uv
  extract "$REL_FILE" "$dest/extracted"
  uv_path=$(find_binary "$dest/extracted" uv)
  "$uv_path" --version >> "$receipt"
  ln -s "$uv_path" "$ROOT/bin/uv"
)
venv() {
  ensure_uv
  uv python install --no-bin "$1"
  uv venv "$dest/venv" --python "$1"
  PY="$dest/venv/bin/python"
  "$PY" -c 'import platform,sys; assert platform.machine()=="arm64"; print(sys.version)' >> "$receipt"
}
freeze() {
  uv pip freeze --python "$PY" > "$dest/requirements.freeze.txt"
  local status
  if uv pip check --python "$PY" > "$dest/dependency-check.txt" 2>&1; then
    cat "$dest/dependency-check.txt"
  else
    status=$?
    cat "$dest/dependency-check.txt" >&2
    # Metal 0.35.0 intentionally overrides the core Torch pin. Accept only
    # the exact reviewed upstream override with a successful native import.
    [ "$kind" = vllm ] || return "$status"
    "$PY" -I "$REPO/vllm_dependency_check.py" "$plugin_tag" "$core_tag" "$dest/dependency-check.txt" | tee -a "$receipt"
  fi
}
case "$kind" in
  llama)
    # New semantic versions can contain only an official pointer to the
    # tested nightly binaries. Follow that verified asset rather than picking
    # an unrelated newer prerelease.
    if [ "$mode" = install ]; then
      # Official Apple Silicon build corresponding to the tested server CLI contract.
      release_asset ggml-org/llama.cpp llama tags/b13708
    else
      fetch_release ggml-org/llama.cpp latest "$dest/llama.stable.json"
      if resolve_asset llama "$dest/llama.stable.json" >/dev/null 2>&1; then
        release_asset ggml-org/llama.cpp llama
      else
        release_asset ggml-org/llama.cpp llama-pointer
        nightly=$(tr -d '[:space:]' < "$REL_FILE")
        [[ "$nightly" =~ ^b[0-9]+$ ]] || fail "Invalid llama.cpp stable nightly pointer"
        release_asset ggml-org/llama.cpp llama "tags/$nightly"
      fi
    fi
    extract "$REL_FILE" "$dest/extracted"
    target=$(find_binary "$dest/extracted" llama-server)
    /usr/bin/lipo -verify_arch arm64 "$target" || fail "llama-server is not an Apple Silicon executable"
    "$target" --version >> "$receipt" 2>&1
    ;;
  mlx)
    venv 3.12
    if [ "$mode" = install ]; then
      # Native server controller is validated against this published CLI contract.
      uv pip install --python "$PY" "mlx-lm==0.32.2"
    else
      uv pip install --python "$PY" mlx-lm
    fi
    freeze
    target="$dest/venv/bin/mlx_lm.server"
    "$target" --help > "$dest/help.txt"
    ;;
  vllm)
    venv 3.12
    if [ "$mode" = install ]; then
      release_asset vllm-project/vllm-metal vllm-metal tags/v0.35.0
    else
      release_asset vllm-project/vllm-metal vllm-metal
    fi
    plugin_wheel="$REL_FILE"; plugin_tag="$REL_TAG"
    pinurl="https://raw.githubusercontent.com/vllm-project/vllm-metal/$plugin_tag/.github/vllm-release-tag.commit"
    if /usr/bin/curl --proto '=https' --tlsv1.2 -fLsS "$pinurl" -o "$dest/core-pin.txt"; then
      core_tag=$(tr -d '[:space:]' < "$dest/core-pin.txt")
    else
      /usr/bin/curl --proto '=https' --tlsv1.2 -fLsS "https://raw.githubusercontent.com/vllm-project/vllm-metal/$plugin_tag/install.sh" -o "$dest/upstream-install-reference.sh"
      version=$(sed -n 's/^VLLM_VERSION="\([^"]*\)".*/\1/p' "$dest/upstream-install-reference.sh" | head -n 1)
      core_tag="v$version"
    fi
    [[ "$core_tag" =~ ^v[0-9]+\.[0-9]+\.[0-9]+([.-][A-Za-z0-9.]+)?$ ]] || fail "Missing/invalid matching vLLM release pin"
    release_asset vllm-project/vllm vllm-core "tags/$core_tag"
    uv pip install --python "$PY" "$REL_FILE"
    uv pip install --python "$PY" "$plugin_wheel"
    torch_requirements=$("$PY" -I -c 'from importlib.metadata import distribution; print(distribution("vllm-metal").locate_file("vllm_metal/requirements-torch.txt"))')
    if [ -f "$torch_requirements" ]; then uv pip install --python "$PY" -r "$torch_requirements"; fi
    freeze
    target="$dest/venv/bin/vllm"
    "$target" --version >> "$receipt" 2>&1
    ;;
  hermes-desktop)
    release_asset NousResearch/hermes-agent hermes-desktop
    # The CDN link is published by the corresponding immutable stable release
    # body, but the API provides no digest. Trust the notarized Apple signature,
    # hard-pin the official Nous Team ID, and retain the local artifact digest.
    /usr/bin/hdiutil verify "$REL_FILE" >> "$receipt" 2>&1
    mounted="$dest/mount"; mkdir "$mounted"
    /usr/bin/hdiutil attach -readonly -nobrowse -mountpoint "$mounted" "$REL_FILE"
    app_source="$mounted/Hermes Agent.app"
    [ -d "$app_source" ] && [ ! -L "$app_source" ] || fail "Expected Hermes Agent.app not found in DMG"
    app="$dest/Hermes Agent.app"
    /usr/bin/ditto "$app_source" "$app"
    /usr/bin/hdiutil detach "$mounted"; mounted=
    /usr/bin/codesign --verify --deep --strict --verbose=2 "$app"
    /usr/bin/codesign -dv --verbose=4 "$app" > "$dest/codesign.txt" 2>&1
    grep -qx 'TeamIdentifier=763K57MW7Z' "$dest/codesign.txt" || fail "Hermes signer is not the expected Nous Research developer team"
    /usr/sbin/spctl --assess --type execute --verbose=4 "$app" > "$dest/gatekeeper.txt" 2>&1
    bundle_version=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$app/Contents/Info.plist")
    [ "$bundle_version" = "${REL_TAG#v}" ] || fail "Hermes Desktop app version differs from published tag"
    exe=$(/usr/libexec/PlistBuddy -c 'Print :CFBundleExecutable' "$app/Contents/Info.plist")
    [ -n "$exe" ] && [[ "$exe" != */* ]] || fail "Invalid app executable name"
    real_exe="$app/Contents/MacOS/$exe"
    [ -x "$real_exe" ] || fail "Native Hermes executable missing"
    /usr/bin/lipo -archs "$real_exe" | grep -qw arm64 || fail "Hermes Desktop is not an Apple Silicon binary"
    printf 'app_version=%s\nteam_id=763K57MW7Z\n' "$bundle_version" >> "$receipt"
    # Do not use open(1): LaunchServices can discard shell environment. The
    # supported app may still write OS-native preferences, permissions and
    # crash records. Never launch it during installation.
    target="$dest/hermes-desktop"
    /usr/bin/python3 - "$ROOT" "$real_exe" "$target" <<'PY_DESKTOP'
import shlex,sys,os
from pathlib import Path
root=Path(sys.argv[1]); exe=sys.argv[2]; launcher=Path(sys.argv[3])
q=shlex.quote
gui=root/"data/hermes-desktop"
with launcher.open("x") as f:
    f.write("#!/bin/bash\nset -eu\numask 077\nunset UV_PYTHON_PREFERENCE\n")
    for key,val in {"HOME":root/"home","HERMES_HOME":root/"data/hermes","HERMES_DESKTOP_USER_DATA_DIR":gui,"XDG_CACHE_HOME":root/"cache","XDG_CONFIG_HOME":root/"config","XDG_DATA_HOME":root/"data","TMPDIR":root/"tmp"}.items():
        f.write("export "+key+"="+q(str(val))+"\n")
    f.write("mkdir -p "+q(str(gui))+"\n")
    f.write("exec "+q(exe)+" "+q("--user-data-dir="+str(gui))+' "$@"\n')
launcher.chmod(0o700)
PY_DESKTOP
    log "Hermes Agent.app installed and signature verified. Launch only via ./lab hermes-desktop. Decline auto-start and automatic update if prompted; macOS may retain system records."
    ;;
  hermes)
    fetch_release NousResearch/hermes-agent latest "$dest/hermes.release.json"
    tag=$(resolve_asset tag "$dest/hermes.release.json")
    /usr/bin/git clone --depth 1 --branch "$tag" --recurse-submodules https://github.com/NousResearch/hermes-agent.git "$dest/source"
    /usr/bin/git -C "$dest/source" rev-parse HEAD >> "$receipt"
    # The current official source bootstrap owns its exact Python/Node/pnpm
    # tool versions and the locked Python environment. Runtime-only does
    # not add shell profiles, auto-start services, or run provider setup.
    # Keep the official PM store in the same scoped Hermes data home.
    mkdir -p "$HERMES_HOME" "$HERMES_RUNTIME_DIR"
    /usr/bin/python3 - "$HERMES_HOME" <<'PY_SEED'
from pathlib import Path
import os,sys
p=Path(sys.argv[1])/"config.yaml"
try:
    fd=os.open(p,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
except FileExistsError:
    pass
else:
    with os.fdopen(fd,"w") as f:
        f.write("""# AI Lab initial local backend (edit through Hermes settings).
model:
  provider: custom
  default: local
  base_url: http://127.0.0.1:8080/v1
  api_key: local
webapp:
  enabled: false
  host: 127.0.0.1
  port: 9120
fallback_providers: []
""")
PY_SEED
    export HERMES_NONINTERACTIVE=1
    log "Preparing official Hermes PM toolchain and frozen Python dependencies..."
    (cd "$dest/source" && /bin/bash "$REPO/hermes_env.sh" /bin/bash setup-hermes.sh --runtime-only)
    # PM facts select the verified store interpreter. Publish the upstream
    # launcher into our generation (not the real user's PATH).
    boot_py=$(/usr/bin/python3 - "$HERMES_RUNTIME_DIR" <<'PY_BOOT'
import json, sys
from pathlib import Path
r=Path(sys.argv[1])
facts=json.loads((r/"facts.json").read_text())
p=(r/facts["packages"]["python"]["entry"]/"bin/python3").resolve(strict=True)
if r.resolve() not in p.parents: raise SystemExit("Unexpected Hermes interpreter outside PM store")
print(p)
PY_BOOT
)
    mkdir -p "$dest/launchers"
    (cd "$dest/source" && /bin/bash "$REPO/hermes_env.sh" "$boot_py" -I -X utf8 hermes_cli/_launchers.py "$dest/launchers")
    # Keep the same isolated, conflict-free environment on later CLI/PM/webapp
    # runs, even when invoked from ./lab run (which normally prefers managed uv).
    # Copy only our scoped wrapper into this generation; do not edit upstream.
    cp "$REPO/hermes_env.sh" "$dest/hermes-env.sh"
    target="$dest/hermes"
    /usr/bin/python3 - "$dest/hermes-env.sh" "$dest/launchers/hermes" "$target" <<'PY_HERMES_WRAPPER'
import shlex,sys
from pathlib import Path
scope, upstream, target = map(Path, sys.argv[1:])
if not scope.is_file() or not upstream.is_file():
    raise SystemExit("Hermes managed launcher was not generated")
with target.open("x") as handle:
    handle.write("#!/bin/bash\nset -eu\nexec /bin/bash "+shlex.quote(str(scope))+" "+shlex.quote(str(upstream))+' "$@"\n')
target.chmod(0o700)
PY_HERMES_WRAPPER
    "$target" --version >> "$receipt" 2>&1
    "$target" pm status > "$dest/pm-status.json"
    log "Building official Hermes Desktop Webapp (no gateway launch or login)..."
    # Upstream build-only does not accept runtime binding flags.
    "$target" webapp --build-only
    [ -f "$dest/source/apps/desktop/dist-webapp/index.html" ] || fail "Hermes Webapp did not produce index.html"
    printf 'Hermes webapp: official frontend built; gateway not started\n' >> "$receipt"
    ;;
esac
[ -x "$target" ] || fail "Installed engine entrypoint missing: $target"
publish "$target"
log "$kind ready: $ROOT/bin/$entry"
log "Receipt: $receipt (old generation retained for rollback if updating)"

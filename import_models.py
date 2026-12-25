#!/usr/bin/env python3
"""Non-destructive, resumable import of Juri's LAN model library."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from urllib.parse import quote

CHUNK = 4 * 1024 * 1024
FORMAT = "mac-ai-lab-v1"


class ImportError_(RuntimeError):
    """User-actionable import failure."""


def fmt(n: int) -> str:
    return f"{n / (1024 ** 3):.2f} GiB"


def root_path() -> Path:
    raw = Path(os.environ.get("AI_LAB_ROOT", str(Path.home() / "AI-Lab"))).expanduser()
    root = raw.resolve(strict=True)
    if root != Path(os.path.abspath(raw)):
        raise ImportError_("AI_LAB_ROOT must be the original canonical installation path, not a symlink.")
    sentinel = root / ".ai-lab-owned.json"
    if sentinel.is_symlink() or not sentinel.is_file():
        raise ImportError_("No AI Lab installation at this path. Run ./install.sh first.")
    expected = {"format": FORMAT, "root": str(root), "owner": os.getuid()}
    record = json.loads(sentinel.read_text(encoding="utf-8"))
    if (not isinstance(record, dict) or not all(record.get(k) == v for k, v in expected.items())
            or root.stat().st_uid != os.getuid()):
        raise ImportError_("AI Lab ownership marker does not match this path/account.")
    return root


def checked_dir(root: Path, relative: Path) -> Path:
    """Never follow a pre-existing symlink in a writable path."""
    dest = root
    for part in relative.parts:
        if part in ("", ".", "..") or os.path.isabs(part):
            raise ImportError_("Unsafe destination path.")
        dest = dest / part
        if dest.is_symlink():
            raise ImportError_(f"Symlink destination is not permitted: {dest}")
        dest.mkdir(mode=0o700, exist_ok=True)
        if not dest.is_dir():
            raise ImportError_(f"Destination is not a directory: {dest}")
    return dest


def scan(root: Path) -> tuple[list[Path], list[tuple[Path, os.stat_result]]]:
    """Reject symlinks, device files and unreadable subtrees instead of silently skipping them."""
    dirs: list[Path] = []
    files: list[tuple[Path, os.stat_result]] = []
    def onerror(error: OSError):
        raise error
    for base, children, names in os.walk(root, followlinks=False, onerror=onerror):
        parent = Path(base)
        if parent.is_symlink():
            raise ImportError_(f"Source contains a symlink: {parent}")
        dirs.append(parent.relative_to(root))
        for name in sorted(children + names):
            p = parent / name
            info = p.lstat()
            if stat.S_ISDIR(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode):
                raise ImportError_(f"Source contains a symlink or special file: {p}")
            files.append((p.relative_to(root), info))
    # APFS is commonly case-insensitive. Detect aliases before any model
    # copy rather than let one name hide or overwrite another.
    seen: dict[str, Path] = {}
    for relative in dirs + [item[0] for item in files]:
        key = unicodedata.normalize("NFC", str(relative)).casefold()
        if key in seen and seen[key] != relative:
            raise ImportError_(f"Ambiguous filenames on macOS: {seen[key]} and {relative}")
        seen[key] = relative
    return sorted(dirs), sorted(files, key=lambda item: str(item[0]))


def read_hash(path: Path) -> str:
    if path.is_symlink() or not path.is_file():
        raise ImportError_(f"Expected a regular file: {path}")
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def safe_leaf(base: Path, relative: Path) -> Path:
    p = base / relative
    for component in relative.parts:
        if component in (".", "..", ""):
            raise ImportError_("Unsafe relative file path.")
    parent = base
    for part in relative.parts[:-1]:
        parent = parent / part
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            raise ImportError_(f"Unsafe directory: {parent}")
    if p.is_symlink() or (p.exists() and not p.is_file()):
        raise ImportError_(f"Unsafe file destination: {p}")
    return p


def identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino


def same_source(path: Path, expected: os.stat_result):
    if path.is_symlink() or identity(path.stat()) != identity(expected):
        raise ImportError_(f"Source changed during import: {path}. Re-run when the source is stable.")


def copy_file(source: Path, destination: Path, partial: Path, expected: os.stat_result) -> str:
    same_source(source, expected)
    if destination.exists():
        if destination.stat().st_size != expected.st_size or read_hash(destination) != read_hash(source):
            raise ImportError_(f"Destination conflict (not overwritten): {destination}")
        same_source(source, expected)
        return "already verified"
    digest = hashlib.sha256()
    # Validate partial bytes against original before reusing them. If the source
    # has changed since the partial was written, restart only this staged copy.
    offset = partial.stat().st_size if partial.exists() else 0
    if offset > expected.st_size:
        offset = 0
    with source.open("rb") as src:
        if offset:
            remaining = offset
            valid = True
            with partial.open("rb") as old:
                while remaining:
                    size = min(CHUNK, remaining)
                    incoming, previous = src.read(size), old.read(size)
                    if len(incoming) != size or incoming != previous:
                        valid = False
                        break
                    digest.update(incoming)
                    remaining -= size
            if not valid:
                offset = 0
                digest = hashlib.sha256()
                src.seek(0)
        with partial.open("ab" if offset else "wb") as out:
            total = offset
            started = last_report = time.monotonic()
            while block := src.read(CHUNK):
                out.write(block)
                digest.update(block)
                total += len(block)
                now = time.monotonic()
                if now - last_report >= 5:
                    rate = (total - offset) / max(now - started, 0.001)
                    percent = 100 * total / max(expected.st_size, 1)
                    print(f"  {percent:.1f}% | {fmt(total)} / {fmt(expected.st_size)} | "
                          f"{rate / 1024 ** 2:.1f} MiB/s", flush=True)
                    last_report = now
            out.flush()
            os.fsync(out.fileno())
        if total != expected.st_size:
            raise ImportError_(f"Source size changed: {source}")
    same_source(source, expected)
    if read_hash(partial) != digest.hexdigest():
        raise ImportError_(f"Checksum mismatch; staged file retained for inspection: {partial}")
    os.utime(partial, ns=(expected.st_atime_ns, expected.st_mtime_ns))
    # Atomic no-clobber publication on the same filesystem. On APFS this
    # hard-link changes no file content and fails if another file appeared.
    try:
        os.link(partial, destination, follow_symlinks=False)
    except FileExistsError as exc:
        raise ImportError_(f"Destination appeared during import (not overwritten): {destination}") from exc
    partial.unlink()
    return "resumed + SHA-256 verified" if offset else "copied + SHA-256 verified"


def transfer(source: Path, root: Path, namespace: str, *, dry_run: bool = False) -> tuple[int, int]:
    source = source.resolve(strict=True)
    if not source.is_dir():
        raise ImportError_(f"Source is not a folder: {source}")
    destination = root / "models" / "library"
    if source == destination or source in destination.parents or destination in source.parents:
        raise ImportError_("Model source overlaps its destination.")
    # Check target directories before using the lock or any staging.
    destination = checked_dir(root, Path("models/library"))
    stage = checked_dir(root, Path("tmp/import-parts") / hashlib.sha256(namespace.encode()).hexdigest()[:16])
    lock_path = safe_leaf(root, Path("tmp/import.lock"))
    with lock_path.open("a+b") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ImportError_("Another import is running in this AI Lab.") from exc
        dirs, files = scan(source)
        if not files:
            raise ImportError_("Source contains no files to import. Check the model folder.")
        # Destination and staging directories are validated even for dry runs;
        # no models are changed, copied or removed in the preflight.
        for d in dirs:
            if d != Path("."):
                checked_dir(destination, d)
                checked_dir(stage, d)
        total, need = 0, 0
        for relative, info in files:
            total += info.st_size
            dest = safe_leaf(destination, relative)
            pending = safe_leaf(stage, relative)
            if dest.exists():
                if dest.stat().st_size != info.st_size:
                    raise ImportError_(f"Destination conflict (not overwritten): {dest}")
            else:
                # Stage + published file share one APFS volume. Hard-link
                # publication avoids doubling required free space. Invalid
                # partials are truncated before replacement.
                old = pending.stat().st_size if pending.exists() else 0
                need += max(info.st_size - old, 0)
        free = shutil.disk_usage(destination).free
        if stage.stat().st_dev != destination.stat().st_dev:
            raise ImportError_("Staging and model folder must be on the same filesystem.")
        print(f"Source: {source}\nDestination: {destination}\n"
              f"Library: {len(files)} files, {fmt(total)}\n"
              f"Additional space (estimate): {fmt(need)}; free: {fmt(free)}", flush=True)
        if need > free:
            raise ImportError_("Not enough available space. Existing verified files and partial copies are retained.")
        if dry_run:
            print("Preflight only. No model files copied or overwritten.", flush=True)
            return len(files), total
        for i, (relative, info) in enumerate(files, 1):
            dest, pending = safe_leaf(destination, relative), safe_leaf(stage, relative)
            print(f"[{i}/{len(files)}] {relative} ({fmt(info.st_size)})", flush=True)
            outcome = copy_file(source / relative, dest, pending, info)
            print(f"  {outcome}", flush=True)
        print(f"Import verified: {len(files)} files, {fmt(total)}. Server originals untouched.", flush=True)
        return len(files), total


def smb_connection(host: str, share: str, account: str, folder: str) -> tuple[str, Path, str]:
    """Validate separate inputs, with no embedded credential or persisted defaults."""
    if any(ord(ch) < 32 or ord(ch) == 127 for value in (host, share, account, folder) for ch in value):
        raise ImportError_("Server connection fields cannot contain control characters.")
    host = host.strip()
    share = share.strip()
    account = account.strip()
    # Accept ordinary hostnames/IPv4 and bracketed IPv6. A complete URL,
    # embedded username/password, port or redirect is not a hostname.
    bare = host[1:-1] if host.startswith("[") and host.endswith("]") else host
    try:
        ip = ipaddress.ip_address(bare)
    except ValueError:
        labels = host.rstrip(".").split(".")
        if not host or len(host) > 253 or not all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label) for label in labels):
            raise ImportError_("Enter a DNS hostname or IP address only, not an SMB URL.")
        host = host.lower()
    else:
        if getattr(ip, "scope_id", None):
            raise ImportError_("Use an unscoped IP address or DNS hostname for the file server.")
        host = f"[{ip.compressed}]" if ip.version == 6 else ip.compressed
    if not share or share in (".", "..") or any(ch in share for ch in "/\\"):
        raise ImportError_("Enter one SMB share name, not a directory path.")
    if not account or any(ch in account for ch in ":/\\"):
        raise ImportError_("Enter only the SMB account name; passwords are entered in the native prompt.")
    folder = folder.strip().replace("\\", "/")
    parts = folder.split("/") if folder else []
    if any(part in ("", ".", "..") or ":" in part for part in parts):
        raise ImportError_("Enter a folder path relative to the share, without leading/trailing slash or traversal.")
    relative = Path(*parts)
    url = "//" + quote(account, safe="") + "@" + host + "/" + quote(share, safe="")
    # Used only to derive the import staging hash; the plain connection fields
    # are not stored by the importer. Same input resumes the same partials.
    namespace = "smb:" + url + "/" + relative.as_posix()
    return url, relative, namespace


def prompt_smb() -> tuple[str, Path, str]:
    if sys.platform != "darwin":
        raise ImportError_("Automatic SMB mounting requires macOS. Use --mounted with an existing folder.")
    if not sys.stdin.isatty():
        raise ImportError_("Run this command in Terminal so the native SMB password prompt can be displayed.")
    print("Enter the LAN model share details. Do not enter a password until the native SMB prompt.", flush=True)
    try:
        host = input("Server hostname or IP address: ")
        share = input("SMB share name: ")
        folder = input("Model folder inside share (relative path; empty for share root): ")
        account = input("SMB account name: ")
    except EOFError as exc:
        raise ImportError_("Server connection cancelled.") from exc
    return smb_connection(host, share, account, folder)


@contextlib.contextmanager
def mounted_smb(root: Path, url: str, relative: Path):
    temp = checked_dir(root, Path("tmp"))
    point = Path(tempfile.mkdtemp(prefix="model-share-", dir=temp))
    mounted = False
    try:
        print("Connecting to the selected share. Enter your server password only in the native prompt, if requested.", flush=True)
        # Mount read-only and keep password input in the native system prompt.
        # No password or token is placed in an argument, configuration or log.
        try:
            subprocess.run(["/sbin/mount_smbfs", "-s", "-o", "nobrowse,rdonly", url, str(point)], check=True)
        except subprocess.CalledProcessError as exc:
            raise ImportError_("Could not mount the selected model share. Check connection and access, then retry.") from exc
        mounted = True
        if not os.statvfs(point).f_flag & getattr(os, "ST_RDONLY", 1):
            raise ImportError_("macOS did not mount the share read-only; aborting.")
        source = point
        for part in relative.parts:
            source = source / part
            if source.is_symlink():
                raise ImportError_("Remote model folder contains a symlink.")
        if not source.is_dir():
            raise ImportError_("Connected to the share, but the selected model folder was not found. Check the relative path.")
        yield source
    finally:
        if mounted or os.path.ismount(point):
            result = subprocess.run(["/sbin/umount", str(point)], check=False)
            if result.returncode:
                print(f"Could not unmount {point}. Unmount it manually; no directory data was deleted.", file=sys.stderr)
                raise ImportError_("Native SMB unmount failed; safely unmount the retained mount point.")
        try:
            point.rmdir()
        except OSError:
            print(f"Temporary mount directory retained: {point}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import the complete LAN model library, without touching server originals.")
    parser.add_argument("--mounted", type=Path, metavar="FOLDER", help="Already mounted model folder (source is never modified).")
    parser.add_argument("--dry-run", action="store_true", help="Check source, destination and estimated space without copying models.")
    args = parser.parse_args(argv)
    try:
        root = root_path()
        if args.mounted:
            if args.mounted.is_symlink():
                raise ImportError_("Use the original mounted model folder, not a symlink.")
            source = args.mounted.expanduser().resolve(strict=True)
            transfer(source, root, f"mounted:{source}", dry_run=args.dry_run)
        else:
            url, relative, namespace = prompt_smb()
            with mounted_smb(root, url, relative) as source:
                transfer(source, root, namespace, dry_run=args.dry_run)
        return 0
    except (ImportError_, OSError, ValueError, subprocess.CalledProcessError) as exc:
        print(f"Import stopped: {exc}\nPrevious completed models and partials remain. Re-run the same command to resume.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nImport interrupted. Completed/partial copies remain, ready to resume.", file=sys.stderr)
        return 130


def interrupt_on_term(signum, frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, interrupt_on_term)
    raise SystemExit(main())

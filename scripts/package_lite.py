"""Build a native Lite archive from a clean portable Python and pinned dependencies."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from runtime import native_target

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "player/node_modules"
DIST = ROOT / "dist"
RUNTIME = (
    "README.md",
    "start.py",
    "scripts/runtime.py",
    "scripts/__init__.py",
    "integrations/ourmessanger/*.mjs",
    "integrations/ourmessanger/package.json",
    "integrations/ourmessanger/pnpm-lock.yaml",
    "requirements.txt",
    "app/*.py",
    "player/*.js",
    "player/index.html",
    "player/style.css",
    "player/package*.json",
    "player/youtube-filter/*.js",
    "player/youtube-filter/manifest.json",
    "player/youtube-filter/player.css",
    "player/filter/index.js",
    "player/filter/NOTICE.txt",
)


def release_files():
    launchers = {
        "win32": ["Start.cmd"],
        "darwin": ["Start.command", "start.sh"],
        "linux": ["start.sh"],
    }
    for pattern in (*launchers[sys.platform], *RUNTIME):
        files = sorted(ROOT.glob(pattern))
        if not files:
            raise SystemExit(f"Missing {pattern}. See README.md for release prerequisites.")
        yield from files
    rules = ROOT / "player/filter/easylist.txt"
    if rules.is_file():
        yield rules
    packages = json.loads((ROOT / "player/package-lock.json").read_text(encoding="utf-8"))[
        "packages"
    ]
    runtime = [
        ROOT / "player" / key for key, item in packages.items() if key and not item.get("dev")
    ]
    for path in sorted(MODULES.rglob("*")):
        if path.name != ".office-dj-lock" and not any(path.is_relative_to(pkg) for pkg in runtime):
            continue
        if path.is_dir() or path.name in {".DS_Store", ".package-lock.json"}:
            continue
        if path.is_relative_to(MODULES / "hls.js") and path.relative_to(MODULES).as_posix() not in {
            "hls.js/dist/hls.min.js",
            "hls.js/LICENSE",
            "hls.js/package.json",
        }:
            continue
        yield path


def prepare_python(source, work):
    runtime = work / "python"
    if source:
        # Only accept a clean standalone distribution, never a system interpreter.
        if not source.name.startswith("cpython-3.12.") or (source / "pyvenv.cfg").exists():
            raise SystemExit("Expected a fresh uv-managed CPython 3.12 directory.")
        shutil.copytree(source, runtime, symlinks=True)
    else:
        if native_target() != "darwin-x64":
            raise SystemExit("Run with --managed to package CPython 3.12.")
        archive = ROOT / "vendor/python-mac.tar.gz"
        with archive.open("rb") as file:
            if (
                hashlib.file_digest(file, "sha256").hexdigest()
                != "c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995"
            ):
                raise SystemExit("Unexpected Python archive")
        with tarfile.open(archive) as package:
            package.extractall(work, filter="data")
    if sys.platform == "win32":
        site = runtime / "Lib/site-packages"
        python = runtime / "python.exe"
    else:
        site = runtime / "lib/python3.12/site-packages"
        python = runtime / "bin/python3.12"
    wheels = ROOT / "vendor/wheels"
    extra = ["--no-index", "--find-links", wheels] if wheels.is_dir() else []
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "install",
            "--isolated",
            "--disable-pip-version-check",
            "--no-compile",
            "--target",
            site,
            *extra,
            "-r",
            ROOT / "requirements.txt",
        ],
        check=True,
    )
    subprocess.run(
        [
            python,
            "-I",
            "-B",
            "-c",
            "import dotenv,telegram,sqlite3;assert sqlite3.sqlite_version_info>=(3,37)",
        ],
        check=True,
    )
    return runtime


def add(archive, path, base, prefix):
    if (
        not path.resolve().is_relative_to(base.resolve())
        or path.name.startswith(".env")
        or path.name in {"env", "env.txt", ".npmrc", ".netrc"}
        or path.suffix in {".env", ".key", ".db", ".sqlite3", ".log", ".tgz"}
    ):
        raise ValueError(f"Unexpected file: {path}")
    archive.write(path, Path("DJ-kuca-Lite") / prefix / path.relative_to(base))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--managed", action="store_true", help="Get a fresh standalone Python with uv"
    )
    args = parser.parse_args()
    lock = ROOT / "player/package-lock.json"
    installed = MODULES / ".office-dj-lock"
    if not installed.exists() or installed.read_bytes() != lock.read_bytes():
        raise SystemExit("Run start.py --check first.")
    if not (MODULES / "hls.js/dist/hls.min.js").is_file():
        raise SystemExit("Missing hls.js runtime.")
    DIST.mkdir(exist_ok=True)
    output = DIST / f"DJ-kuca-Lite-{native_target()}.zip"
    partial = output.with_suffix(".zip.tmp")
    with tempfile.TemporaryDirectory() as temp:
        source = None
        if args.managed:
            location = Path(temp) / "managed"
            command = ["uv", "python", "install", "--install-dir", location]
            try:
                subprocess.run([*command, "3.12"], check=True)
            except subprocess.CalledProcessError:
                if native_target() != "win32-arm64":
                    raise
                subprocess.run([*command, "cpython-3.12-windows-x86_64-none"], check=True)
            (source,) = [
                p for p in location.glob("cpython-3.12.*") if p.is_dir() and not p.is_symlink()
            ]
        runtime = prepare_python(source, Path(temp))
        with ZipFile(partial, "w", compression=ZIP_DEFLATED) as archive:
            for path in release_files():
                if path.is_symlink() or path.suffix == ".pem":
                    raise ValueError(f"Unexpected file: {path}")
                add(archive, path, ROOT, "")
            for path in sorted(runtime.rglob("*")):
                if not path.is_file() or path.suffix == ".pyc" or "__pycache__" in path.parts:
                    continue
                # Only the versioned executable is used. Do not duplicate python via bin symlinks.
                if (
                    path.is_symlink()
                    and path.parent == runtime / "bin"
                    and path.name != "python3.12"
                ):
                    continue
                add(archive, path, runtime, "vendor/python")
    partial.replace(output)
    print(f"{output.name} · {output.stat().st_size / 1024**2:.1f} MiB")


if __name__ == "__main__":
    main()

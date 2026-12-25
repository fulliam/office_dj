"""Build a portable Intel Mac release from an explicit list of runtime assets."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "player/node_modules"
DIST = ROOT / "dist"
OUTPUT = DIST / "DJ-kuca-Lite.zip"
RUNTIME = (
    "Start.command",
    "requirements.txt",
    "scripts/*.sh",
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
    "player/filter/easylist.txt",
    "vendor/python-mac.tar.gz",
    "vendor/wheels/*.whl",
)


def release_files():
    for pattern in RUNTIME:
        files = sorted(ROOT.glob(pattern))
        if not files:
            raise SystemExit(f"Missing {pattern}. See README.md for release prerequisites.")
        yield from files

    for path in sorted(MODULES.rglob("*")):
        if path.is_dir() or path.name in {".DS_Store", ".package-lock.json"}:
            continue
        if path.is_relative_to(MODULES / "hls.js") and path.relative_to(MODULES).as_posix() not in {
            "hls.js/dist/hls.min.js",
            "hls.js/LICENSE",
            "hls.js/package.json",
        }:
            continue
        yield path


def main():
    lock = ROOT / "player/package-lock.json"
    installed = MODULES / ".office-dj-lock"
    if not installed.exists() or installed.read_bytes() != lock.read_bytes():
        raise SystemExit("Run ./Start.command --check first.")
    if not (MODULES / "hls.js/dist/hls.min.js").is_file():
        raise SystemExit("Missing hls.js runtime.")
    DIST.mkdir(exist_ok=True)
    partial = OUTPUT.with_suffix(".zip.tmp")
    with ZipFile(partial, "w", compression=ZIP_DEFLATED) as archive:
        for path in release_files():
            if (
                path.is_symlink()
                or not path.resolve().is_relative_to(ROOT)
                or path.name.startswith(".env")
                or path.name in {"env", "env.txt", ".npmrc"}
                or path.suffix in {".env", ".key", ".pem", ".db", ".sqlite3", ".log"}
            ):
                raise ValueError(f"Unexpected file: {path}")
            archive.write(path, Path("DJ-kuca-Lite") / path.relative_to(ROOT))
    partial.replace(OUTPUT)
    print(f"{OUTPUT.name} · {OUTPUT.stat().st_size / 1024**2:.1f} MiB")


if __name__ == "__main__":
    main()

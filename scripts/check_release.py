"""Validate the distributable using the actual OS launcher in a fresh directory."""

import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    (archive,) = (ROOT / "dist").glob("DJ-kuca-Lite-*.zip")
    with (
        tempfile.TemporaryDirectory(prefix="Office DJ ") as tmp,
        zipfile.ZipFile(archive) as bundle,
    ):
        for entry in bundle.infolist():
            name = Path(entry.filename)
            if (
                name.name.startswith(".env")
                or name.suffix in {".tgz", ".sqlite3", ".db", ".log"}
                or "electron.app" in entry.filename.lower()
                or name.name in {"electron", "electron.exe"}
            ):
                raise SystemExit(f"Unexpected file in Lite: {entry.filename}")
            file = Path(bundle.extract(entry, tmp))
            if os.name != "nt" and entry.external_attr >> 16 & 0o111:
                file.chmod(0o755)
        app = Path(tmp) / "DJ-kuca-Lite"
        launcher = {"win32": "Start.cmd", "linux": "start.sh", "darwin": "Start.command"}[
            sys.platform
        ]
        for _ in range(2):
            subprocess.run([app / launcher, "--check"], cwd=app, check=True, timeout=120)
        if (app / ".venv").exists():
            raise SystemExit("Portable Python was not used.")


if __name__ == "__main__":
    main()

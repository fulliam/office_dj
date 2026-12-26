"""Local user data and single-instance locks for desktop installations."""

import os
import sys
from pathlib import Path


def state_directory(platform=sys.platform):
    home = Path.home()
    if platform == "darwin":
        return home / "Library" / "Application Support" / "DJ-kuca"
    if platform == "win32":
        return Path(os.getenv("LOCALAPPDATA") or home / "AppData" / "Local") / "DJ-kuca"
    return Path(os.getenv("XDG_DATA_HOME") or home / ".local" / "share") / "DJ-kuca"


def lock_file(file):
    """Hold a non-blocking exclusive lock until the open file is closed."""
    if os.name == "nt":
        import msvcrt

        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise BlockingIOError from exc
    else:
        import fcntl

        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)

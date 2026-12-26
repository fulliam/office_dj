"""Install the pinned native Electron in a per-user cache shared by Lite copies."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

VERSION = "45.8.2"
# electron@45.8.2/checksums.json, distributed with the npm package.
DIGESTS = {
    "darwin-arm64": "4b70082b29acbb746d1a0d4f20290ca7f988f2c07a29a2082b2b3b88bac79b1e",
    "darwin-x64": "5f24b6b10fdc4c40ca1ff4927cc4f7f29a3743f63230a4970d10c282f5b8ab2f",
    "linux-arm64": "95495383472fad0dd0ad369db46ec53b59ec74b47ce44efc3f67011b8b31eecc",
    "linux-x64": "fac4e412c83c71d4fe78c098aba46486db84e76e7511bce28dfe914ee2c737a3",
    "win32-arm64": "5d12016a128e277d8f765daccd6102ceae349f526b6f77879fb7b75fe8a55e94",
    "win32-x64": "995589212d0daceb6e37e828dcc565765c343aba9bf2b7acbc4f912c8b1be3b3",
}
EXECUTABLES = {
    "darwin": "Electron.app/Contents/MacOS/Electron",
    "win32": "electron.exe",
    "linux": "electron",
}


def target(system, machine):
    machine = machine.lower()
    aliases = {"x86_64": "x64", "amd64": "x64", "aarch64": "arm64"}
    name = f"{system}-{aliases.get(machine, machine)}"
    if name not in DIGESTS:
        raise SystemExit(f"Нет сборки Electron для {name}. Поддерживаются x64 и ARM64.")
    return name


def native_target():
    machine = platform.machine()
    if sys.platform == "darwin" and machine == "x86_64":
        # Detect a Python interpreter translated by Rosetta.
        translated = subprocess.run(
            ["/usr/sbin/sysctl", "-in", "sysctl.proc_translated"], capture_output=True
        )
        if translated.stdout.strip() == b"1":
            machine = "arm64"
    return target(sys.platform, machine)


def cache_dir():
    home = Path.home()
    if sys.platform == "darwin":
        base = home / "Library" / "Caches"
    elif sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA") or home / "AppData" / "Local") / "Cache"
    else:
        base = Path(os.getenv("XDG_CACHE_HOME") or home / ".cache")
    return base / "DJ-kuca"


def unpack(archive, destination, name):
    with archive.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != DIGESTS[name]:
            raise SystemExit(f"Неверная контрольная сумма {archive.name}. Установка отменена.")
    if name.startswith("darwin-"):
        # Apple's ditto preserves the links and permissions in the .app bundle.
        subprocess.run(["/usr/bin/ditto", "-x", "-k", archive, destination], check=True)
        return
    with zipfile.ZipFile(archive) as bundle:
        for entry in bundle.infolist():
            path = Path(bundle.extract(entry, destination))
            if name.startswith("linux-") and entry.external_attr >> 16 & 0o111:
                path.chmod(0o755)


def install_electron(root):
    name = native_target()
    custom = os.getenv("DJ_ELECTRON")
    if custom:
        binary = Path(custom).expanduser().resolve()
        if not binary.is_file():
            raise SystemExit("Проверьте путь DJ_ELECTRON.")
        return binary
    # Prefer the full local installation if it matches this machine and version.
    local = root / ".runtime" / f"electron-{VERSION}-{name}"
    installed = local / EXECUTABLES[sys.platform]
    if (
        installed.is_file()
        and (local / "version").is_file()
        and (local / "version").read_text().strip().lstrip("v") == VERSION
    ):
        return installed.resolve()
    cache = cache_dir()
    folder = cache / f"electron-{VERSION}-{name}"
    binary = folder / EXECUTABLES[sys.platform]
    if binary.is_file() and (folder / ".ready").is_file():
        return binary
    if folder.exists():
        raise SystemExit(f"Повреждён кэш. Переместите папку {folder} и повторите установку.")
    cache.mkdir(mode=0o700, parents=True, exist_ok=True)
    filename = f"electron-v{VERSION}-{name}.zip"
    archive = root / "vendor" / filename
    with tempfile.TemporaryDirectory(dir=cache) as temporary:
        work = Path(temporary)
        if not archive.is_file():
            print(f"Загрузка Electron {VERSION} для {name}…", flush=True)
            url = f"https://github.com/electron/electron/releases/download/v{VERSION}/{filename}"
            try:
                with (
                    urllib.request.urlopen(url, timeout=60) as response,
                    (work / filename).open("wb") as output,
                ):
                    shutil.copyfileobj(response, output)
            except OSError as exc:
                raise SystemExit(
                    f"Не удалось загрузить Electron ({exc}). Повторите запуск или положите {filename} в vendor/."
                ) from None
            archive = work / filename
        print("Проверка и установка Electron…", flush=True)
        stage = work / "unpacked"
        unpack(archive, stage, name)
        if not os.access(stage / EXECUTABLES[sys.platform], os.X_OK):
            raise SystemExit("В архиве не найден исполняемый файл Electron.")
        (stage / ".ready").touch()
        try:
            stage.rename(folder)
        except OSError:
            if not binary.is_file() or not (folder / ".ready").is_file():
                raise
    return binary

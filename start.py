"""Prepare and start Office DJ from a source checkout or a native Lite bundle."""

from __future__ import annotations

import argparse
import base64
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import venv
from pathlib import Path

from scripts.runtime import install_electron, native_target

ROOT = Path(__file__).resolve().parent
PLAYER = ROOT / "player"
MODULES = PLAYER / "node_modules"
INTEGRATION = ROOT / "integrations" / "ourmessanger"
PORTABLE = ROOT / "vendor" / "python"
SDK_NAME = "ourmessanger-bot-sdk-0.1.0.tgz"


def python_path(root, system=sys.platform):
    return root / ".venv" / ("Scripts/python.exe" if system == "win32" else "bin/python")


def install_python():
    if Path(sys.executable).resolve().is_relative_to(PORTABLE.resolve()):
        return Path(sys.executable)
    python = python_path(ROOT)
    if not python.is_file():
        print("Подготовка окружения Python…")
        try:
            venv.EnvBuilder(with_pip=True).create(ROOT / ".venv")
        except (OSError, subprocess.CalledProcessError) as exc:
            raise SystemExit(
                "Не удалось создать .venv. Проверьте модуль venv для вашей версии Python и права на папку."
            ) from exc
    marker = ROOT / ".venv" / "requirements.txt"
    source = ROOT / "requirements.txt"
    if (
        not marker.exists()
        or marker.read_bytes() != source.read_bytes()
        or subprocess.run(
            [python, "-c", "import telegram, dotenv"], stderr=subprocess.DEVNULL
        ).returncode
    ):
        wheels = ROOT / "vendor" / "wheels"
        extra = ["--no-index", "--find-links", wheels] if wheels.is_dir() else []
        subprocess.run(
            [python, "-m", "pip", "install", "--disable-pip-version-check", *extra, "-r", source],
            check=True,
        )
        shutil.copyfile(source, marker)
    return python


def install_player():
    lock = PLAYER / "package-lock.json"
    installed = MODULES / ".office-dj-lock"
    files = ["@ghostery/adblocker/package.json", "hls.js/dist/hls.min.js"]
    if (
        not installed.is_file()
        or lock.read_bytes() != installed.read_bytes()
        or any(not (MODULES / path).is_file() for path in files)
    ):
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            raise SystemExit(
                "Для установки из исходников нужен Node.js с npm. В Lite зависимости уже есть."
            )
        print("Установка зависимостей плеера…")
        subprocess.run(
            [npm, "ci", "--ignore-scripts", "--no-audit", "--no-fund"], cwd=PLAYER, check=True
        )
        shutil.copyfile(lock, installed)


def prepare_filter():
    path = PLAYER / "filter" / "easylist.txt"
    if path.is_file():
        return
    try:
        with urllib.request.urlopen(
            "https://easylist.to/easylist/easylist.txt", timeout=10
        ) as response:
            rules = response.read(12_000_001)
        if rules.startswith(b"[Adblock") and len(rules) <= 12_000_000:
            path.write_bytes(rules)
            return
    except OSError:
        pass
    print("EasyList недоступен. Использую встроенные правила.")


def install_messenger():
    # The unpublished SDK has zero dependencies. Lite can install it offline without npm.
    dest = INTEGRATION / "node_modules" / "@ourmessanger" / "bot-sdk"
    archive = INTEGRATION / SDK_NAME
    if (dest / "dist/index.js").is_file() or not archive.is_file():
        return
    with archive.open("rb") as file:
        digest = base64.b64encode(hashlib.file_digest(file, "sha512").digest()).decode()
    lock = (INTEGRATION / "pnpm-lock.yaml").read_text(encoding="utf-8")
    if f"integrity: sha512-{digest}," not in lock:
        raise ValueError("Контрольная сумма SDK не соответствует pnpm-lock.yaml.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp, tarfile.open(archive) as package:
        stage = Path(tmp) / "sdk"
        for name in ("package.json", "dist/index.js"):
            file = package.getmember("package/" + name)
            if not file.isfile():
                raise ValueError("Некорректный архив SDK.")
            output = stage / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(package.extractfile(file).read())
        stage.rename(dest)


def arguments(args):
    parser = argparse.ArgumentParser(description="Запуск Office DJ")
    modes = parser.add_mutually_exclusive_group()
    for flag, description in [
        ("check", "Установить зависимости и проверить запуск без открытия окна"),
        ("player-only", "Запустить плеер без ботов"),
        ("no-telegram", "Запустить плеер только с OurMessanger"),
        ("telegram-only", "Запустить плеер только с Telegram"),
        ("both", "Запустить плеер с обоими ботами"),
        ("check-ourmessanger", "Проверить бота и группу без отправки сообщений"),
        ("ourmessanger-only", "Подключить OurMessanger к уже работающему плееру"),
    ]:
        modes.add_argument("--" + flag, action="store_true", help=description)
    parser.add_argument("--auto-proxy", action="store_true", help="Автоматически выбрать прокси")
    return parser.parse_args(args)


def main(args):
    flags = arguments(args)
    if sys.version_info < (3, 12) or sqlite3.sqlite_version_info < (3, 37):
        raise SystemExit("Нужны Python 3.12+ и SQLite 3.37+.")
    os.umask(0o077)
    os.environ.update(PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONUNBUFFERED="1")
    for key in ["PYTHONHOME", "PYTHONPATH", "ELECTRON_RUN_AS_NODE"]:
        os.environ.pop(key, None)
    print(f"Office DJ · {native_target()}", flush=True)
    python = install_python()
    connector = flags.check_ourmessanger or flags.ourmessanger_only
    if not flags.player_only:
        try:
            install_messenger()
        except (KeyError, OSError, ValueError, tarfile.TarError) as exc:
            if connector:
                raise SystemExit(f"Ошибка установки OurMessanger: {exc}") from None
            print(f"OurMessanger недоступен: {exc}")
    if connector:
        if not shutil.which("node"):
            os.environ["DJ_SDK_ELECTRON"] = str(install_electron(ROOT))
        mode = ["--check"] if flags.check_ourmessanger else []
        return subprocess.call([python, ROOT / "app" / "ourmessanger.py", *mode], cwd=ROOT)
    install_player()
    electron = install_electron(ROOT)
    prepare_filter()
    if flags.check:
        subprocess.run(
            [python, "-c", "import launch,bot,queue_bridge"], cwd=ROOT / "app", check=True
        )
        subprocess.run(
            [
                electron,
                "-e",
                "require('@ghostery/adblocker'); console.log('Electron',process.versions.electron,process.arch)",
            ],
            env=dict(os.environ, ELECTRON_RUN_AS_NODE="1"),
            cwd=PLAYER,
            check=True,
            timeout=35,
        )
        print("Проверка завершена. Плеер и боты не запускались.")
        return 0
    return subprocess.call(
        [python, "-u", "-X", "faulthandler", ROOT / "app" / "launch.py", electron, *args], cwd=ROOT
    )


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except subprocess.TimeoutExpired:
        raise SystemExit(
            "Electron не отвечает. Проверьте разрешение ОС на запуск приложения."
        ) from None
    except subprocess.CalledProcessError as error:
        raise SystemExit(
            f"Сбой на этапе {Path(error.cmd[0]).name} (код {error.returncode}). Проверьте сообщения выше."
        ) from None
    except OSError as error:
        raise SystemExit(f"Ошибка установки или запуска: {error}") from None
    except KeyboardInterrupt:
        raise SystemExit(130) from None

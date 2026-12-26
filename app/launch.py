"""Start the player, wait for its first queue read, then start configured messengers."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from dotenv import dotenv_values, load_dotenv, set_key

import ourmessanger
from config import ROOT, STATE, database_path, load_local_settings
from connections import Connections, initial_mode, stop
from database import Database
from platform_utils import lock_file


def import_previous():
    """Copy the old settings and a consistent queue snapshot on first launch."""
    if (STATE / ".env").exists():
        return
    old = Path.home() / "Desktop" / "DJ_kuca_source"
    settings = old / ".env"
    if not settings.is_file():
        return
    with open(old / ".dj.lock", "a") as old_lock:
        try:
            lock_file(old_lock)
        except BlockingIOError:
            raise SystemExit("Закройте старый плеер DJ kuca и повторите запуск.") from None
        previous_db = old / (dotenv_values(settings).get("DB_PATH") or "data/bot.sqlite3")
        new_db = STATE / "data" / "bot.sqlite3"
        if previous_db.is_file() and not new_db.exists():
            new_db.parent.mkdir(parents=True, exist_ok=True)
            temp_db = new_db.with_suffix(".partial")
            with (
                closing(sqlite3.connect(previous_db)) as source,
                closing(sqlite3.connect(temp_db)) as dest,
            ):
                source.backup(dest)
            os.replace(temp_db, new_db)
            log("Скопирована очередь предыдущей установки.")
        temp_env = STATE / ".env.partial"
        temp_env.write_bytes(settings.read_bytes())
        set_key(str(temp_env), "DB_PATH", "data/bot.sqlite3")
        os.replace(temp_env, STATE / ".env")
        log("Настройки скопированы из DJ_kuca_source.")


def prepare_database():
    db = Database(database_path())
    if db.path.exists():
        with closing(db.connect()) as conn:
            if "video_id" in {r["name"] for r in conn.execute("PRAGMA table_info(queue)")}:
                backup = db.path.with_name(db.path.name + f".{time.time_ns()}.bak")
                with closing(sqlite3.connect(backup)) as dest:
                    conn.backup(dest)
                print("Копия прежней базы:", backup)
    db.initialize()


def log(message):
    print(time.strftime("[%H:%M:%S]"), "[Запуск]", message, flush=True)


def launch():
    if source := load_local_settings():
        log(f"Настройки загружены из {source}")
    load_dotenv(STATE / ".env")
    preference = STATE / "connections"
    mode = initial_mode(
        sys.argv[2:], preference, ourmessanger.enabled(), bool(os.getenv("TELEGRAM_BOT_TOKEN"))
    )
    if "--auto-proxy" in sys.argv[2:]:
        os.environ["PLAYER_PROXY"] = "auto"
    log(f"Python {sys.version.split()[0]}, SQLite {sqlite3.sqlite_version}. Проверка базы…")
    prepare_database()
    log(
        "Очередь готова. Прокси плеера: "
        + (
            "автопроверка 127.0.0.1:10808"
            if os.getenv("PLAYER_PROXY", "") in ("", "auto")
            else "задан"
        )
    )
    env = os.environ.copy()
    for key in (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_PROXY",
        "ELECTRON_RUN_AS_NODE",
        "OURMESSANGER_BOT_TOKEN",
    ):
        env.pop(key, None)
    env["DJ_PYTHON"] = sys.executable
    player = None
    with tempfile.TemporaryDirectory(prefix="dj-kuca-") as tmp:
        connections = Connections(Path(tmp), mode, preference, sys.argv[1])
        try:
            ready = Path(tmp) / "ready"
            env["DJ_READY_FILE"] = str(ready)
            env["DJ_BOT_STATUS"] = str(connections.paths["telegram"])
            env["DJ_OM_STATUS"] = str(connections.paths["ourmessanger"])
            env["DJ_MODE_FILE"] = str(connections.request)
            log("Открываю окно Electron…")
            player = subprocess.Popen([sys.argv[1], str(ROOT.parent / "player")], env=env)
            log(f"Процесс Electron PID {player.pid}. Жду загрузки окна и очереди.")
            deadline = time.monotonic() + 35
            while not ready.exists():
                if player.poll() is not None:
                    raise SystemExit(
                        f"Electron завершился до открытия плеера. Код {player.returncode}. См. строки выше."
                    )
                if time.monotonic() >= deadline:
                    raise SystemExit(
                        "За 35 секунд окно и очередь не подтвердили готовность. См. последнюю запись Electron."
                    )
                time.sleep(0.2)
            log("Окно плеера загружено, очередь прочитана.")
            while player.poll() is None:
                connections.sync()
                time.sleep(0.4)
            log(f"Окно закрыто. Код Electron {player.returncode}.")
            raise SystemExit(player.returncode)
        except KeyboardInterrupt:
            log("Остановка по Ctrl+C.")
        finally:
            connections.close()
            if player:
                stop(player)


if __name__ == "__main__":
    os.chdir(ROOT)
    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(STATE / ".dj.lock", "a") as lock:
        try:
            lock_file(lock)
        except BlockingIOError:
            raise SystemExit(
                "DJ kuca уже запущен. Закройте прежний процесс через Ctrl+C в его Терминале."
            ) from None
        import_previous()
        launch()

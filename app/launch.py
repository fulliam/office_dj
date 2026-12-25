"""Start the player, wait for its first queue read, then start Telegram."""

import fcntl
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from getpass import getpass
from pathlib import Path

from dotenv import dotenv_values, load_dotenv, set_key

from config import ROOT, STATE, Settings, database_path
from database import Database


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
            fcntl.flock(old_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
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


def bot_status(message):
    file = Path(os.environ["DJ_BOT_STATUS"])
    file.write_text(message, encoding="utf-8")


def load_local_settings():
    keys = ("TELEGRAM_BOT_TOKEN", "ALLOWED_CHAT_ID", "ADMIN_USER_IDS")
    for directory in (ROOT.parent, ROOT):
        for name in (".env", ".env.txt", "env", "env.txt"):
            path = directory / name
            if not path.is_file():
                continue
            values = dotenv_values(path, encoding="utf-8-sig")
            # Only import application settings. Keep the queue in its existing location.
            allowed = set(keys) | {
                "PLAYER_PROXY",
                "TELEGRAM_PROXY",
                "STREAM_HOSTS",
                "PLAYER_ADBLOCK",
            }
            allowed.update(field.name.upper() for field in Settings.limit_fields())
            for key in allowed:
                if (values.get(key) or "").strip():
                    os.environ[key] = values[key].strip()
            log(f"Настройки загружены из {path}")
            return


def configure():
    path = STATE / ".env"
    if not path.exists():
        path.touch(mode=0o600)
    load_dotenv(path)
    for key, prompt in (
        ("TELEGRAM_BOT_TOKEN", "Токен Telegram-бота"),
        ("ALLOWED_CHAT_ID", "ID группы (отрицательное число)"),
        ("ADMIN_USER_IDS", "ID администраторов через запятую"),
    ):
        if not os.getenv(key, "").strip():
            bot_status("Telegram · введите в Терминале: " + prompt.lower())
            read = getpass if key == "TELEGRAM_BOT_TOKEN" else input
            value = read(prompt + ": ").strip()
            if not value:
                raise SystemExit("Настройка прервана.")
            os.environ[key] = value
            set_key(str(path), key, value)
    try:
        Settings.from_env()
    except (KeyError, ValueError):
        raise SystemExit("Проверьте ID группы, администраторов и лимиты в .env.") from None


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
    standalone = "--player-only" in sys.argv[2:]
    load_local_settings()
    load_dotenv(STATE / ".env")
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
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_PROXY", "ELECTRON_RUN_AS_NODE"):
        env.pop(key, None)
    env["DJ_PYTHON"] = sys.executable
    children = []
    try:
        with tempfile.TemporaryDirectory(prefix="dj-kuca-") as tmp:
            ready = Path(tmp) / "ready"
            env["DJ_READY_FILE"] = str(ready)
            os.environ["DJ_BOT_STATUS"] = env["DJ_BOT_STATUS"] = str(Path(tmp) / "telegram")
            bot_status("Telegram · отключён" if standalone else "Telegram · проверка настроек")
            log("Открываю окно Electron…")
            player = subprocess.Popen([sys.argv[1], str(ROOT.parent / "player")], env=env)
            children.append(player)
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
            bot = None
            if not standalone:
                log("Проверяю настройки Telegram. Если появится запрос токена, ввод скрыт.")
                try:
                    configure()
                except (SystemExit, EOFError) as exc:
                    bot_status("Telegram · настройка не завершена. Проверьте Терминал.")
                    log(f"Бот не настроен ({exc}). Плеер продолжает работу.")
                else:
                    if player.poll() is None:
                        bot_status("Telegram · подключение…")
                        bot = subprocess.Popen([sys.executable, "-u", "bot.py"])
                        children.append(bot)
                        log(f"Процесс бота PID {bot.pid}. Ожидается ответ Telegram.")
            else:
                log("Режим плеера без Telegram.")
            while player.poll() is None:
                if bot is not None and bot.poll() is not None:
                    if bot.returncode != 1:
                        bot_status("Telegram · процесс остановлен. Проверьте Терминал.")
                    log(f"Бот остановился, код {bot.returncode}. Плеер остаётся открытым.")
                    bot = None
                time.sleep(0.5)
            log(f"Окно закрыто. Код Electron {player.returncode}.")
            raise SystemExit(player.returncode)
    except KeyboardInterrupt:
        log("Остановка по Ctrl+C.")
    finally:
        for child in children:
            if child.poll() is None:
                child.terminate()
        for child in children:
            try:
                child.wait(timeout=8)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


if __name__ == "__main__":
    os.chdir(ROOT)
    os.umask(0o077)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(STATE / ".dj.lock", "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit(
                "DJ kuca уже запущен. Закройте прежний процесс через Ctrl+C в его Терминале."
            ) from None
        import_previous()
        launch()

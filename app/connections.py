"""Change messenger processes independently of the player and queue."""

import os
import subprocess
import sys
from pathlib import Path

MODES = {
    "both": ("ourmessanger", "telegram"),
    "telegram": ("telegram",),
    "ourmessanger": ("ourmessanger",),
    "off": (),
}
FLAGS = {
    "--telegram-only": "telegram",
    "--no-telegram": "ourmessanger",
    "--both": "both",
    "--player-only": "off",
}


def initial_mode(args, saved, has_ourmessanger, has_telegram):
    for flag, mode in FLAGS.items():
        if flag in args:
            return mode
    if saved.is_file():
        mode = saved.read_text(encoding="utf-8").strip()
        if mode in MODES:
            return mode
    if has_ourmessanger:
        return "both" if has_telegram else "ourmessanger"
    return "telegram"


def stop(process):
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=6)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


class Connections:
    def __init__(self, directory: Path, mode, preference, electron):
        self.paths = {name: directory / name for name in MODES["both"]}
        self.preference = preference
        self.request = directory / "mode"
        self.request.write_text(mode, encoding="utf-8")
        self.electron = electron
        self.running = {}
        self.mode = None
        for name in self.paths:
            self.status(name, "подключение…" if name in MODES[mode] else "отключён")

    def status(self, name, message):
        prefix = "Telegram · " if name == "telegram" else ""
        self.paths[name].write_text(prefix + message, encoding="utf-8")

    def start(self, name):
        env = os.environ.copy()
        if name == "telegram":
            env.pop("OURMESSANGER_BOT_TOKEN", None)
            env["DJ_BOT_STATUS"] = str(self.paths[name])
            script = "bot.py"
        else:
            for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_PROXY"):
                env.pop(key, None)
            env["DJ_OM_STATUS"] = str(self.paths[name])
            env["DJ_SDK_ELECTRON"] = self.electron
            script = "ourmessanger.py"
        self.status(name, "подключение…")
        try:
            self.running[name] = subprocess.Popen([sys.executable, "-u", script], env=env)
            print(f"[{name}] Запуск, PID {self.running[name].pid}")
        except OSError:
            self.status(name, "ошибка запуска")
            print(f"[{name}] Ошибка запуска процесса.")

    def sync(self):
        requested = self.request.read_text(encoding="utf-8").strip()
        if requested in MODES and self.mode != requested:
            if self.mode is not None:
                # Explicit startup flags are temporary. Persist only choices made in the UI.
                self.preference.write_text(requested, encoding="utf-8")
            self.mode = requested
            active = MODES[requested]
            for name in self.paths:
                if name not in active:
                    if name in self.running:
                        stop(self.running.pop(name))
                    self.status(name, "отключён")
            for name in active:
                if name not in self.running:
                    self.start(name)
        for name, child in list(self.running.items()):
            if child.poll() is None:
                continue
            print(f"[{name}] Процесс остановлен, код {child.returncode}.")
            message = self.paths[name].read_text(encoding="utf-8")
            if (
                "подключение…" in message
                or "Подключено" in message
                or "получаю сообщения" in message
            ):
                self.status(name, "остановлен · см. журнал")
            del self.running[name]

    def close(self):
        for child in self.running.values():
            stop(child)
        self.running.clear()

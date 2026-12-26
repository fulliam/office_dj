"""Optional OurMessanger adapter. The Node SDK only sees its own credentials."""

import json
import os
import shutil
import subprocess
import sys
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

from dotenv import dotenv_values, load_dotenv

from commands import button_request, expand_links, parse_action
from config import ROOT, STATE, OurSettings, database_path, load_local_settings
from database import Database
from panel import controls, current_track
from platform_utils import lock_file
from service import Request, Service

SDK_DIR = ROOT.parent / "integrations" / "ourmessanger"
CONFIG = SDK_DIR / ".env"


def enabled():
    return CONFIG.is_file() or bool(os.getenv("OURMESSANGER_BOT_TOKEN"))


def status(text):
    path = os.getenv("DJ_OM_STATUS")
    if path:
        Path(path).write_text(text, encoding="utf-8")
    print(f"[OurMessanger] {text}", flush=True)


def options():
    values = dotenv_values(CONFIG, interpolate=False) if CONFIG.exists() else {}

    def get(key):
        return (os.getenv(key) or values.get(key) or "").strip()

    chat = get("OURMESSANGER_CHAT_ID")
    token = get("OURMESSANGER_BOT_TOKEN")
    url = get("OURMESSANGER_API_URL")
    if not chat or not token or not url.startswith("https://"):
        status("Укажите HTTPS-адрес, ID группы и токен")
        raise SystemExit(1)
    admins = frozenset(x.strip() for x in get("OURMESSANGER_ADMIN_IDS").split(",") if x.strip())
    settings = OurSettings(chat, admins, **OurSettings.limits_from_env())
    return settings, {"baseUrl": url, "chatId": chat, "token": token}


class Bridge:
    def __init__(self, service):
        self.service = service
        self.chat = service.settings.allowed_chat_id

    def on_event(self, event):
        if event.get("chat") != self.chat:
            return None
        sender = event["user"]
        event_id = event["event"]
        if "button" in event:
            request = button_request(event_id, self.chat, sender, event["button"])
            if not request:
                return None
        else:
            text = event["text"]
            if len(text) > self.service.settings.max_message_length:
                return None
            links = [
                SimpleNamespace(**e)
                for e in event.get("entities", [])
                if e.get("type") == "text_link" and e.get("url")
            ]
            parsed = parse_action(expand_links(text, links), event.get("username") or "")
            if not parsed:
                return None
            request = Request(event_id, self.chat, sender, *parsed)
        return asdict(self.service.handle(request))

    def dispatch(self, packet):
        match packet["op"]:
            case "event":
                return self.on_event(packet)
            case "panel":
                with closing(self.service.db.connect()) as conn:
                    conn.execute("BEGIN")
                    head = current_track(conn)
                    card = conn.execute(
                        "SELECT * FROM ourmessanger_cards WHERE chat_id=?", (self.chat,)
                    ).fetchone()
                    return {
                        "head": controls(head, self.service.settings.skip_votes) if head else None,
                        "card": dict(card) if card else None,
                    }
            case "save":
                with self.service.db.transaction() as conn:
                    conn.execute(
                        "INSERT OR REPLACE INTO ourmessanger_cards VALUES (?,?,?,?)",
                        (self.chat, packet["track"], packet["message"], packet["content"]),
                    )
            case "forget":
                with self.service.db.transaction() as conn:
                    conn.execute(
                        "DELETE FROM ourmessanger_cards WHERE chat_id=? AND message_id=?",
                        (self.chat, packet["message"]),
                    )
            case "status":
                status(packet["text"][:160])
            case _:
                raise ValueError("Unsupported operation")


def run(check=False):
    load_local_settings(shared_only=True)
    load_dotenv(STATE / ".env")
    settings, config = options()
    electron = os.getenv("DJ_SDK_ELECTRON")
    node = electron or shutil.which("node")
    if not node or not (SDK_DIR / "node_modules/@ourmessanger/bot-sdk/dist/index.js").is_file():
        status("Проверьте установку SDK и Node.js")
        raise SystemExit(1)
    if not check:
        db = Database(database_path())
        db.initialize()
        bridge = Bridge(Service(settings, db))
    # Never place either bot token in process arguments. Send configuration once over stdin.
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in {
            "HOME",
            "USERPROFILE",
            "SYSTEMROOT",
            "PATH",
            "TEMP",
            "TMP",
            "LOCALAPPDATA",
            "APPDATA",
            "LANG",
            "TMPDIR",
        }
    }
    if electron:
        env["ELECTRON_RUN_AS_NODE"] = "1"
    with subprocess.Popen(
        [node, "bot.mjs"],
        cwd=SDK_DIR,
        env=env,
        text=True,
        encoding="utf-8",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        bufsize=1,
    ) as child:
        try:
            print(json.dumps({**config, "check": check}), file=child.stdin, flush=True)
            for line in child.stdout:
                packet = {}
                try:
                    packet = json.loads(line)
                    if check:
                        if packet["op"] != "status":
                            raise ValueError("Check mode")
                        status(packet["text"])
                        result = None
                    else:
                        result = bridge.dispatch(packet)
                    reply = {"id": packet["id"], "data": result}
                except Exception as exc:
                    print("[OurMessanger] Ошибка обработки:", type(exc).__name__, file=sys.stderr)
                    reply = {"id": packet.get("id"), "error": True}
                print(json.dumps(reply), file=child.stdin, flush=True)
            return child.wait()
        finally:
            if child.poll() is None:
                child.terminate()


def main():
    os.umask(0o077)
    if "--check" in sys.argv:
        return run(True)
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(STATE / ".ourmessanger.lock", "a+b") as lock:
        try:
            lock_file(lock)
        except BlockingIOError:
            status("Уже запущен отдельно")
            raise SystemExit(1) from None
        return run()


if __name__ == "__main__":
    raise SystemExit(main())

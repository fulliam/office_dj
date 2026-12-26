import asyncio
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from bot import MENU, parse_action, sync_menu
from config import OurSettings, Settings
from connections import Connections, initial_mode
from database import Database
from ourmessanger import Bridge
from platform_utils import lock_file, state_directory
from service import Request, Service
from voting import VotePanel


class PlayerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "test.sqlite3"
        self.env = dict(
            os.environ, PYTHONUTF8="1", HOME=folder.name, DB_PATH=str(path), SKIP_VOTES="3"
        )
        self.db = Database(path)
        self.db.initialize()
        self.service = Service(Settings("test", -100, frozenset({1}), path), self.db)
        self.panel = VotePanel(self.service)
        self.other = Bridge(Service(OurSettings("group", frozenset({"admin"})), self.db))
        self.n = itertools.count(1)
        self.do(2, "add", "https://youtu.be/example0001 https://youtu.be/example0002")

    def do(self, user, action, arg="", target=None):
        return self.service.handle(Request(next(self.n), -100, user, action, arg, target))

    def bridge(self, *args):
        return json.loads(
            subprocess.check_output(
                [sys.executable, "-B", ROOT / "app/queue_bridge.py", *map(str, args)],
                env=self.env,
            )
        )

    def test_queue_ownership_and_duplicate_links(self):
        again = self.do(3, "add", "https://www.youtube.com/watch?v=example0001")
        self.assertIn("Уже в очереди #1", again.text)
        self.assertEqual(self.do(3, "remove", "2").code, "forbidden")
        self.assertEqual(self.do(2, "remove", "#1").code, "playing")
        self.assertEqual(self.do(2, "remove", "#2").code, "ok")
        queue = self.do(2, "queue").text
        self.assertIn("Сейчас #1", queue)
        self.assertNotIn("example0002", queue)
        self.assertIn("/volume", self.do(2, "help").text)

    def test_wrong_chat_and_repeated_event(self):
        denied = Request(61, -101, 1, "next")
        self.assertEqual(self.service.handle(denied).code, "forbidden_chat")
        event = Request(61, -100, 1, "next")
        self.assertEqual(self.service.handle(event).code, "ok")
        self.assertEqual(self.service.handle(event).code, "duplicate")
        self.assertEqual(self.panel.snapshot()[1]["id"], 2)

    def test_player_cannot_advance_on_an_incomplete_track(self):
        from queue_bridge import dispatch

        with self.assertRaisesRegex(SystemExit, "Unconfirmed"):
            dispatch(self.db, "finish", "1", "[10,120]")
        self.assertEqual(self.panel.snapshot()[1]["id"], 1)
        self.assertTrue(dispatch(self.db, "finish", "1", "[119,120]"))
        self.assertEqual(self.panel.snapshot()[1]["id"], 2)

    def test_volume_persists_and_authority(self):
        self.assertEqual(self.bridge("snapshot")["volume"], 75)
        self.assertEqual(self.do(3, "volume", "0").code, "forbidden")
        self.assertEqual(self.do(2, "volume", "110").code, "invalid")
        self.do(2, "volume", "97")
        self.do(2, "volume", "+10")
        self.assertEqual(self.bridge("snapshot")["volume"], 100)
        self.bridge("volume", 4)
        self.do(1, "volume", "-10")
        self.assertEqual(self.bridge("snapshot")["volume"], 0)
        self.do(1, "next")
        self.do(1, "next")
        self.assertEqual(self.do(2, "volume", "72").code, "forbidden")
        self.do(1, "volume", "72")
        self.db.initialize()
        self.assertEqual(self.bridge("snapshot")["volume"], 72)

    def test_vote_withdraw_and_stale_callback(self):
        self.do(3, "skip", target=1)
        self.do(3, "skip", target=1)
        self.do(2, "skip", target=1)
        self.assertEqual(self.bridge("snapshot")["rows"][0]["votes"], 2)
        self.do(2, "unskip", target=1)
        self.do(4, "skip", target=1)
        self.assertEqual(self.panel.snapshot()[1]["votes"], 2)
        self.do(5, "skip", target=1)
        for action in ("volume", "pause", "skip", "unskip"):
            self.assertEqual(
                self.do(1, action, "+10" if action == "volume" else "", 1).code, "stale"
            )
        data = self.bridge("snapshot")
        self.assertEqual(
            (data["rows"][0]["id"], data["rows"][0]["votes"], data["volume"]), (2, 0, 75)
        )

    def test_skip_and_compatibility(self):
        self.assertEqual(self.do(2, "next").code, "forbidden")
        self.panel.save(1, 39, "#1", 0)
        self.assertTrue(self.bridge("next", 1))
        self.assertFalse(self.bridge("next", 1))
        self.assertFalse(self.bridge("finish", 1, "[23,23]"))
        self.assertFalse(self.bridge("pause", 1))
        self.assertEqual(self.panel.snapshot()[0]["outcome"], "Пропущено в плеере")
        self.assertEqual(self.bridge("queue")[0]["id"], 2)
        self.assertEqual(self.do(1, "next").code, "ok")
        self.assertEqual(self.bridge("queue"), [])

    def test_pause_and_seek(self):
        self.assertTrue(self.bridge("pause", 1))
        self.do(2, "seek", "23")
        row = self.bridge("snapshot")["rows"][0]
        self.assertEqual((row["paused"], row["seek_seconds"]), (1, 23))
        self.assertTrue(self.bridge("resume", 1))
        self.do(3, "pause", target=1)
        self.assertEqual(self.bridge("snapshot")["rows"][0]["paused"], 0)

    def test_keyboard(self):
        async def check():
            client = AsyncMock()
            client.send_message.return_value = NS(message_id=11)
            await self.panel.sync(client)
            params = client.send_message.await_args.kwargs
            buttons = params["reply_markup"].inline_keyboard
            self.assertEqual(
                [b.callback_data for line in buttons for b in line],
                ["skip:1", "unskip:1", "quieter:1", "pause:1", "louder:1"],
            )
            query = NS(
                message=NS(chat=NS(id=-100)),
                from_user=NS(is_bot=False, id=2),
                data="quieter:1",
                answer=AsyncMock(),
            )
            await self.panel.vote(NS(callback_query=query, update_id=next(self.n)), None)
            self.assertIn("65%", query.answer.await_args.args[0])
            await self.panel.sync(client)
            self.assertIn("65%", client.edit_message_text.await_args.kwargs["text"])
            self.do(2, "pause", target=1)
            await self.panel.sync(client)
            self.assertEqual(
                client.edit_message_text.await_args.kwargs["reply_markup"]
                .inline_keyboard[1][1]
                .callback_data,
                "resume:1",
            )
            self.do(1, "next")
            await self.panel.sync(client)
            self.assertIsNone(client.edit_message_text.await_args.kwargs["reply_markup"])

        asyncio.run(check())

    def our(self, user, text="", **changes):
        event = {
            "op": "event",
            "chat": "group",
            "event": str(next(self.n)),
            "user": user,
            "text": text,
            "username": "dj",
        }
        return self.other.dispatch({**event, **changes})

    def test_both_messengers_share_track_and_votes(self):
        self.assertIsNone(self.our("2", "/next", chat="wrong"))
        self.assertIsNone(self.our("2", "/volume@elsewhere 54"))
        self.assertEqual(self.our("2", "/volume 45")["code"], "forbidden")
        self.assertEqual(self.our("1", "/next")["code"], "forbidden")
        self.do(2, "skip")
        self.our("2", button="skip:1", event="1")
        self.assertEqual(self.our("2", button="skip:1", event="1")["code"], "duplicate")
        self.assertEqual(self.panel.snapshot()[1]["votes"], 2)
        self.our("2", button="unskip:1")
        self.assertEqual(self.panel.snapshot()[1]["votes"], 1)
        self.our("2", "/skip")
        self.our("another", button="skip:1")
        self.assertEqual(self.panel.snapshot()[1]["id"], 2)
        self.assertEqual(self.our("admin", button="louder:1")["code"], "stale")
        self.assertEqual(self.our("admin", button="quieter:2")["code"], "ok")
        self.assertEqual(self.bridge("snapshot")["volume"], 65)

    def test_ourmessanger_ownership_and_hidden_urls(self):
        self.our(
            "2",
            "🎵 play",
            entities=[
                dict(type="text_link", url="https://youtu.be/example0003", offset=3, length=4)
            ],
        )
        self.assertEqual(self.do(2, "remove", "3").code, "forbidden")
        self.assertEqual(self.our("x", "/remove 3")["code"], "forbidden")
        self.assertEqual(self.our("admin", "/next")["code"], "ok")
        self.do(1, "next")
        self.assertEqual(self.our("2", "/volume 18")["code"], "ok")
        self.assertEqual(self.bridge("snapshot")["volume"], 18)

    def test_ourmessanger_panel_survives_restart(self):
        head = self.other.dispatch({"op": "panel"})["head"]
        self.assertEqual(head["buttons"][0][0][1], "skip:1")
        self.other.dispatch({"op": "save", "track": 1, "message": "m", "content": "before"})
        self.db.initialize()
        self.assertEqual(self.other.dispatch({"op": "panel"})["card"]["message_id"], "m")
        self.other.dispatch({"op": "forget", "message": "m"})
        self.assertIsNone(self.other.dispatch({"op": "panel"})["card"])

    def test_native_directories_and_single_instance(self):
        folder = self.db.path.parent
        with patch.dict(os.environ, LOCALAPPDATA=str(folder), XDG_DATA_HOME=str(folder)):
            for system in ("linux", "win32"):
                self.assertEqual(state_directory(system), folder / "DJ-kuca")
        self.assertEqual(
            state_directory("darwin"), Path.home() / "Library/Application Support/DJ-kuca"
        )
        with (folder / "lock").open("a+b") as first, (folder / "lock").open("a+b") as second:
            lock_file(first)
            with self.assertRaises(BlockingIOError):
                lock_file(second)
            first.close()
            lock_file(second)

    def test_switch_messengers_without_restarting_player(self):
        folder = self.db.path.parent
        saved = folder / "preference"
        self.assertEqual(initial_mode([], saved, True, True), "both")
        self.assertEqual(initial_mode([], saved, True, False), "ourmessanger")
        self.assertEqual(initial_mode([], saved, False, False), "telegram")

        def start(*args, **kwargs):
            return NS(pid=1, poll=lambda: None, terminate=lambda: None, wait=lambda **k: None)

        with patch("connections.subprocess.Popen", side_effect=start) as create:
            manager = Connections(folder, "both", saved, "electron")
            manager.sync()
            self.assertEqual(set(manager.running), {"telegram", "ourmessanger"})
            self.assertFalse(saved.exists())
            original = manager.running["ourmessanger"]
            manager.request.write_text("ourmessanger")
            manager.sync()
            self.assertEqual(manager.running, {"ourmessanger": original})
            self.assertEqual(initial_mode([], saved, True, True), "ourmessanger")
            self.assertEqual(initial_mode(["--telegram-only"], saved, True, True), "telegram")
            self.assertEqual(initial_mode(["--both"], saved, True, False), "both")
            manager.request.write_text("off")
            manager.sync()
            self.assertFalse(manager.running)
            self.assertEqual(create.call_count, 2)
            manager.close()
        self.assertEqual(self.panel.snapshot()[1]["id"], 1)

    def test_menu(self):
        client = AsyncMock()
        client.get_my_commands.return_value = ["balance"]
        asyncio.run(sync_menu(client, -100))
        client.set_my_commands.assert_awaited_once_with(MENU)
        self.assertTrue(client.delete_my_commands.await_count)
        self.assertEqual([x.command for x in MENU], ["queue", "skip", "volume", "help"])
        admin = AsyncMock()
        admin.get_my_commands.return_value = MENU
        asyncio.run(sync_menu(admin, -100, {1}))
        self.assertIn("next", [x.command for x in admin.set_my_commands.await_args.args[0]])
        self.assertIsNone(parse_action("/balance", "dj"))
        self.assertEqual(parse_action("/volume", "dj"), ("volume", ""))
        self.assertEqual(parse_action("/volume@dj 0", "dj"), ("volume", "0"))
        self.assertIsNone(parse_action("/volume@other 60", "dj"))


if __name__ == "__main__":
    unittest.main()

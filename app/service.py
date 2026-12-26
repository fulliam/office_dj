"""Validate requests and apply each queue command in one SQLite transaction."""

import re
import time
from dataclasses import dataclass, replace

from config import OurSettings
from playback import advance, pause, volume
from urls import InvalidVideoURL, canonical_url, parse_source


@dataclass(frozen=True, slots=True)
class Request:
    update_id: int | str
    chat_id: int | str
    user_id: int | str
    action: str
    argument: str = ""
    target: int | None = None


@dataclass(frozen=True, slots=True)
class Result:
    code: str
    text: str = ""


class Service:
    ACTIONS = frozenset(
        {
            "help",
            "queue",
            "add",
            "skip",
            "unskip",
            "next",
            "volume",
            "remove",
            "pause",
            "resume",
            "seek",
            "invalid",
        }
    )

    def __init__(self, settings, database):
        self.settings = settings
        self.db = database

    def handle(self, request: Request) -> Result:
        settings = self.settings
        if request.chat_id != settings.allowed_chat_id:
            return Result("forbidden_chat")
        external = isinstance(settings, OurSettings)
        if external:
            ids = (request.user_id, request.update_id)
            if any(not isinstance(x, str) or not x.strip() or len(x) > 256 for x in ids):
                return Result("invalid")
        else:
            if not isinstance(request.user_id, int) or not 0 < request.user_id < 2**53:
                return Result("forbidden_user")
            if not isinstance(request.update_id, int) or not 0 <= request.update_id < 2**63:
                return Result("invalid")
        if request.action not in self.ACTIONS:
            return Result("invalid")
        if len(request.argument) > settings.max_message_length:
            return Result("too_long", "Слишком длинное сообщение.")
        admin = request.user_id in settings.admin_user_ids
        with self.db.transaction() as conn:
            if external:
                # Telegram users/events are positive/nonnegative, group IDs are negative.
                # Use the other half of each integer space without truncating UUIDs.
                request = replace(
                    request,
                    update_id=-self._external_id(conn, "event", request.update_id),
                    user_id=-self._external_id(conn, "user", request.user_id),
                    chat_id=self._external_id(conn, "group", request.chat_id),
                )
            now = time.time_ns() // 1000000
            if not conn.execute(
                "INSERT INTO processed_updates VALUES (?,?) ON CONFLICT DO NOTHING",
                (request.update_id, now),
            ).rowcount:
                return Result("duplicate")
            if not self._rate(
                conn, "group", request.chat_id, settings.group_rate_limit, now
            ) or not self._rate(conn, "user", request.user_id, settings.user_rate_limit, now):
                return Result("rate_limited")
            return self._dispatch(conn, request, now, admin)

    @staticmethod
    def _external_id(conn, kind, value):
        conn.execute(
            "INSERT OR IGNORE INTO ourmessanger_ids(kind, external_id) VALUES (?, ?)",
            (kind, value),
        )
        return conn.execute(
            "SELECT id FROM ourmessanger_ids WHERE kind=? AND external_id=?", (kind, value)
        ).fetchone()[0]

    def _rate(self, conn, scope, uid, limit, now):
        row = conn.execute(
            "SELECT * FROM rate_limits WHERE scope=? AND subject_id=?", (scope, uid)
        ).fetchone()
        if row is None or now - row["window_start_ms"] >= self.settings.rate_window_seconds * 1000:
            conn.execute(
                """INSERT INTO rate_limits VALUES (?,?,?,1)
                    ON CONFLICT(scope,subject_id) DO UPDATE
                    SET window_start_ms=excluded.window_start_ms, hits=1""",
                (scope, uid, now),
            )
            return True
        if now < row["window_start_ms"] or row["hits"] >= limit:
            return False
        conn.execute(
            "UPDATE rate_limits SET hits=hits+1 WHERE scope=? AND subject_id=?",
            (scope, uid),
        )
        return True

    def _dispatch(self, conn, request, now, admin):
        match request.action:
            case "help":
                return self._help()
            case "queue":
                return self._queue(conn, request)
            case "add":
                return self._add(conn, request, now)
            case "remove":
                return self._remove(conn, request, admin)
            case "invalid":
                return Result("invalid", "Некорректная команда. /help")

        row = conn.execute("SELECT * FROM queue ORDER BY id LIMIT 1").fetchone()
        if request.target is not None and (not row or row["id"] != request.target):
            return Result("stale", "Этот трек уже сменился.")
        if request.action == "volume":
            return self._volume(conn, request, row, admin)
        if not row:
            return Result("empty_queue", "Очередь пуста.")
        track_id = row["id"]
        if request.action == "next":
            if not admin:
                return Result("forbidden", "Пропустить без голосования может администратор.")
            advance(conn, track_id, "Пропущено администратором")
            return Result("ok", f"Пропущено #{track_id}.")
        if request.action in ("skip", "unskip"):
            return self._vote(conn, request, track_id, now)
        if row["owner_id"] != request.user_id and not admin:
            return Result("forbidden", "Управлять может автор заказа или администратор.")
        if request.action == "seek":
            if not re.fullmatch("[0-9]{1,6}", request.argument):
                return Result("invalid", "Укажите секунды, например /seek 90.")
            conn.execute(
                "UPDATE queue SET seek_seconds=?,revision=revision+1 WHERE id=?",
                (int(request.argument), track_id),
            )
            return Result("ok", f"Запрошена перемотка #{track_id} на {request.argument} с.")
        paused = request.action == "pause"
        pause(conn, track_id, paused)
        return Result("ok", f"Пауза #{track_id}." if paused else f"Продолжаем #{track_id}.")

    def _help(self):
        settings = self.settings
        return Result(
            "ok",
            f"""Отправьте ссылки в чат, чтобы добавить треки.
/queue — что играет и что дальше
/skip — голос за пропуск. Нужно {settings.skip_votes}. Отозвать голос можно кнопкой под треком.
/volume 60 — громкость от 0 до 100. Также можно /volume +10 или /volume -10.
/pause и /resume — пауза и продолжение
/seek 90 — перемотка на 90-ю секунду
/remove #номер — убрать свой трек из очереди

Плеером управляют автор трека и администраторы. Для администраторов доступен /next — пропуск без голосования.""",
        )

    def _queue(self, conn, request):
        settings = self.settings
        rows = conn.execute("""SELECT q.*, COUNT(v.user_id) AS votes FROM queue q
            LEFT JOIN skip_requests v ON v.queue_id=q.id GROUP BY q.id ORDER BY q.id""").fetchall()
        if not rows:
            return Result("ok", "Очередь пуста.")
        lines = []
        for i, row in enumerate(rows):
            name = canonical_url(row["source"]).split("?")[0]
            tag = " (ваше)" if row["owner_id"] == request.user_id else ""
            prefix = f"{i + 1}." if i else ("Пауза" if row["paused"] else "Сейчас")
            if row["failure"]:
                tag += f" · повтор подключения ({row['failure']})"
                if not i:
                    prefix = "Ждёт повтора"
            lines.append(f"{prefix} #{row['id']} {name[:120]}{tag}")
        lines.insert(1, f"За пропуск {rows[0]['votes']}/{settings.skip_votes}")
        return Result("ok", "\n".join(lines))

    def _add(self, conn, request, now):
        settings = self.settings
        total, mine = conn.execute(
            "SELECT count(*),count(*) FILTER(WHERE owner_id=?) FROM queue",
            (request.user_id,),
        ).fetchone()
        lines = []
        for i, url in enumerate(request.argument.split(), 1):
            try:
                source = parse_source(url)
            except InvalidVideoURL:
                lines.append(f"{i}. Ссылка не поддерживается.")
                continue
            existing = conn.execute("SELECT id FROM queue WHERE source=?", (source,)).fetchone()
            if existing:
                lines.append(f"{i}. Уже в очереди #{existing[0]}.")
            elif total >= settings.max_queue_size or mine >= settings.max_user_queue_size:
                lines.append(
                    "Очередь заполнена."
                    if total >= settings.max_queue_size
                    else "Достигнут ваш лимит заказов."
                )
                break
            else:
                track_id = conn.execute(
                    "INSERT INTO queue(source,owner_id,created_ms) VALUES (?,?,?)",
                    (source, request.user_id, now),
                ).lastrowid
                total += 1
                mine += 1
                name = canonical_url(source).split("?")[0][:120]
                lines.append(f"{i}. Добавлено #{track_id} · позиция {total} · {name}")
        return Result("ok", "\n".join(lines) or "Укажите ссылку.")

    def _remove(self, conn, request, admin):
        number = request.argument.removeprefix("#")
        if not re.fullmatch("[1-9][0-9]{0,18}", number) or int(number) >= 2**63:
            return Result("invalid_number", "Укажите номер из /queue.")
        track_id = int(number)
        row = conn.execute("SELECT owner_id FROM queue WHERE id=?", (track_id,)).fetchone()
        if not row:
            return Result("not_found", "Видео не найдено.")
        if track_id == conn.execute("SELECT MIN(id) FROM queue").fetchone()[0]:
            return Result(
                "playing",
                "Для пропуска текущего трека отправьте /skip.",
            )
        if row[0] != request.user_id and not admin:
            return Result("forbidden", "Можно удалить только свой заказ.")
        conn.execute("DELETE FROM queue WHERE id=?", (track_id,))
        conn.execute(
            "UPDATE vote_messages SET outcome='Удалено из очереди' WHERE queue_id=?",
            (track_id,),
        )
        return Result("ok", f"Удалено #{track_id}.")

    def _volume(self, conn, request, row, admin):
        current = volume(conn)
        if not request.argument:
            return Result("ok", f"Громкость · {current}%")
        if not admin and (not row or row["owner_id"] != request.user_id):
            return Result("forbidden", "Громкость меняет автор трека или администратор.")
        if (
            not re.fullmatch(r"[+-]?[0-9]{1,3}", request.argument)
            or abs(int(request.argument)) > 100
        ):
            return Result("invalid", "Укажите от 0 до 100, например /volume 60.")
        value = int(request.argument)
        if request.argument[0] in "+-":
            value += current
        return Result("ok", f"Громкость · {volume(conn, value)}%")

    def _vote(self, conn, request, track_id, now):
        settings = self.settings
        if request.argument and request.argument != str(track_id):
            return Result("stale", "Этот трек уже сменился.")
        if request.action == "unskip":
            removed = conn.execute(
                "DELETE FROM skip_requests WHERE queue_id=? AND user_id=?",
                (track_id, request.user_id),
            ).rowcount
            return Result("ok", "Голос отозван." if removed else "Вы ещё не голосовали.")
        added = conn.execute(
            "INSERT OR IGNORE INTO skip_requests VALUES (?,?,?,?)",
            (track_id, request.user_id, request.update_id, now),
        ).rowcount
        votes = conn.execute(
            "SELECT COUNT(*) FROM skip_requests WHERE queue_id=?", (track_id,)
        ).fetchone()[0]
        if votes < settings.skip_votes:
            msg = "Голос принят" if added else "Вы уже голосовали"
            return Result("ok", f"{msg}. За пропуск #{track_id} — {votes}/{settings.skip_votes}.")
        advance(conn, track_id, f"Пропущено · {votes}/{settings.skip_votes}")
        return Result("ok", f"Пропущено #{track_id}.")

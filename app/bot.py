import asyncio
import logging
import os
import traceback
from pathlib import Path

from telegram import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllGroupChats,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    BotCommandScopeChatAdministrators,
    BotCommandScopeChatMember,
    LinkPreviewOptions,
    ReplyKeyboardRemove,
    Update,
)
from telegram.error import (
    BadRequest,
    Conflict,
    Forbidden,
    InvalidToken,
    NetworkError,
    TelegramError,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    ContextTypes,
    ExtBot,
    MessageHandler,
    filters,
)
from telegram.request import HTTPXRequest

from config import Settings
from database import Database
from service import Request, Service
from urls import InvalidVideoURL, extract_candidates, parse_source
from voting import VotePanel

logger = logging.getLogger("queue_bot")
COMMANDS = Service.ACTIONS - {"invalid"}


def message_text(message):
    # Telegram offsets are UTF-16 units. Preserve the order of hidden and plain links.
    raw = message.text.encode("utf-16-le")
    for entity in sorted(message.entities, key=lambda item: item.offset, reverse=True):
        if entity.type == "text_link" and entity.url:
            start = 2 * entity.offset
            end = start + 2 * entity.length
            raw = raw[:start] + (" " + entity.url + " ").encode("utf-16-le") + raw[end:]
    return raw.decode("utf-16-le").strip()


def parse_action(text, bot_username):
    if text.startswith("/"):
        parts = text.split(maxsplit=1)
        name, sep, target = parts[0][1:].partition("@")
        arg = parts[1].strip() if len(parts) > 1 else ""
        if sep and target.casefold() != bot_username.casefold():
            return None
        name = name.lower()
        if name not in COMMANDS:
            return None
        if name != "volume" and bool(arg) != (name in {"add", "remove", "seek"}):
            return ("invalid", "")
        return name, arg
    candidates = extract_candidates(text)
    if not candidates:
        return None
    supported = []
    for url in candidates:
        try:
            parse_source(url)
        except InvalidVideoURL:
            continue
        supported.append(url)
    return ("add", " ".join(supported)) if supported else None


async def send_reply(message, text):
    for start in range(0, len(text), 3500):
        await message.reply_text(
            text[start : start + 3500],
            parse_mode=None,
            reply_markup=ReplyKeyboardRemove(selective=True) if start == 0 else None,
            link_preview_options=LinkPreviewOptions(is_disabled=True),
        )


def build_handler(settings, service, panel):
    async def on_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
        m = update.message
        if (
            m is None
            or m.text is None
            or m.chat.id != settings.allowed_chat_id
            or m.chat.type not in ("group", "supergroup")
        ):
            return
        u = m.from_user
        if (
            u is None
            or u.is_bot
            or m.sender_chat is not None
            or m.forward_origin is not None
            or len(m.text) > settings.max_message_length
        ):
            return
        parsed = parse_action(message_text(m), context.bot.username or "")
        if parsed is None:
            return
        try:
            result = await asyncio.to_thread(
                service.handle, Request(update.update_id, m.chat.id, u.id, *parsed)
            )
        except Exception as exc:
            logger.error("Service failure: %s", type(exc).__name__)
            await send_reply(m, "Внутренняя ошибка. Попробуйте позже.")
            return
        if result.text:
            await send_reply(m, result.text)
        panel.changed.set()

    return on_message


def status(text):
    path = os.getenv("DJ_BOT_STATUS")
    if path:
        Path(path).write_text("Telegram · " + text, encoding="utf-8")


def report_error(error):
    if isinstance(error, InvalidToken):
        status("токен отклонён. Проверьте BotFather.")
    elif isinstance(error, Conflict):
        status("запущена вторая копия бота")
    elif isinstance(error, Forbidden):
        status("проверьте права бота в группе")
    elif isinstance(error, NetworkError):
        status("ошибка сети. Проверьте подключение и прокси.")
    else:
        status("ошибка " + type(error).__name__ + " · см. Терминал")


class OfficeBot(ExtBot):
    async def get_updates(self, *args, **kwargs):
        updates = await super().get_updates(*args, **kwargs)
        status("@" + self.username + " · получаю сообщения")
        return updates


async def on_error(update, context):
    report_error(context.error)
    logger.error("Telegram failure: %s", type(context.error).__name__)


MENU = [
    BotCommand("queue", "Сейчас играет и очередь"),
    BotCommand("skip", "Голосовать за пропуск"),
    BotCommand("volume", "Громкость от 0 до 100"),
    BotCommand("help", "Управление плеером"),
]


async def sync_menu(bot, chat, admins=()):
    # The root menu replaces legacy commands. More specific menus override it
    # in Telegram, so remove old overrides for this single-group bot.
    try:
        if list(await bot.get_my_commands()) != MENU:
            await bot.set_my_commands(MENU)
        for scope in (
            BotCommandScopeChat(chat),
            BotCommandScopeChatAdministrators(chat),
            BotCommandScopeAllGroupChats(),
            BotCommandScopeAllChatAdministrators(),
            BotCommandScopeAllPrivateChats(),
            None,
        ):
            for language in ("", "ru", "en"):
                if scope is None and not language:
                    continue
                try:
                    if await bot.get_my_commands(scope=scope, language_code=language):
                        await bot.delete_my_commands(scope=scope, language_code=language)
                except (Forbidden, BadRequest) as exc:
                    logger.warning("Меню группы: %s", type(exc).__name__)
                    break
        admin_menu = [*MENU[:2], BotCommand("next", "Пропустить сразу"), *MENU[2:]]
        for user in admins:
            scope = BotCommandScopeChatMember(chat, user)
            try:
                if list(await bot.get_my_commands(scope=scope)) != admin_menu:
                    await bot.set_my_commands(admin_menu, scope=scope)
                for language in ("ru", "en"):
                    if await bot.get_my_commands(scope=scope, language_code=language):
                        await bot.delete_my_commands(scope=scope, language_code=language)
            except (Forbidden, BadRequest) as exc:
                logger.warning("Меню администратора: %s", type(exc).__name__)
        logger.info("Меню Telegram обновлено.")
    except TelegramError as exc:
        logger.warning("Меню Telegram: %s", type(exc).__name__)


async def telegram_ready(app):
    status("@" + app.bot.username + " · подключён")
    logger.info("Telegram подтвердил подключение бота. Запускаю голосование.")
    panel = app.bot_data["panel"]
    await panel.start(app, sync_menu)


def main():
    if os.name == "posix":
        os.umask(0o077)
    logging.basicConfig(
        level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    logger.setLevel(logging.INFO)
    for name in ("httpx", "httpcore", "telegram", "telegram.ext", "asyncio"):
        logging.getLogger(name).setLevel(logging.CRITICAL + 1)
    try:
        s = Settings.from_env()
        db = Database(s.db_path)
        db.initialize()
        proxy = os.getenv("TELEGRAM_PROXY") or None
        client = OfficeBot(
            s.token,
            request=HTTPXRequest(proxy=proxy),
            get_updates_request=HTTPXRequest(proxy=proxy, connection_pool_size=1),
        )
        builder = Application.builder().bot(client).concurrent_updates(False)
        service = Service(s, db)
        panel = VotePanel(service)
        app = builder.post_init(telegram_ready).post_stop(panel.stop).build()
        app.bot_data["panel"] = panel
        app.add_handler(
            CallbackQueryHandler(
                panel.vote,
                pattern=r"^(?:skip|unskip|pause|resume|quieter|louder):[1-9][0-9]{0,18}\Z",
            )
        )
        app.add_handler(
            MessageHandler(filters.TEXT & filters.ChatType.GROUPS, build_handler(s, service, panel))
        )
        app.add_error_handler(on_error)
        logger.info("Подключение к Telegram. Прокси: %s", "задан" if proxy else "системный")
        app.run_polling(allowed_updates=["message", "callback_query"], drop_pending_updates=False)
    except Exception as exc:
        report_error(exc)
        logger.error(
            "Бот остановлен: %s. Причина: %s",
            type(exc).__name__,
            type(exc.__cause__).__name__ if exc.__cause__ else "см. настройки подключения",
        )
        for frame in traceback.extract_tb(exc.__traceback__)[-4:]:
            logger.error("%s:%s — %s", os.path.basename(frame.filename), frame.lineno, frame.name)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()

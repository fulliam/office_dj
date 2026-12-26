import asyncio
import logging
from contextlib import closing, suppress

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from telegram.error import BadRequest, RetryAfter

from commands import button_request
from panel import controls, current_track

logger = logging.getLogger("queue_bot")


class VotePanel:
    """One editable Telegram message per queue head, including after a restart."""

    def __init__(self, service):
        self.service = service
        self.chat = service.settings.allowed_chat_id
        self.limit = service.settings.skip_votes
        self.changed = asyncio.Event()

    async def start(self, app, menu_sync):
        self.menu_task = asyncio.create_task(
            menu_sync(app.bot, self.chat, self.service.settings.admin_user_ids)
        )
        self.task = asyncio.create_task(self.watch(app.bot))

    async def stop(self, app):
        self.task.cancel()
        self.menu_task.cancel()
        await asyncio.gather(self.task, self.menu_task, return_exceptions=True)

    async def vote(self, update, context):
        query = update.callback_query
        if not query.message or query.message.chat.id != self.chat or query.from_user.is_bot:
            await query.answer("Голосование доступно только в группе.")
            return
        request = button_request(update.update_id, self.chat, query.from_user.id, query.data)
        if request is None:
            await query.answer("Неизвестная команда.")
            return
        try:
            result = await asyncio.to_thread(self.service.handle, request)
        except Exception:
            logger.exception("Vote failed")
            await query.answer("Не удалось выполнить команду. Попробуйте ещё раз.")
            return
        self.changed.set()
        await query.answer(
            result.text
            or (
                "Слишком часто. Попробуйте позже."
                if result.code == "rate_limited"
                else "Уже обработано."
            )
        )

    def snapshot(self):
        with closing(self.service.db.connect()) as conn:
            conn.execute("BEGIN")
            card = conn.execute(
                "SELECT * FROM vote_messages WHERE chat_id=?", (self.chat,)
            ).fetchone()
            head = current_track(conn)
            return card, head

    def save(self, q, message, caption, votes):
        with self.service.db.transaction() as conn:
            conn.execute(
                """INSERT INTO vote_messages VALUES (?,?,?,?,?,?,NULL)
                ON CONFLICT(chat_id) DO UPDATE SET votes=excluded.votes,
                threshold=excluded.threshold, message_id=excluded.message_id,
                caption=excluded.caption, queue_id=excluded.queue_id""",
                (self.chat, q, message, caption, votes, self.limit),
            )

    def forget(self, message):
        with self.service.db.transaction() as conn:
            conn.execute(
                "DELETE FROM vote_messages WHERE chat_id=? AND message_id=?",
                (self.chat, message),
            )

    async def sync(self, bot):
        card, head = await asyncio.to_thread(self.snapshot)
        preview = LinkPreviewOptions(is_disabled=True)
        if card and (not head or card["queue_id"] != head["id"]):
            outcome = card["outcome"] or "Заказ сменился"
            try:
                await bot.edit_message_text(
                    chat_id=self.chat,
                    message_id=card["message_id"],
                    text=f"{outcome}\n{card['caption']}",
                    link_preview_options=preview,
                    reply_markup=None,
                )
            except BadRequest as error:
                logger.warning("Cannot close vote: %s", error)
            await asyncio.to_thread(self.forget, card["message_id"])
            self.changed.set()
            return
        if not head:
            return
        q, votes = head["id"], head["votes"]
        panel = controls(head, self.limit)
        caption, text = panel["caption"], panel["text"]
        if (
            card
            and card["caption"] == caption
            and (card["votes"], card["threshold"]) == (votes, self.limit)
        ):
            return
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(label, callback_data=value) for label, value in row]
                for row in panel["buttons"]
            ]
        )
        if card:
            message = card["message_id"]
            try:
                if card["caption"] != caption:
                    await bot.edit_message_text(
                        chat_id=self.chat,
                        message_id=message,
                        text=text,
                        reply_markup=keyboard,
                        link_preview_options=preview,
                    )
                else:
                    await bot.edit_message_reply_markup(
                        chat_id=self.chat, message_id=message, reply_markup=keyboard
                    )
            except BadRequest as error:
                if "message is not modified" not in str(error).lower():
                    await asyncio.to_thread(self.forget, message)
                    self.changed.set()
                    return
        else:
            sent = await bot.send_message(
                chat_id=self.chat,
                text=text,
                reply_markup=keyboard,
                link_preview_options=preview,
                disable_notification=True,
            )
            message = sent.message_id
        await asyncio.to_thread(self.save, q, message, caption, votes)

    async def watch(self, bot):
        # The player also advances the queue without a Telegram update.
        while True:
            self.changed.clear()
            try:
                await self.sync(bot)
            except RetryAfter as error:
                delay = error.retry_after
                await asyncio.sleep(
                    delay.total_seconds() if hasattr(delay, "total_seconds") else delay
                )
                continue
            except Exception as error:
                logger.warning("Vote panel: %s", type(error).__name__)
                await asyncio.sleep(5)
                continue
            with suppress(asyncio.TimeoutError):
                await asyncio.wait_for(self.changed.wait(), timeout=2)

import { Client, InlineKeyboard, isNotFound, isCallbackAnswered } from '@ourmessanger/bot-sdk';

export function makeClient(config) {
  const url = new URL(config.baseUrl);
  if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash) {
    throw new Error('Invalid API address');
  }
  return new Client({
    baseUrl: url.href,
    token: config.token,
    timeoutMs: 12000,
    fetch: (url, options) => fetch(url, { ...options, redirect: 'error' }),
  });
}

export function errorCode(error) {
  const code = error.cause?.code ?? error.code ?? error.name;
  return typeof code === 'string' && /^[A-Z0-9_]{2,64}$/i.test(code) ? code : 'API_ERROR';
}

export async function verify(client, chat, signal) {
  const me = await client.me({ signal });
  if (me?.status !== 'active') throw Object.assign(new Error(), { code: 'BOT_DISABLED' });
  if (me.delivery_mode !== 'long_polling' || me.webhook_configured) {
    throw Object.assign(new Error(), { code: 'LONG_POLLING_REQUIRED' });
  }
  const group = await client.chat(chat, { signal });
  if (group?.type !== 'group' || group.id !== chat.id) {
    throw Object.assign(new Error(), { code: 'GROUP_NOT_FOUND' });
  }
  return me;
}

export function createAdapter(client, chat, me, rpc, signal) {
  const target = (ref) => ref?.type === 'group' && ref.id === chat.id;
  const sendStatus = (text) => rpc({ op: 'status', text });

  async function handle(update) {
    if (!target(update.context?.chat) || !update.event_id) return;
    const callback = update.type === 'callback_query' ? update.data.callback_query : null;
    const message = callback?.message ?? update.data.message;
    const sender = callback?.user ?? message?.sender;
    if (!target(message?.chat) || sender?.kind !== 'human' || !sender.id || sender.id === me.id)
      return;
    if (callback && (!target(callback.chat) || message.sender?.id !== me.id)) return;
    if (!callback && (update.type !== 'message.created' || !message.text || message.deleted_at))
      return;
    const event = {
      op: 'event',
      chat: chat.id,
      event: update.event_id,
      user: sender.id,
      username: me.username,
    };
    if (callback) {
      let answer = 'Не удалось обработать кнопку.';
      try {
        const result = await rpc({ ...event, button: callback.data });
        answer =
          result?.text || (result?.code === 'rate_limited' ? 'Слишком часто.' : 'Уже обработано.');
      } finally {
        try {
          await client.answerCallback(callback.id, { text: answer }, { signal });
        } catch (error) {
          if (!isCallbackAnswered(error)) throw error;
        }
      }
    } else {
      const result = await rpc({ ...event, text: message.text, entities: message.entities || [] });
      if (!result?.text) return;
      const chars = Array.from(result.text);
      for (let i = 0; i < chars.length; i += 1900) {
        await client.reply(message, chars.slice(i, i + 1900).join(''), {}, { signal });
      }
    }
  }

  async function syncPanel() {
    const { head, card } = await rpc({ op: 'panel' });
    if (card && card.queue_id !== head?.id) {
      try {
        await client.edit(
          card.message_id,
          { text: 'Заказ завершён · #' + card.queue_id, reply_markup: null },
          { signal },
        );
      } catch (error) {
        if (!isNotFound(error)) throw error;
      }
      await rpc({ op: 'forget', message: card.message_id });
    }
    if (!head) return;
    const keyboard = new InlineKeyboard();
    for (const [i, row] of head.buttons.entries()) {
      if (i) keyboard.row();
      for (const [text, value] of row) keyboard.text(text, value);
    }
    const payload = { text: head.text, reply_markup: keyboard.build() };
    const content = JSON.stringify(payload);
    let id;
    if (card?.queue_id === head.id) {
      if (card.content === content) return;
      try {
        await client.edit(card.message_id, payload, { signal });
        id = card.message_id;
      } catch (error) {
        if (!isNotFound(error)) throw error;
        await rpc({ op: 'forget', message: card.message_id });
      }
    }
    if (!id) {
      const sent = await client.send({ chat, ...payload }, { signal });
      id = sent.id;
    }
    await rpc({ op: 'save', track: head.id, message: id, content });
  }

  async function watch() {
    const commands = [
      ['add', 'Добавить ссылку'],
      ['queue', 'Что играет и что дальше'],
      ['skip', 'Голос за пропуск'],
      ['unskip', 'Отозвать голос'],
      ['volume', 'Громкость от 0 до 100'],
      ['help', 'Управление плеером'],
    ].map(([command, description]) => ({ command, description }));
    try {
      if (JSON.stringify(await client.commands({ signal })) !== JSON.stringify(commands)) {
        await client.setCommands(commands, { signal });
      }
    } catch (error) {
      if (!signal.aborted) await sendStatus('Ошибка меню · ' + errorCode(error));
    }
    let timer;
    let stopped = false;
    async function refresh() {
      let delay = 2000;
      try {
        await syncPanel();
      } catch (error) {
        if (!signal.aborted) await sendStatus('Ошибка панели · ' + errorCode(error));
        delay = Math.max(10000, error.retryAfterMs || 0);
      }
      if (!stopped && !signal.aborted) timer = setTimeout(refresh, delay);
    }
    try {
      void refresh();
      await client.watch(handle, {
        signal,
        skipBacklog: true,
        allowedUpdates: ['message.created', 'callback_query'],
        onUpdate: handle,
        onError: (error) => {
          void sendStatus('Ошибка связи · ' + errorCode(error));
        },
      });
    } finally {
      stopped = true;
      clearTimeout(timer);
    }
  }
  return { handle, syncPanel, watch };
}

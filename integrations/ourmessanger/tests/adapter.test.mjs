import assert from 'node:assert/strict';
import test from 'node:test';
import { Client } from '@ourmessanger/bot-sdk';
import { verify, createAdapter, makeClient } from '../adapter.mjs';

const me = { id: 'bot', status: 'active', username: 'office', delivery_mode: 'long_polling' };
const chat = { id: 'office', type: 'group' };
const actor = { id: 'listener', kind: 'human' };
const message = { id: 'song', sender: actor, chat, text: '/queue' };
const update = { type: 'message.created', context: { chat }, data: { message }, event_id: 'evt' };
const callback = {
  id: 'callback',
  data: 'skip:1',
  user: actor,
  chat,
  message: { ...message, sender: me },
};

function fixture(rpc, group = chat) {
  const calls = [];
  const client = new Client({
    baseUrl: 'https://test.invalid/api',
    token: 'fixture',
    fetch: async (url, init) => {
      const path = new URL(url).pathname;
      const data = path.endsWith('/me') ? me : path.includes('/chats/') ? group : { id: 'card' };
      calls.push({ path, method: init.method, body: init.body ? JSON.parse(init.body) : null });
      return new Response(JSON.stringify({ data, meta: {} }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    },
  });
  const signal = new AbortController().signal;
  const adapter = createAdapter(client, chat, me, rpc, signal);
  return { calls, client, signal, adapter };
}

test('preflight uses only GET and requires a matching group', async () => {
  const { calls, client, signal } = fixture();
  assert.deepEqual(await verify(client, chat, signal), me);
  assert.deepEqual(
    calls.map((c) => [c.method, c.path]),
    [
      ['GET', '/api/bot/v1/me'],
      ['GET', '/api/bot/v1/chats/group/office'],
    ],
  );
  await assert.rejects(verify(fixture(null, { ...chat, type: 'direct' }).client, chat, signal), {
    code: 'GROUP_NOT_FOUND',
  });
  assert.throws(() => makeClient({ baseUrl: 'http://example.invalid' }));
});

test('messages only from humans in this group are forwarded to the queue', async () => {
  const events = [];
  const { calls, adapter } = fixture(async (packet) => {
    events.push(packet);
    return { text: 'Queue' };
  });
  await adapter.handle({ ...update, context: { chat: { ...chat, id: 'other' } } });
  await adapter.handle({
    ...update,
    data: { message: { ...message, sender: { ...actor, kind: 'bot' } } },
  });
  await adapter.handle({
    ...update,
    data: { message: { ...message, chat: { ...chat, type: 'direct' } } },
  });
  await adapter.handle(update);
  assert.equal(events.length, 1);
  assert.equal(events[0].text, '/queue');
  assert.equal(events[0].user, actor.id);
  assert.equal(calls.length, 1);
  assert.deepEqual(calls[0].body, { chat, text: 'Queue', reply_to_message_id: 'song' });
});

test('only buttons from this bot can change playback and receive an answer', async () => {
  const events = [];
  const { calls, adapter } = fixture(async (packet) => {
    events.push(packet);
    return { text: 'Vote recorded' };
  });
  const press = (query) =>
    adapter.handle({ ...update, type: 'callback_query', data: { callback_query: query } });
  await press({ ...callback, message });
  await press(callback);
  assert.deepEqual(
    events.map((e) => [e.user, e.button]),
    [['listener', 'skip:1']],
  );
  assert.equal(calls[0].path, '/api/bot/v1/callback-queries/callback/answer');
  assert.equal(calls[0].body.text, 'Vote recorded');
});

test('one panel is reused, edited, and closed with the track', async () => {
  let head = { id: 1, text: 'Playing', buttons: [[['Skip', 'skip:1']], [['Pause', 'pause:1']]] };
  let card = null;
  const { calls, adapter } = fixture(async (p) => {
    if (p.op === 'panel') return { head, card };
    if (p.op === 'save') card = { queue_id: p.track, message_id: p.message, content: p.content };
    if (p.op === 'forget') card = null;
  });
  await adapter.syncPanel();
  await adapter.syncPanel();
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.reply_markup.inline_keyboard[1][0].callback_data, 'pause:1');
  head.text = 'Updated';
  await adapter.syncPanel();
  head = null;
  await adapter.syncPanel();
  assert.deepEqual(
    calls.map((c) => c.method),
    ['POST', 'PATCH', 'PATCH'],
  );
  assert.equal(calls[2].body.reply_markup, null);
  assert.equal(card, null);
});

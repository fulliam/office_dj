import { setTimeout as wait } from 'node:timers/promises';
import { createInterface } from 'node:readline';
import { createAdapter, errorCode, makeClient, verify } from './adapter.mjs';

const input = createInterface({ input: process.stdin, crlfDelay: Infinity });
const stop = new AbortController();
const pending = new Map();
let sequence = 0;

function rpc(packet) {
  if (stop.signal.aborted) return Promise.resolve(null);
  const id = ++sequence;
  return new Promise((resolve, reject) => {
    pending.set(id, { resolve, reject });
    process.stdout.write(JSON.stringify({ ...packet, id }) + '\n');
  });
}

async function connect(client, chat, check) {
  let delay = 5000;
  while (!stop.signal.aborted) {
    try {
      return await verify(client, chat, stop.signal);
    } catch (error) {
      const temporary =
        error.cause?.code ||
        error.name === 'TimeoutError' ||
        error.status >= 500 ||
        error.status === 429;
      if (check || !temporary || stop.signal.aborted) throw error;
      const ms = Math.max(delay, error.retryAfterMs || 0);
      await rpc({
        op: 'status',
        text:
          'Нет подключения · ' +
          errorCode(error) +
          ' · повтор через ' +
          Math.ceil(ms / 1000) +
          ' с',
      });
      await wait(ms, undefined, { signal: stop.signal });
      delay = Math.min(60000, delay * 2);
    }
  }
}

async function main(config) {
  try {
    const client = makeClient(config);
    const chat = { type: 'group', id: config.chatId };
    const me = await connect(client, chat, config.check);
    if (stop.signal.aborted) return;
    await rpc({
      op: 'status',
      text: 'Подключено' + (me.privacy_mode ? ' · используйте /add' : ''),
    });
    if (!config.check) await createAdapter(client, chat, me, rpc, stop.signal).watch();
  } catch (error) {
    if (!stop.signal.aborted) {
      await rpc({ op: 'status', text: 'Нет подключения · ' + errorCode(error) });
      process.exitCode = 1;
    }
  } finally {
    stop.abort();
    input.close();
    process.stdin.destroy();
  }
}
process.once('SIGINT', () => stop.abort());
process.once('SIGTERM', () => stop.abort());
input.on('close', () => {
  stop.abort();
  for (const waiter of pending.values()) waiter.resolve(null);
  pending.clear();
});
input.once('line', (line) => {
  input.on('line', (line) => {
    const { id, data, error } = JSON.parse(line);
    const waiter = pending.get(id);
    pending.delete(id);
    if (error) waiter?.reject(new Error('Queue unavailable'));
    else waiter?.resolve(data);
  });
  void main(JSON.parse(line));
});

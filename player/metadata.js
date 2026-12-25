'use strict';

// Look up titles only for real queue entries. Keep playback independent of oEmbed.
const cache = new Map();
let active = 0;
async function lookup(id, session) {
  active++;
  const record = {};
  cache.set(id, record);
  try {
    const url = new URL('https://www.youtube.com/oembed');
    url.searchParams.set('format', 'json');
    url.searchParams.set('url', 'https://www.youtube.com/watch?v=' + id);
    const response = await session.fetch(url.href, {
      credentials: 'omit',
      redirect: 'error',
      signal: AbortSignal.timeout(6000),
    });
    if (!response.ok) return;
    const data = await response.json();
    if (typeof data.title === 'string') record.title = data.title.slice(0, 200);
    if (typeof data.author_name === 'string') record.artist = data.author_name.slice(0, 90);
  } catch {
    // Offline or private video: show the original ID and try again later.
  } finally {
    record.retry = Date.now() + 300000;
    active--;
  }
}

module.exports = function withMetadata(rows, session) {
  for (const { source } of rows) {
    if (!/^[\w-]{11}$/.test(source)) continue;
    const item = cache.get(source);
    if (active < 3 && (!item || (!item.title && item.retry < Date.now()))) {
      lookup(source, session);
    }
  }
  for (const row of rows) {
    const item = cache.get(row.source);
    if (item?.title) {
      row.title = item.title;
      row.artist = item.artist;
    }
  }
  if (cache.size > 600) {
    const live = new Set(rows.map((row) => row.source));
    for (const id of cache.keys()) if (!live.has(id)) cache.delete(id);
  }
};

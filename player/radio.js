'use strict';

// YouTube embeds JSON in script tags. Parse the data without executing page code.
function pageObject(html, name) {
  const start = new RegExp(
    '(?:var\\s+' + name + '|window\\[["\']' + name + '["\']\\]|\\b' + name + ')\\s*=\\s*(?=\\{)',
  ).exec(html);
  if (!start) return null;
  const offset = start.index + start[0].length;
  let depth = 0,
    quoted = false;
  for (let i = offset; i < html.length; ++i) {
    const ch = html[i];
    if (quoted && ch === '\\') {
      i++;
      continue;
    }
    if (ch === '"') quoted = !quoted;
    if (quoted) continue;
    if (ch === '{') depth++;
    if (ch === '}' && --depth === 0) {
      try {
        return JSON.parse(html.slice(offset, i + 1));
      } catch {
        return null;
      }
    }
  }
  return null;
}

const valid = (id) => typeof id === 'string' && /^[\w-]{11}$/.test(id);

function liveStreams(html) {
  const root = pageObject(html, 'ytInitialData');
  const found = new Map();
  function visit(node) {
    if (!node || typeof node !== 'object') return;
    const card = node.lockupViewModel || node.videoRenderer || node.gridVideoRenderer;
    if (!card) {
      for (const child of Object.values(node)) visit(child);
      return;
    }
    const id = card.contentId || card.videoId;
    if (!valid(id) || card.upcomingEventData) return;
    const badge = JSON.stringify([card.contentImage, card.thumbnailOverlays, card.badges]);
    if (!/"(?:THUMBNAIL_OVERLAY_BADGE_STYLE_LIVE|BADGE_STYLE_TYPE_LIVE_NOW|LIVE)"/.test(badge))
      return;
    const title =
      card.metadata?.lockupMetadataViewModel?.title?.content ||
      card.title?.runs?.map((x) => x.text).join('') ||
      card.title?.simpleText ||
      '';
    const rank = /lofi hip hop radio.*study/i.test(title)
      ? 0
      : /lofi hip hop radio/i.test(title)
        ? 1
        : /lo[ -]?fi/i.test(title)
          ? 2
          : 3;
    found.set(id, rank);
  }
  visit(root?.contents);
  return [...found.keys()].sort((a, b) => found.get(a) - found.get(b));
}

function channelLive(html) {
  const player = pageObject(html, 'ytInitialPlayerResponse');
  const video = player?.videoDetails;
  const live = player?.microformat?.playerMicroformatRenderer?.liveBroadcastDetails;
  const status = player?.playabilityStatus;
  if (
    !valid(video?.videoId) ||
    status?.status !== 'OK' ||
    status.playableInEmbed === false ||
    live?.endTimestamp ||
    !(live?.isLiveNow || video.isLive)
  )
    return [];
  return [video.videoId];
}

async function discover(session, log) {
  let failure;
  for (const [page, parse] of [
    ['streams', liveStreams],
    ['live', channelLive],
  ]) {
    try {
      const response = await session.fetch('https://www.youtube.com/@LofiGirl/' + page + '?hl=en', {
        signal: AbortSignal.timeout(10000),
        redirect: 'follow',
        cache: 'no-store',
      });
      if (!response.ok) throw Error('YouTube HTTP ' + response.status);
      const ids = parse(await response.text());
      log('Радио · ' + page + ' · найдено эфиров:', ids.length);
      if (ids.length) return ids;
    } catch (e) {
      failure = e;
      log('Радио · ' + page, e.message);
    }
  }
  throw failure || Error('Не найдено активных эфиров Lofi Girl');
}

module.exports = { discover, liveStreams, channelLive };

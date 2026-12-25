// Page-world content script. Only remove advertising metadata. Do not change
// stream data, access decisions, playback URLs, requests or account state.
(() => {
  'use strict';
  const adKeys = ['adPlacements', 'adSlots', 'playerAds', 'adBreakHeartbeatParams'];
  const parse = JSON.parse;
  function clean(data) {
    if (!data || typeof data !== 'object') return data;
    try {
      for (const player of [
        data,
        data.playerResponse,
        data.raw_player_response,
        data.response?.playerResponse,
        data.args?.raw_player_response,
      ]) {
        if (!player || typeof player !== 'object') continue;
        if (!player.playabilityStatus && !player.streamingData && !player.videoDetails) continue;
        for (const key of adKeys) {
          if (Object.hasOwn(player, key)) Reflect.deleteProperty(player, key);
        }
      }
    } catch {
      // Frozen objects and unknown versions of the player pass through.
    }
    return data;
  }

  function cleanConfig(config) {
    clean(config);
    const args = config?.args;
    if (!args || typeof args.player_response !== 'string') return;
    try {
      const response = parse(args.player_response);
      if (adKeys.some((key) => Object.hasOwn(response, key))) {
        args.player_response = JSON.stringify(clean(response));
      }
    } catch {
      /* Preserve any non-JSON configuration. */
    }
  }

  // The first player response is often an inline assignment before fetch.
  function intercept(object, name, filter) {
    const original = Object.getOwnPropertyDescriptor(object, name);
    if (original && (!original.configurable || !original.writable)) return;
    let value = original?.value;
    if (value !== undefined) filter(value);
    Object.defineProperty(object, name, {
      configurable: true,
      enumerable: original?.enumerable ?? true,
      get() {
        return value;
      },
      set(next) {
        value = next;
        filter(next);
      },
    });
  }
  try {
    intercept(window, 'ytInitialPlayerResponse', clean);
    intercept(window, 'ytplayer', (player) => {
      if (player && typeof player === 'object' && Object.isExtensible(player)) {
        try {
          intercept(player, 'config', cleanConfig);
        } catch {
          /* read-only config */
        }
      }
    });
  } catch {
    /* The player may already have installed its own accessors. */
  }

  // Subsequent player responses can arrive as text or through response.json().
  JSON.parse = function (...args) {
    const data = Reflect.apply(parse, this, args);
    return typeof args[0] === 'string' &&
      /"(?:adPlacements|adSlots|playerAds|adBreakHeartbeatParams)"/.test(args[0])
      ? clean(data)
      : data;
  };
  const json = Response.prototype.json;
  Response.prototype.json = function (...args) {
    const result = Reflect.apply(json, this, args);
    return /\/youtubei\/v\d+\/(?:player|next)(?:[?#]|$)/.test(this.url)
      ? result.then(clean)
      : result;
  };
})();

'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const { EventEmitter } = require('node:events');
const read = (file) => fs.readFileSync(path.join(__dirname, '../player', file), 'utf8');
const flush = () => new Promise((resolve) => setImmediate(resolve));

test('ad data is removed from initial and subsequent player responses only', async () => {
  class Response {
    constructor(url, value) {
      this.url = url;
      this.value = value;
    }
    async json() {
      return this.value;
    }
  }
  const page = vm.createContext({ window: {}, Response });
  vm.runInContext(read('youtube-filter/player-data.js'), page);
  const source = () => ({
    videoDetails: { videoId: 'example0001' },
    streamingData: { formats: [1, 2] },
    playabilityStatus: { status: 'OK' },
    adSlots: [{}],
    adPlacements: [{}],
    playerAds: [{}],
    adBreakHeartbeatParams: 'heartbeat',
  });
  const clean = {
    videoDetails: { videoId: 'example0001' },
    streamingData: { formats: [1, 2] },
    playabilityStatus: { status: 'OK' },
  };
  page.window.ytInitialPlayerResponse = source();
  assert.deepEqual(page.window.ytInitialPlayerResponse, clean);
  page.window.ytplayer = {};
  page.window.ytplayer.config = { args: { raw_player_response: source() } };
  assert.deepEqual(page.window.ytplayer.config.args.raw_player_response, clean);
  page.window.ytplayer.config = { args: { player_response: JSON.stringify(source()) } };
  assert.deepEqual(JSON.parse(page.window.ytplayer.config.args.player_response), clean);
  page.str = JSON.stringify({ playerResponse: source() });
  assert.deepEqual(JSON.parse(vm.runInContext('JSON.stringify(JSON.parse(str))', page)), {
    playerResponse: clean,
  });
  const response = new Response('https://www.youtube.com/youtubei/v1/player?alt=json', source());
  assert.deepEqual(await response.json(), clean);
  const other = new Response('https://www.youtube.com/other', source());
  assert.deepEqual(await other.json(), source());
  assert.equal(vm.runInContext('JSON.parse(\'{"adSlots":[1]}\').adSlots[0]', page), 1);
  assert.throws(() => vm.runInContext('JSON.parse("{")', page));
});

test('ad state mutes only until content returns and respects an existing mute', () => {
  let update,
    advertising = false;
  const videos = [
    { muted: false, isConnected: true },
    { muted: true, isConnected: true },
  ];
  const player = {
    isConnected: true,
    contains: (v) => videos.includes(v),
    querySelectorAll: () => videos,
    classList: { contains: (name) => advertising && name === 'ad-showing' },
  };
  const page = vm.createContext({
    document: { getElementById: () => player, addEventListener() {} },
    MutationObserver: class {
      constructor(fn) {
        update = fn;
      }
      observe() {}
      disconnect() {}
    },
  });
  vm.runInContext(read('youtube-filter/player-guard.js'), page);
  advertising = true;
  update();
  assert.deepEqual(
    videos.map((v) => v.muted),
    [true, true],
  );
  advertising = false;
  update();
  assert.deepEqual(
    videos.map((v) => v.muted),
    [false, true],
  );
});

test('network filter keeps YouTube playback endpoints available', () => {
  let filter;
  require('../player/filter')(
    {
      webRequest: {
        onBeforeRequest(opts, cb) {
          filter = cb;
        },
      },
    },
    () => {},
  );
  for (const [url, type, ad] of [
    ['https://www.youtube.com/api/stats/ads?x', 'xhr', true],
    ['https://googleads.g.doubleclick.net/x', 'script', true],
    ['https://www.youtube.com/youtubei/v1/player?prettyPrint=false', 'xhr', false],
    ['https://www.youtube.com/iframe_api', 'script', false],
    ['https://cdn.googlevideo.com/videoplayback', 'media', false],
  ])
    filter({ url, resourceType: type }, ({ cancel }) => assert.equal(cancel, ad, url));
});

test('native guard clicks a visible skip button, never seeks and releases audio', async () => {
  let poll,
    clicks = 0,
    advertising = true;
  const button = {
    disabled: false,
    getAttribute: () => null,
    getClientRects: () => [{}],
    click: () => clicks++,
  };
  let cover = false;
  const player = {
    classList: { contains: () => advertising },
    querySelector: () => button,
    hasAttribute: () => cover,
    setAttribute() {
      cover = true;
    },
    removeAttribute() {
      cover = false;
    },
    style: { setProperty() {}, removeProperty() {} },
  };
  const frame = {
    url: 'https://www.youtube.com/embed/example0001',
    executeJavaScript: async (code) =>
      vm.runInNewContext(code, {
        document: { getElementById: () => player },
        getComputedStyle: () => ({ visibility: 'visible' }),
      }),
  };
  const contents = Object.assign(new EventEmitter(), {
    mainFrame: { frames: [frame] },
    isDestroyed: () => false,
    setAudioMuted(value) {
      this.muted = value;
    },
  });
  const context = vm.createContext({
    module: {},
    setInterval: (fn) => {
      poll = fn;
    },
    clearInterval() {},
    setTimeout,
    clearTimeout,
    process: { env: {} },
  });
  vm.runInContext(read('ads.js'), context);
  context.module.exports.attach(contents, true);
  await poll();
  assert.equal(clicks, 1);
  assert.equal(contents.muted, true);
  assert.equal(cover, true);
  advertising = false;
  await poll();
  assert.equal(clicks, 1);
  assert.equal(contents.muted, false);
  assert.equal(cover, false);
});

test('renderer keeps local and remote controls in sync on track change', async () => {
  const nodes = {};
  function element() {
    return {
      style: { setProperty() {} },
      classList: { toggle() {} },
      value: 0,
      max: 100,
      children: [],
      append(...items) {
        this.children.push(...items);
      },
      replaceChildren(...items) {
        this.children = items;
      },
      matches() {
        return false;
      },
      setAttribute(key, value) {
        this[key] = value;
      },
      getAttribute(key) {
        return this[key];
      },
      querySelector() {
        return this;
      },
      click() {
        return this.onclick();
      },
    };
  }
  for (const match of read('index.html').matchAll(/ id="([^"]+)"/g)) nodes[match[1]] = element();
  const data = {
    rows: [1, 2].map((id) => ({
      id,
      source: 'example000' + id,
      title: 'Track ' + id,
      artist: 'Artist',
      paused: 0,
      votes: 1,
      revision: 0,
    })),
    volume: 57,
    threshold: 3,
  };
  let media,
    errors = [];
  const dj = {
    snapshot: async () => structuredClone(data),
    connections: async (mode = 'both') => ({
      mode,
      telegram: 'Telegram · подключён',
      ourmessanger: 'Подключено',
    }),
    log: (text) => {
      if (text.includes('Сбой')) errors.push(text);
    },
    playback: async () => true,
    control: async (action, value) => {
      if (action === 'volume') data.volume = value;
      else if (action === 'next') {
        assert.equal(value, data.rows[0].id);
        data.rows.shift();
      } else {
        data.rows[0].paused = Number(action === 'pause');
        data.rows[0].revision++;
      }
      return true;
    },
  };
  const YT = {
    Player: class {
      constructor(el, opts) {
        media = this;
        setImmediate(() => {
          opts.events.onReady();
          opts.events.onStateChange({ data: 1 });
        });
      }
      getPlayerState() {
        return this.paused ? 2 : 1;
      }
      getCurrentTime() {
        return 81;
      }
      getDuration() {
        return 211;
      }
      playVideo() {
        this.paused = false;
      }
      pauseVideo() {
        this.paused = true;
      }
      setVolume(n) {
        this.volume = n;
      }
      mute() {
        this.muted = true;
      }
      unMute() {
        this.muted = false;
      }
      destroy() {}
    },
  };
  const page = vm.createContext({
    YT,
    window: { dj, YT, addEventListener() {} },
    location: { origin: 'http://localhost' },
    document: {
      getElementById: (id) => nodes[id],
      querySelector: () => element(),
      createElement: element,
    },
    console,
    URL,
    setInterval() {},
    clearTimeout,
    setTimeout: () => 0,
  });
  vm.runInContext(read('view.js'), page);
  vm.runInContext(read('renderer.js'), page);
  await flush();
  await flush();
  await page.tick();
  assert.deepEqual(errors, []);
  assert.equal(nodes.mode.value, 'both');
  assert.equal(nodes.telegram.hidden, false);
  assert.equal(nodes.ourmessanger.hidden, false);
  nodes.mode.value = 'ourmessanger';
  await nodes.mode.onchange();
  assert.equal(nodes.telegram.hidden, true);
  assert.equal(nodes.ourmessanger.hidden, false);
  assert.equal(media.volume, 57);
  assert.equal(nodes.title.textContent, 'Track 1');
  assert.equal(nodes.votes.textContent, '1 / 3');
  data.volume = 0;
  await page.tick();
  assert.equal(media.muted, true);
  data.volume = 45;
  await page.tick();
  assert.equal(media.muted, false);
  assert.equal(media.volume, 45);
  nodes.volume.value = 68;
  nodes.volume.oninput();
  await nodes.volume.onchange();
  assert.equal(data.volume, 68);
  await nodes.play.onclick();
  await flush();
  assert.equal(media.paused, true);
  assert.equal(data.rows[0].paused, 1);
  await nodes.next.onclick();
  await flush();
  await flush();
  assert.equal(media.volume, 68);
  assert.equal(nodes.title.textContent, 'Track 2');
  assert.equal(nodes.count.textContent, 1);
  assert.deepEqual(errors, []);
});

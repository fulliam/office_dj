'use strict';

const debug = (message) => window.dj?.log?.(message);
debug('Интерфейс запущен. Запрашиваю очередь…');
let radioError = '';
let lastError = '';
const screenArea = document.querySelector('.video');
let current = null;
let rows = [];
let rendered = false,
  threshold = 3;
let polling = false;
let finishing = false;
let radioId = null;
let radioCandidates = [];
let radioExpires = 0;
const failedRadio = new Map();
let radioPending = false;
let radioAfter = 0;
let apiPromise;
let level = 75,
  lastAudible = 75;

function youtubeAPI() {
  if (window.YT?.Player) return Promise.resolve();
  if (!apiPromise) {
    apiPromise = new Promise((resolve, reject) => {
      debug('Загрузка YouTube API…');
      const script = document.createElement('script');
      const timer = setTimeout(fail, 20000);
      function fail() {
        clearTimeout(timer);
        script.remove();
        apiPromise = null;
        reject(Error('Не удалось загрузить YouTube API'));
      }
      window.onYouTubeIframeAPIReady = () => {
        clearTimeout(timer);
        debug('YouTube API готов');
        resolve();
      };
      script.onerror = fail;
      script.src = 'https://www.youtube.com/iframe_api';
      document.head.appendChild(script);
    });
  }
  return apiPromise;
}

function nextRadio() {
  const now = Date.now();
  for (const [id, until] of failedRadio) {
    if (until <= now) failedRadio.delete(id);
  }
  radioId = radioCandidates.shift() || null;
  while (radioId && failedRadio.has(radioId)) radioId = radioCandidates.shift() || null;
  if (radioId) debug('Радио · выбран эфир ' + radioId);
}

function rotateRadio(track, reason) {
  if (track !== current || track.id !== -1) return;
  failedRadio.set(track.source, Date.now() + 120000);
  debug('Радио · исключён ' + track.source + ' · ' + reason);
  stop();
  if (Date.now() >= radioExpires) radioCandidates = [];
  nextRadio();
  radioAfter = 0;
  radioError = '';
  // The next poll checks the queue before starting a replacement stream.
}

function discoverRadio() {
  if (radioPending || Date.now() < radioAfter) return;
  radioError = '';
  radioPending = true;
  window.dj
    .radio()
    .then((ids) => {
      radioCandidates = [...new Set(ids.filter((id) => /^[\w-]{11}$/.test(id)))];
      radioExpires = Date.now() + 120000;
      nextRadio();
      if (!radioId) throw Error('Нет доступных эфиров. Обновлю список.');
    })
    .catch((error) => {
      radioError = error.message.split('Error: ').pop();
      debug('Lo-fi: ' + radioError);
    })
    .finally(() => {
      radioAfter = Date.now() + 60000;
      radioPending = false;
      // Only a fresh database read may start the radio.
      tick();
    });
}

function stop() {
  const old = current;
  current = null;
  old?.dispose?.();
  screenArea.replaceChildren();
  $('timeline').disabled = true;
  $('timeline').value = 0;
  paint($('timeline'));
  $('position').textContent = '0:00';
  $('duration').textContent = '—';
  $('back').disabled = $('forward').disabled = $('play').disabled = true;
  playIcon(true);
}

function report(track, action, reason) {
  if (track.id === -1) return;
  track.pending = (track.pending || Promise.resolve())
    .then(() => window.dj.playback(track.id, action, reason))
    .catch((e) => debug('Ошибка статуса: ' + e.message));
}

function naturalEnd(track) {
  if (current !== track || track.retryAt || track.ended || finishing || track.ad) return;
  if (track.id === -1) return rotateRadio(track, 'Эфир завершён');
  const pos = Math.max(track.position, track.media?.position() || 0);
  const duration = track.media?.duration() || track.duration;
  const atEnd =
    Number.isFinite(duration) && duration > 0 && pos >= duration - Math.min(2, duration * 0.1);
  const liveEnded = duration === Infinity && track.progress;
  if (!track.played || !track.progress || (!atEnd && !liveEnded)) {
    fail(track, 'Не подтверждено окончание видео');
    return;
  }
  track.endProof = [pos, duration];
  debug('Подтверждён конец #' + track.id + ' · ' + pos + '/' + duration);
  finish(track);
}

async function finish(track) {
  if (!track || current !== track || finishing) return;
  if (track.id === -1) return;
  finishing = true;
  track.ended = true;
  try {
    await track.pending;
    await window.dj.finish(track.id, ...track.endProof);
    stop();
  } catch (error) {
    console.error(error);
    status('Не удалось обновить очередь. Повторяю…');
  } finally {
    finishing = false;
  }
}

function fail(track, reason, permanent = false, connection = false) {
  if (current !== track || finishing || track.retryAt || track.ended) return;
  debug('Ошибка воспроизведения #' + track.id + ' · ' + reason);
  if (
    track.id !== -1 &&
    !track.watch &&
    !track.source.startsWith('https://') &&
    (permanent || connection || track.attempt >= 1)
  ) {
    // The standard watch page is independent of iframe embedding permissions.
    start(track.row, track.attempt, true, reason);
    return;
  }
  if (track.id !== -1) {
    report(track, 'failure', track.initialError ? track.initialError + ' · ' + reason : reason);
  }
  if (track.id === -1 && (permanent || (!connection && track.attempt >= 1))) {
    return rotateRadio(track, reason);
  }
  track.retryAt = Date.now() + Math.min(30000, 3000 * 2 ** track.attempt);
  track.ready = false;
  track.dispose?.();
  track.dispose = null;
  $('play').disabled = $('back').disabled = $('forward').disabled = $('timeline').disabled = true;
  status(
    reason +
      (track.id === -1
        ? ' · Повтор подключения…'
        : ' · Повторим автоматически. Можно пропустить трек.'),
  );
}

function applyControls(track) {
  if (!track.ready || current !== track || track.retryAt) return;
  const row = track.row;
  if (track.applied === row.revision) return;
  if (row.seek_seconds != null) {
    if (!track.media.duration() && !track.played) {
      if (!row.paused) track.media.play();
      return;
    }
    if (Number.isFinite(track.media.duration())) track.media.seek(row.seek_seconds);
    window.dj.ack(row.id, row.revision).catch(console.error);
  }
  if (row.paused) track.media.pause();
  else track.media.play();
  track.applied = row.revision;
}

function ready(track, media) {
  if (current !== track || track.retryAt) return;
  track.media = media;
  track.ready = true;
  $('play').disabled = false;
  media.volume(level);
  media.mute(level === 0);
  applyControls(track);
}

async function youtube(track) {
  await youtubeAPI();
  if (current !== track || track.retryAt) return;
  const target = document.createElement('div');
  screenArea.replaceChildren(target);
  const player = new YT.Player(target, {
    width: '100%',
    height: '100%',
    videoId: track.source,
    playerVars: {
      autoplay: track.row.paused ? 0 : 1,
      controls: 1,
      playsinline: 1,
      origin: location.origin,
    },
    events: {
      onReady: () =>
        ready(track, {
          play: () => player.playVideo(),
          pause: () => player.pauseVideo(),
          volume: (n) => player.setVolume(n),
          mute: (v) => (v ? player.mute() : player.unMute()),
          seek: (n) => player.seekTo(n, true),
          position: () => player.getCurrentTime(),
          duration: () => player.getDuration(),
          paused: () => player.getPlayerState() === 2,
        }),
      onStateChange: (e) => {
        if (current !== track || track.retryAt) return;
        if (e.data === 1 && !track.played) {
          track.played = true;
          debug(track.id === -1 ? 'Lo-fi воспроизводится' : 'Играет заказ #' + track.id);
        }
        if (e.data === 0) naturalEnd(track);
      },
      onError: (e) =>
        fail(
          track,
          'Ошибка YouTube ' + e.data,
          [2, 100, 101, 150].includes(e.data),
          e.data === 153,
        ),
    },
  });
  track.dispose = () => player.destroy();
}

function direct(track) {
  const video = document.createElement('video');
  video.playsInline = true;
  video.controls = true;
  screenArea.replaceChildren(video);
  let hls;
  track.dispose = () => {
    hls?.destroy();
    video.onerror = video.onended = video.onloadedmetadata = null;
    video.pause();
    video.removeAttribute('src');
    video.load();
  };
  video.onended = () => naturalEnd(track);
  video.onerror = () => fail(track, 'Ошибка потока ' + video.error?.code);
  video.onplaying = () => {
    track.played = true;
  };
  video.onloadedmetadata = () =>
    ready(track, {
      play: () =>
        video.play().catch((e) => {
          if (e.name !== 'AbortError') fail(track, 'Ошибка запуска видео');
        }),
      pause: () => video.pause(),
      paused: () => video.paused,
      volume: (n) => {
        video.volume = n / 100;
      },
      mute: (v) => {
        video.muted = v;
      },
      seek: (n) => {
        video.currentTime = n;
      },
      position: () => video.currentTime,
      duration: () => video.duration,
    });
  if (/\.m3u8$/i.test(new URL(track.source).pathname) && Hls.isSupported()) {
    hls = new Hls({ enableWorker: false });
    hls.on(Hls.Events.ERROR, (_, e) => {
      if (e.fatal) fail(track, e.details);
    });
    hls.loadSource(track.source);
    hls.attachMedia(video);
  } else video.src = track.source;
}

async function openWatch(track) {
  const bounds = () => {
    const r = screenArea.getBoundingClientRect();
    return [r.left, r.top, r.width, r.height];
  };
  const opened = await window.dj.watch(track.id, track.source, bounds());
  if (current !== track || track.retryAt) {
    if (opened) window.dj.closeWatch(track.id);
    return;
  }
  if (!opened) return fail(track, 'Страница не открылась');
  const move = () => window.dj.watchBounds(track.id, bounds());
  const observer = new ResizeObserver(move);
  observer.observe(screenArea);
  observer.observe($('status'));
  window.addEventListener('scroll', move, { passive: true });
  window.addEventListener('resize', move);
  move();
  track.dispose = () => {
    observer.disconnect();
    window.removeEventListener('scroll', move);
    window.removeEventListener('resize', move);
    window.dj.closeWatch(track.id);
  };
  track.opened = true;
  const command = (name, value = 0) =>
    window.dj
      .watchState(track.id, name, value)
      .catch((e) => debug('Управление YouTube: ' + e.message));
  track.watchMedia = {
    play: () => command('play'),
    pause: () => command('pause'),
    volume: (n) => command('volume', n),
    mute: (v) => command('mute', Number(v)),
    seek: (n) => command('seek', n),
    position: () => track.state.pos,
    duration: () => track.state.duration,
    paused: () => track.state.paused,
  };
}

async function pollWatch(track) {
  if (!track.opened || track.busy) return;
  track.busy = true;
  try {
    const state = await window.dj.watchState(track.id);
    if (track !== current || track.retryAt || track.ended) return;
    if (state.failed) return fail(track, state.failed);
    updateAd(track, !!state.ad);
    if (!state.ready) return;
    track.state = state;
    if (state.playing) track.played = true;
    if (state.ended) return naturalEnd(track);
    if (!track.ready) ready(track, track.watchMedia);
  } catch {
    fail(track, 'Нет ответа от страницы YouTube');
  } finally {
    track.busy = false;
  }
}

function start(row, attempt = 0, watch = false, initialError = '') {
  stop();
  const track = (current = {
    id: row.id,
    source: row.source,
    row,
    attempt,
    watch,
    initialError,
    lastProgress: Date.now(),
    position: 0,
  });
  debug(
    (row.id === -1 ? 'Подключение к lo-fi' : 'Открытие заказа #' + row.id) +
      ', попытка ' +
      (attempt + 1),
  );
  renderTitle(row);
  status('Загрузка…');
  if (watch) {
    debug('Обычная страница YouTube для #' + row.id + ' · ' + initialError);
    status(initialError + ' · Загружаю YouTube в плеере');
    openWatch(track).catch(() => fail(track, 'Не удалось открыть страницу YouTube'));
  } else if (row.source.startsWith('https://')) direct(track);
  else youtube(track).catch((e) => fail(track, e.message, false, true));
}

function format(n) {
  return Math.floor(n / 60) + ':' + String(Math.floor(n % 60)).padStart(2, '0');
}

function updateAd(track, active) {
  if (track.ad && !active && track.ready) {
    track.media.volume(level);
    track.media.mute(!level);
    track.applied = null;
  }
  track.ad = active;
}

function monitor(track) {
  if (track.watch) pollWatch(track);
  if (track.ad) {
    track.lastProgress = Date.now();
    status('Загрузка…');
    $('play').disabled = $('back').disabled = $('forward').disabled = $('timeline').disabled = true;
    return;
  }
  $('play').disabled = !track.ready;
  if (track.ready) {
    applyControls(track);
    const media = track.media;
    const pos = media.position() || 0;
    const duration = media.duration();
    if (duration > 0) track.duration = duration;
    if (track.played && track.observed && pos > track.position + 0.05 && !track.progress) {
      track.progress = true;
      report(track, 'playing');
      debug('Есть прогресс воспроизведения #' + track.id);
    }
    if (track.played) track.observed = true;
    const live = track.id === -1 || !Number.isFinite(duration);
    $('back').disabled = $('forward').disabled = $('timeline').disabled = live || !duration;
    if (!$('timeline').matches(':active')) {
      $('timeline').max = live ? 1 : duration || 1;
      $('timeline').value = live ? 0 : pos;
      paint($('timeline'));
      $('position').textContent = live ? 'Эфир' : format(pos);
    }
    $('duration').textContent = live ? 'LIVE' : format(duration || 0);
    const paused = (media.paused() && track.played) || (track.row.paused && !track.played);
    if (Math.abs(track.position - pos) > 0.15 && pos > 15) track.attempt = 0;
    if (paused || Math.abs(track.position - pos) > 0.15) {
      track.lastProgress = Date.now();
      track.position = pos;
    }
    playIcon(paused || !track.played);
    status(
      paused
        ? 'На паузе'
        : track.played
          ? track.id === -1
            ? 'Прямой эфир'
            : 'Сейчас играет'
          : 'Загрузка…',
    );
  }
  if (Date.now() - track.lastProgress > 35000) fail(track, 'Нет прогресса воспроизведения');
}

async function tick() {
  if (polling || finishing) return;
  polling = true;
  const before = current;
  try {
    const epoch = volumeEpoch;
    const data = window.dj.snapshot
      ? await window.dj.snapshot()
      : { rows: await window.dj.queue() };
    lastError = '';
    if (finishing || current !== before) return;
    if (
      epoch === volumeEpoch &&
      !volumeBusy &&
      pendingLevel === null &&
      Number.isInteger(data.volume)
    ) {
      setVolume(data.volume);
    }
    if (
      !rendered ||
      JSON.stringify(data.rows) !== JSON.stringify(rows) ||
      (data.threshold && data.threshold !== threshold)
    ) {
      rendered = true;
      rows = data.rows;
      threshold = data.threshold || 3;
      renderQueue(rows, threshold, skipping);
      renderTitle(rows[0]);
    }
    let head = rows[0];
    if (!head) {
      if (current && current.id !== -1) stop();
      if (!current && Date.now() >= radioExpires && radioId) {
        radioId = null;
        radioCandidates = [];
        radioAfter = 0;
      }
      if (!radioId) {
        discoverRadio();
        status(
          radioError ? 'Lo-fi · ' + radioError + ' Повтор через минуту.' : 'Поиск эфира Lofi Girl…',
        );
        return;
      }
      head = { id: -1, source: radioId, revision: 0 };
    }
    if (current?.id !== head.id) return start(head);
    current.row = head;
    if (!current.watch) updateAd(current, !!data.ad);
    if (current.ended) return await finish(current);
    if (current.retryAt) {
      if (Date.now() >= current.retryAt) start(head, current.attempt + 1);
      return;
    }
    monitor(current);
  } catch (e) {
    if (lastError !== e.message) debug('Сбой плеера: ' + e.message);
    lastError = e.message;
    status('Ошибка · ' + e.message);
  } finally {
    polling = false;
  }
}

function setVolume(value, force = false) {
  if (!force && value === level) return;
  level = value;
  if (value) lastAudible = value;
  $('volume').value = value;
  $('percent').textContent = value + '%';
  paint($('volume'));
  icon($('mute'), value ? 'volume' : 'muted', value ? 'Выключить звук' : 'Включить звук');
  if (current?.ready) {
    current.media.volume(value);
    current.media.mute(value === 0);
  }
}

// Apply slider movement instantly. Serialize and coalesce writes to SQLite.
let volumeTimer,
  volumeBusy = false,
  pendingLevel = null,
  volumeEpoch = 0;
function adjustVolume(value) {
  setVolume(Math.max(0, Math.min(100, Math.round(value))), true);
  if (!window.dj.control) return;
  volumeEpoch++;
  pendingLevel = level;
  clearTimeout(volumeTimer);
  volumeTimer = setTimeout(saveVolume, 150);
}

async function saveVolume() {
  if (volumeBusy || pendingLevel === null) return;
  volumeBusy = true;
  const value = pendingLevel;
  pendingLevel = null;
  try {
    await window.dj.control('volume', value);
  } catch (e) {
    status('Не удалось сохранить громкость');
    debug(e.message);
  } finally {
    volumeBusy = false;
    if (pendingLevel !== null) saveVolume();
  }
}

let switching = false,
  skipping = false;
$('play').onclick = async () => {
  const track = current;
  if (!track?.ready || finishing || switching) return;
  const pause = !track.media.paused() && track.played;
  switching = true;
  try {
    if (pause) track.media.pause();
    else track.media.play();
    playIcon(pause);
    if (track.id !== -1 && window.dj.control) {
      await window.dj.control(pause ? 'pause' : 'resume', track.id);
    }
  } catch (e) {
    status('Не удалось изменить состояние трека');
    debug(e.message);
  } finally {
    switching = false;
    tick();
  }
};

$('next').onclick = async () => {
  const id = rows[0]?.id;
  if (!id || skipping || finishing || !window.dj.control) return;
  skipping = true;
  $('next').disabled = true;
  try {
    const changed = await window.dj.control('next', id);
    if (changed && current?.id === id) stop();
    await tick();
    // Block accidental double-clicks even when the next track opens instantly.
    setTimeout(() => {
      skipping = false;
      $('next').disabled = !rows.length;
    }, 850);
  } catch (e) {
    skipping = false;
    $('next').disabled = !rows.length;
    status('Не удалось пропустить трек');
    debug(e.message);
  }
};
$('mute').onclick = () => adjustVolume(level ? 0 : lastAudible);
$('volume').oninput = () => adjustVolume(+$('volume').value);
$('volume').onchange = saveVolume;
$('timeline').oninput = () => {
  paint($('timeline'));
  $('position').textContent = format(+$('timeline').value);
};
$('timeline').onchange = () => {
  if (current?.ready && !finishing) current.media.seek(+$('timeline').value);
};
for (const [id, delta] of [
  ['back', -10],
  ['forward', 10],
]) {
  $(id).onclick = () => {
    if (!$('timeline').disabled && current?.ready && !finishing) {
      const m = current.media;
      m.seek(Math.max(0, Math.min(m.duration(), m.position() + delta)));
    }
  };
}
window.addEventListener('keydown', (e) => {
  if (
    e.metaKey ||
    e.ctrlKey ||
    e.altKey ||
    e.target.matches('input,select,textarea,[contenteditable]')
  )
    return;
  if (e.code === 'Space' && e.target.matches('button')) return;
  const keys = { Space: 'play', ArrowLeft: 'back', ArrowRight: 'forward', KeyM: 'mute' };
  if (e.shiftKey && e.code === 'KeyN') keys.KeyN = 'next';
  if (keys[e.code]) {
    e.preventDefault();
    if (!e.repeat || e.code.startsWith('Arrow')) $(keys[e.code]).click();
  } else if (['ArrowUp', 'ArrowDown'].includes(e.code)) {
    e.preventDefault();
    adjustVolume(level + (e.code === 'ArrowUp' ? 5 : -5));
  }
});
setVolume(75, true);
setInterval(tick, 1000);
tick();

const modeSelect = $('mode');
let updating = false;
async function showConnections(choice) {
  if (!window.dj.connections || (updating && choice === undefined)) return;
  if (choice !== undefined) {
    updating = true;
    modeSelect.disabled = true;
  }
  try {
    const state = await window.dj.connections(choice);
    if (updating && choice === undefined) return;
    modeSelect.value = state.mode;
    for (const name of ['telegram', 'ourmessanger']) {
      const badge = $(name);
      const label = name === 'telegram' ? 'Telegram' : 'OurMessanger';
      const text = state[name].replace(/^Telegram · /, '');
      const online = /получаю сообщения|подключён|^Подключено/.test(text);
      badge.hidden = state.mode !== 'both' && state.mode !== name;
      badge.classList.toggle('online', online);
      badge.title = label + ' · ' + text;
      badge.textContent =
        label + (online ? ' подключён' : ' · ' + (text === 'отключён' ? 'подключение…' : text));
    }
  } catch {
    status('Не удалось обновить подключения');
  } finally {
    if (choice !== undefined) updating = false;
    if (!updating) modeSelect.disabled = false;
  }
}
modeSelect.onchange = () => showConnections(modeSelect.value);
setInterval(showConnections, 1500);
showConnections();

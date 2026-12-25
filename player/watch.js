'use strict';

const { WebContentsView, ipcMain } = require('electron');

module.exports = function registerWatch(trusted, getWindow, readQueue) {
  let active;
  let generation = 0;

  function close() {
    generation++;
    const old = active;
    active = null;
    if (!old) return;
    const { parent, view } = old;
    if (!parent.isDestroyed()) {
      parent.removeListener('close', close);
      parent.webContents.removeListener('render-process-gone', close);
      parent.webContents.removeListener('did-start-loading', close);
      parent.contentView.removeChildView(view);
    }
    if (!view.webContents.isDestroyed()) view.webContents.close();
  }

  function place(bounds) {
    if (!active || !Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite))
      return;
    const { parent, view } = active;
    const [width, height] = parent.getContentSize();
    const [x, y, w, h] = bounds.map((v) => Math.round(v * parent.webContents.getZoomFactor()));
    const visible = w > 0 && h > 0 && y + h > 0 && y < height && x >= 0 && x + w <= width + 2;
    if (visible) view.setBounds({ x, y, width: w, height: h });
    view.setVisible(visible);
  }

  ipcMain.on('watch:bounds', (event, id, bounds) => {
    if (trusted(event) && active?.id === id) place(bounds);
  });

  ipcMain.handle('watch:open', async (event, id, video, bounds) => {
    if (!trusted(event) || !Number.isSafeInteger(id) || id <= 0 || !/^[\w-]{11}$/.test(video))
      throw Error('Denied');
    close();
    const ticket = generation;
    const [head] = await readQueue();
    if (ticket !== generation || !trusted(event) || head?.id !== id || head.source !== video)
      return false;
    const parent = getWindow();
    const view = new WebContentsView({
      webPreferences: {
        session: parent.webContents.session,
        sandbox: true,
        contextIsolation: true,
        nodeIntegration: false,
        backgroundThrottling: false,
      },
    });
    const target = (active = { id, video, parent, view, loaded: false });
    const wc = view.webContents;
    require('./ads').attach(wc, false);
    parent.once('close', close);
    parent.webContents.once('render-process-gone', close);
    parent.webContents.once('did-start-loading', close);
    parent.contentView.addChildView(view);
    place(bounds);
    wc.setWindowOpenHandler(() => ({ action: 'deny' }));
    wc.on('will-navigate', (e, url) => {
      const next = new URL(url);
      if (
        next.origin !== 'https://www.youtube.com' ||
        next.pathname !== '/watch' ||
        next.searchParams.get('v') !== video
      )
        e.preventDefault();
    });
    wc.on('render-process-gone', (_, details) => {
      target.failed = 'Процесс YouTube остановлен: ' + details.reason;
    });
    wc.on('did-fail-load', (_, code, reason, url, main) => {
      if (main && code !== -3) target.failed = 'YouTube: ' + reason + ' (' + code + ')';
    });
    wc.on('dom-ready', () => {
      target.loaded = true;
    });
    wc.loadURL('https://www.youtube.com/watch?v=' + video).catch((error) => {
      if (active === target && error.code !== 'ERR_ABORTED' && !target.failed)
        target.failed =
          'Не удалось загрузить YouTube: ' + (error.code || error.errno || 'ошибка сети');
    });
    return true;
  });

  ipcMain.on('watch:close', (event, id) => {
    if (trusted(event) && (!active || active.id === id)) close();
  });

  ipcMain.handle('watch:poll', async (event, id, command, value) => {
    if (!trusted(event)) throw Error('Denied');
    if (!active || active.id !== id) return { failed: 'Просмотр завершён' };
    if (active.failed) return { failed: active.failed };
    const wc = active.view.webContents;
    if (wc.isDestroyed()) return { failed: 'Вкладка YouTube закрыта' };
    if (!active.loaded || !wc.getURL() || wc.getURL() === 'about:blank') return {};
    const url = new URL(wc.getURL());
    if (
      url.origin !== 'https://www.youtube.com' ||
      url.pathname !== '/watch' ||
      url.searchParams.get('v') !== active.video
    )
      return { failed: 'YouTube перенаправил на другую страницу: ' + url.hostname };
    const controls = {
      play: 'v.play().catch(()=>{})',
      pause: 'v.pause()',
      seek: 'v.currentTime=n',
      volume: 'v.volume=Math.min(1,n/100)',
      mute: 'v.muted=!!n',
      state: '',
    };
    if (!Object.hasOwn(controls, command) || !Number.isFinite(value) || value < 0)
      throw Error('Invalid control');
    // Values are checked numbers. No page or chat text is executed.
    return wc.executeJavaScriptInIsolatedWorld(1234, [
      {
        code: `(() => {
            const root = document.getElementById('movie_player');
            const v = root?.querySelector('video');
            if (!v) return {};
            if (root.classList.contains('ad-showing') || root.classList.contains('ad-interrupting'))
                return {ad:true};
            if (v.error) return {failed:'Ошибка видео YouTube ' + v.error.code};
            const n=${value};
            ${controls[command]};
            return {ready:v.readyState>=1, pos:v.currentTime, duration:v.duration,
                playing:!v.paused && !v.ended && v.readyState>=2, paused:v.paused, ended:v.ended};
        })()`,
      },
    ]);
  });
};

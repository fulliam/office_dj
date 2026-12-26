const { app, BrowserWindow, ipcMain, session } = require('electron');

const path = require('node:path');
const files = require('node:fs/promises');
const { execFile } = require('node:child_process');

app.commandLine.appendSwitch('disable-quic');
app.commandLine.appendSwitch('autoplay-policy', 'no-user-gesture-required');
app.commandLine.appendSwitch('force-webrtc-ip-handling-policy', 'disable_non_proxied_udp');

const ROOT = path.resolve(__dirname, '..');
const PYTHON =
  process.env.DJ_PYTHON ||
  path.join(ROOT, '.venv', process.platform === 'win32' ? 'Scripts/python.exe' : 'bin/python');
const BRIDGE = path.join(ROOT, 'app', 'queue_bridge.py');

let win;
let reported = false;
let lastQueue = '';
const withMetadata = require('./metadata');
const ads = require('./ads');
const log = (...args) => console.log(new Date().toLocaleTimeString(), '[Electron]', ...args);
function safe(error) {
  return String(error?.message || error)
    .replace(/https?:\/\/\S+/gi, '[URL]')
    .replace(/\d{5,}:[\w-]{15,}/g, '[токен]')
    .slice(0, 450);
}
log('Electron', process.versions.electron, process.platform, process.arch, 'инициализация');
function showPlayer() {
  if (!win || win.isDestroyed()) return;
  if (win.isMinimized()) win.restore();
  win.show();
  if (process.platform === 'darwin') app.focus({ steal: true });
  win.focus();
}
app.on('activate', showPlayer);
app.on('second-instance', showPlayer);
app.on('child-process-gone', (_, info) => log('Процесс', info.type, info.reason, info.exitCode));

function database(action, id, revision) {
  return new Promise((resolve, reject) => {
    const args = [BRIDGE, action];

    if (id !== undefined) {
      args.push(String(id));
    }

    if (revision !== undefined) args.push(String(revision));
    execFile(
      PYTHON,
      args,
      {
        cwd: ROOT,
        windowsHide: true,
        timeout: 10000,
        maxBuffer: 6 * 1024 * 1024,
      },
      (err, stdout) => {
        if (err) return reject(err);

        try {
          resolve(JSON.parse(stdout));
        } catch (e) {
          reject(e);
        }
      },
    );
  });
}

function trusted(event) {
  return win && event.sender === win.webContents && event.senderFrame === win.webContents.mainFrame;
}

ipcMain.on('player:log', (event, message) => {
  if (trusted(event) && typeof message === 'string') log('[Плеер]', safe(message));
});

const modes = new Set(['telegram', 'ourmessanger', 'both', 'off']);
ipcMain.handle('bot:connections', async (event, mode) => {
  if (!trusted(event)) throw new Error('Denied');
  const { DJ_MODE_FILE: file, DJ_BOT_STATUS: telegram, DJ_OM_STATUS: other } = process.env;
  if (mode !== undefined) {
    if (!modes.has(mode)) throw new Error('Invalid mode');
    const pending = file + '.partial';
    await files.writeFile(pending, mode, { mode: 0o600 });
    await files.rename(pending, file);
  }
  const read = (path) => files.readFile(path, 'utf8');
  const [selected, tg, om] = await Promise.all([read(file), read(telegram), read(other)]);
  return { mode: selected, telegram: tg, ourmessanger: om };
});

async function readQueue(event, snapshot) {
  if (!trusted(event)) throw new Error('Denied');
  const data = await database(snapshot ? 'snapshot' : 'queue');
  const queue = snapshot ? data.rows : data;
  const summary = queue.length + ' · первый заказ ' + (queue[0]?.id ?? '—');
  if (summary !== lastQueue) {
    log('Очередь:', summary);
    lastQueue = summary;
  }
  if (!reported && win.isVisible()) {
    if (process.env.DJ_READY_FILE) {
      require('node:fs').writeFileSync(process.env.DJ_READY_FILE, 'ready');
    }
    reported = true;
    log('Окно видимо, IPC и база отвечают.');
  }
  if (snapshot && !win.isDestroyed()) {
    withMetadata(queue, win.webContents.session);
    data.ad = ads.active(win.webContents);
  }
  return data;
}

ipcMain.handle('queue:read', (event) => readQueue(event, false));
ipcMain.handle('queue:snapshot', (event) => readQueue(event, true));
ipcMain.handle('player:control', async (event, action, value) => {
  if (!trusted(event) || !Number.isSafeInteger(value)) throw Error('Denied');
  if (action === 'volume' && value >= 0 && value <= 100) return database(action, value);
  if (['pause', 'resume', 'next'].includes(action) && value > 0) return database(action, value);
  throw Error('Invalid control');
});

require('./watch')(
  trusted,
  () => win,
  () => database('queue'),
);

ipcMain.handle('queue:finish', async (event, id, position, duration) => {
  if (
    !trusted(event) ||
    !Number.isSafeInteger(id) ||
    id <= 0 ||
    !Number.isFinite(position) ||
    position <= 0 ||
    !(
      duration === Infinity ||
      (Number.isFinite(duration) &&
        duration > 0 &&
        position >= duration - Math.min(2, duration * 0.1))
    )
  ) {
    throw Error('Не подтверждено окончание записи');
  }
  const changed = await database(
    'finish',
    id,
    JSON.stringify([position, duration === Infinity ? 'live' : duration]),
  );
  log('Завершение #' + id, position, duration, changed ? 'применено' : 'устаревшее событие');
  return changed;
});

ipcMain.handle('queue:status', async (event, id, action, reason) => {
  if (!trusted(event)) throw new Error('Denied');

  if (!Number.isSafeInteger(id) || id <= 0) {
    throw new Error('Invalid ID');
  }

  if (!['failure', 'playing'].includes(action)) throw Error('Invalid operation');
  const detail = action === 'failure' ? safe(reason).slice(0, 100) : undefined;
  const changed = await database(action, id, detail);
  log('Заказ #' + id, action, changed ? 'применено' : 'устаревшее событие', detail || '');
  return changed;
});

ipcMain.handle('queue:ack', (event, id, revision) => {
  if (!trusted(event) || !Number.isSafeInteger(id) || !Number.isSafeInteger(revision)) {
    throw new Error('Denied');
  }
  return database('ack', id, revision);
});

const radio = require('./radio');
let radioRequest = null;
ipcMain.handle('radio:discover', async (event) => {
  if (!trusted(event)) throw new Error('Denied');
  if (!radioRequest) {
    radioRequest = radio.discover(session.fromPartition('persist:djkuca'), log).finally(() => {
      radioRequest = null;
    });
  }
  return radioRequest;
});

async function createWindow() {
  const ses = session.fromPartition('persist:djkuca');

  log('Electron готов. Настройка сети…');
  await require('./network')(session, ses, log);
  const streams = (process.env.STREAM_HOSTS || '')
    .split(',')
    .map((host) => host.trim().toLowerCase())
    .filter((host) => /^[a-z0-9-]+(?:\.[a-z0-9-]+)+$/.test(host))
    .map((host) => 'https://' + host)
    .join(' ');

  ses.setPermissionRequestHandler((wc, permission, callback) => callback(false));

  ses.setPermissionCheckHandler(() => false);

  log('Создаю окно…');
  win = new BrowserWindow({
    width: 1200,
    height: 800,
    minWidth: 760,
    minHeight: 650,
    title: 'DJ kuca',
    backgroundColor: '#101114',
    webPreferences: {
      session: ses,
      backgroundThrottling: false,
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      nodeIntegrationInSubFrames: false,
      sandbox: true,
      webSecurity: true,
      allowRunningInsecureContent: false,
    },
  });

  ads.attach(win.webContents, true);
  showPlayer();
  log('Окно создано. Видимость:', win.isVisible());
  win.webContents.on('preload-error', (_, file, error) => log('Ошибка preload:', safe(error)));
  win.webContents.on('did-fail-load', (_, code, reason, url, main) =>
    log(main ? 'Страница не загружена' : 'Сбой iframe', code, reason),
  );
  win.webContents.on('console-message', (details) => {
    if (details.level === 'error' && details.sourceId?.startsWith('http://127.0.0.1:')) {
      log('Ошибка интерфейса, строка', details.lineNumber, safe(details.message));
    }
  });
  win.on('unresponsive', () => log('Окно не отвечает'));
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));

  win.webContents.on('will-navigate', (event) => {
    event.preventDefault();
  });

  win.webContents.on('render-process-gone', (event, details) => {
    console.error('Renderer:', details.reason);

    if (win && !win.isDestroyed()) {
      setTimeout(() => {
        if (!win.isDestroyed()) {
          win.reload();
        }
      }, 15000);
    }
  });

  const { server, origin } = await require('./server')(streams);

  const failures = new Map();
  ses.webRequest.onErrorOccurred({ urls: ['https://*/*'] }, (details) => {
    if (['net::ERR_ABORTED', 'net::ERR_BLOCKED_BY_CLIENT'].includes(details.error)) return;
    const host = new URL(details.url).hostname;
    const key = [host, details.resourceType, details.error].join(' ');
    if (Date.now() - (failures.get(key) || 0) < 15000) return;
    if (failures.size > 200) failures.clear();
    failures.set(key, Date.now());
    log('Ошибка сети ·', key);
  });

  ses.webRequest.onBeforeSendHeaders(
    { urls: ['https://www.youtube.com/embed/*'] },
    (details, callback) => {
      const headers = details.requestHeaders;

      for (const key of Object.keys(headers)) {
        if (key.toLowerCase() === 'referer') {
          delete headers[key];
        }
      }

      headers['Referer'] = origin + '/';

      callback({ requestHeaders: headers });
    },
  );

  app.once('before-quit', () => server.close());

  console.log('DJ KUCA LOCAL:', origin);

  await win.loadURL(origin + '/');
  log('Интерфейс загружен. Ожидаю чтения базы…');
  showPlayer();
}

if (!app.requestSingleInstanceLock()) {
  log('Обнаружено другое окно Electron. Переключаюсь на него.');
  app.exit(2);
} else {
  app
    .whenReady()
    .then(createWindow)
    .catch((error) => {
      log('Ошибка создания плеера:', safe(error));
      app.exit(1);
    });
}

app.on('window-all-closed', () => app.quit());

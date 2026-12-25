'use strict';

const local = '127.0.0.1:10808';
const bypass = '127.0.0.1,localhost,[::1]';

async function probe(session, scheme, log) {
  const route = scheme + '://' + local;
  const temp = session.fromPartition('probe-' + scheme, { cache: false });
  try {
    await temp.setProxy({ mode: 'fixed_servers', proxyRules: route, proxyBypassRules: bypass });
    const response = await temp.fetch('https://www.youtube.com/iframe_api', {
      redirect: 'error',
      cache: 'no-store',
      credentials: 'omit',
      signal: AbortSignal.timeout(6500),
    });
    const valid =
      response.ok && /(?:iframe_api|www-widgetapi|YTConfig)/.test(await response.text());
    log(
      'Проверка',
      route,
      'HTTP',
      response.status,
      valid ? '· API доступен, TLS проверен' : '· нет ответа API',
    );
    return valid ? route : null;
  } catch (error) {
    log('Проверка', route, error.message);
    return null;
  } finally {
    temp.closeAllConnections().catch(() => {});
  }
}

module.exports = async function configure(session, ses, log) {
  const mode = (process.env.PLAYER_PROXY || 'auto').trim();
  let proxy = mode;
  if (mode === 'auto') {
    const routes = await Promise.all(
      ['http', 'socks5'].map((scheme) => probe(session, scheme, log)),
    );
    proxy = routes.find(Boolean) || 'system';
  }
  if (proxy === 'system' || proxy === 'direct') {
    await ses.setProxy({ mode: proxy });
    log('Сеть плеера:', proxy === 'system' ? 'системные настройки' : 'прямое подключение');
  } else {
    await ses.setProxy({ mode: 'fixed_servers', proxyRules: proxy, proxyBypassRules: bypass });
    log('Сеть плеера:', mode === 'auto' ? proxy : 'прокси из PLAYER_PROXY');
  }
  if (process.env.PLAYER_ADBLOCK !== '0') {
    try {
      const directory = require('node:path').join(__dirname, 'youtube-filter');
      await ses.extensions.loadExtension(directory);
      log('Фильтр YouTube подключён · страницы просмотра и встроенные видео');
    } catch (error) {
      log('Фильтр страницы YouTube не загрузился:', error.message);
    }
    try {
      require('./filter')(ses, log);
    } catch (error) {
      log('Не удалось подключить фильтр рекламы:', error.name, error.code || '');
    }
  }
};

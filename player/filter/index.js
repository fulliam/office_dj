'use strict';
const { FiltersEngine, Request } = require('@ghostery/adblocker');
const fs = require('node:fs');
const path = require('node:path');

module.exports = function installFilter(ses, log) {
  const list = path.join(__dirname, 'easylist.txt');
  const rules = fs.existsSync(list) ? fs.readFileSync(list, 'utf8') : '';
  if (!rules) log('EasyList недоступен. Использую встроенные правила.');
  const engine = FiltersEngine.parse(rules, { loadCosmeticFilters: false });
  const reported = new Set();
  ses.webRequest.onBeforeRequest({ urls: ['https://*/*'] }, (details, callback) => {
    let cancel = false;
    try {
      const { url, resourceType: type } = details;
      const { hostname: host, pathname } = new URL(url);
      const adEndpoint =
        /(^|\.)(doubleclick\.net|googlesyndication\.com|googleadservices\.com)$/.test(host) ||
        (/(^|\.)youtube\.com$/.test(host) &&
          /^\/(?:pagead|api\/stats\/ads|youtubei\/v1\/player\/ad_break|ptracking\/ads)(?:\/|$)/.test(
            pathname,
          ));
      const sourceUrl = details.referrer || details.webContents?.getURL() || '';
      // Keep actual media, top-level navigation, and the queue server out of filtering.
      if (adEndpoint && type !== 'mainFrame') {
        cancel = true;
      } else if (
        type !== 'mainFrame' &&
        type !== 'media' &&
        !/(^|\.)googlevideo\.com$/.test(host) &&
        !/^https:\/\/www\.youtube\.com\/(?:embed\/|iframe_api|youtubei\/v1\/player(?:\?|$))/.test(
          url,
        )
      ) {
        cancel = engine.match(Request.fromRawDetails({ url, sourceUrl, type })).match;
        if (cancel && !reported.has(host)) {
          reported.add(host);
          log('Рекламный запрос заблокирован:', host);
        }
      }
    } catch (error) {
      log('Ошибка фильтра:', error.name);
    }
    callback({ cancel });
  });
  if (rules) log('Фильтр рекламы: Ghostery + EasyList');
};

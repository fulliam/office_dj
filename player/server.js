'use strict';
const path = require('node:path');

// Serve a fixed list of UI assets on a loopback-only, ephemeral origin.
module.exports = async function startServer(streams) {
  const http = require('node:http');
  const fs = require('node:fs/promises');

  const files = {
    '/': ['index.html', 'text/html'],
    '/index.html': ['index.html', 'text/html'],
    '/hls.js': ['node_modules/hls.js/dist/hls.min.js', 'text/javascript'],
    '/view.js': ['view.js', 'text/javascript'],
    '/renderer.js': ['renderer.js', 'text/javascript'],
    '/style.css': ['style.css', 'text/css'],
  };

  const server = http.createServer(async (req, res) => {
    const entry = Object.hasOwn(files, req.url) && files[req.url];

    if (req.method !== 'GET' || !entry) {
      res.writeHead(404);
      res.end();
      return;
    }

    try {
      const body = await fs.readFile(path.join(__dirname, entry[0]));

      res.writeHead(200, {
        'Content-Type': entry[1] + '; charset=utf-8',
        'Referrer-Policy': 'strict-origin-when-cross-origin',
        'X-Content-Type-Options': 'nosniff',
        'Cache-Control': 'no-store',
        'Content-Security-Policy': `default-src 'self'; script-src 'self' https://www.youtube.com https://s.ytimg.com; frame-src https://www.youtube.com https://www.youtube-nocookie.com; img-src 'self' https://i.ytimg.com; media-src blob: ${streams}; connect-src 'self' https://www.youtube.com ${streams}; object-src 'none'; base-uri 'none'; frame-ancestors 'none'`,
      });

      res.end(body);
    } catch {
      res.writeHead(500);
      res.end();
    }
  });

  server.requestTimeout = 5000;
  server.headersTimeout = 5000;
  server.maxConnections = 20;

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', resolve);
  });

  const origin = 'http://127.0.0.1:' + server.address().port;

  return { server, origin };
};

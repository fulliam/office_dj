'use strict';

const $ = (id) => document.getElementById(id);
const status = (text) => {
  $('status').title = $('status').textContent = text;
};

function icon(button, name, labelText) {
  const use = button.querySelector('use');
  if (use.getAttribute('href') !== '#i-' + name) {
    use.setAttribute('href', '#i-' + name);
    button.title = labelText;
    button.setAttribute('aria-label', labelText);
  }
}

function playIcon(paused) {
  icon($('play'), paused ? 'play' : 'pause', paused ? 'Воспроизвести' : 'Пауза');
}

function paint(input) {
  input.style.setProperty('--fill', (100 * Number(input.value)) / (Number(input.max) || 1) + '%');
}

function titleFor(row) {
  if (row.id === -1) return 'Lofi Radio';
  if (row.title) return row.title;
  if (!row.source.startsWith('https://')) return 'YouTube · ' + row.source;
  const url = new URL(row.source);
  const part = url.pathname.split('/').pop();
  try {
    return decodeURIComponent(part) || url.hostname;
  } catch {
    return part || url.hostname;
  }
}

function byline(row) {
  if (row.id === -1) return 'Lofi Girl · Прямой эфир';
  return (
    row.artist || (row.source.startsWith('https://') ? new URL(row.source).hostname : 'YouTube')
  );
}

function element(tag, className, text) {
  const el = document.createElement(tag);
  el.className = className;
  if (text) el.textContent = text;
  return el;
}

function renderQueue(rows, threshold, skipping) {
  $('count').textContent = rows.length;
  $('vote').hidden = !rows.length;
  const head = rows[0];
  if (head) {
    const votes = head.votes || 0;
    $('votes').textContent = votes + ' / ' + threshold;
    $('dots').replaceChildren(
      ...Array.from({ length: threshold <= 8 ? threshold : 0 }, (_, i) =>
        element('i', i < votes ? 'on' : ''),
      ),
    );
  }
  $('next').disabled = !head || !window.dj.control || skipping;
  if (!head) {
    const empty = element('div', 'empty');
    empty.append(
      element('div', 'record'),
      element('b', '', 'Очередь пуста'),
      element('span', '', 'Включаем Lofi Radio'),
    );
    $('tracks').replaceChildren(empty);
    return;
  }
  const scroll = $('tracks').scrollTop;
  $('tracks').replaceChildren(
    ...rows.map((row, i) => {
      const item = element('div', i ? 'track' : 'track current');
      const art = element('div', 'thumb', '♫');
      if (/^[\w-]{11}$/.test(row.source)) {
        const img = element('img', '');
        img.loading = 'lazy';
        img.alt = '';
        img.onerror = () => img.remove();
        img.src = 'https://i.ytimg.com/vi/' + row.source + '/mqdefault.jpg';
        art.append(img);
      }
      const body = element('div', 'track-body');
      const title = titleFor(row);
      const detail = row.failure || (i ? byline(row) : row.paused ? 'На паузе' : 'Сейчас в плеере');
      body.append(element('strong', '', title), element('small', '', detail));
      const number = element('span', 'track-index', String(i + 1));
      if (!i) number.innerHTML = '<svg><use href="#i-logo"/></svg>';
      item.append(art, body, number);
      item.title = '#' + row.id + ' · ' + title + ' · ' + detail;
      return item;
    }),
  );
  $('tracks').scrollTop = scroll;
}

function renderTitle(row) {
  const name = row ? titleFor(row) : 'Lofi Radio';
  $('title').textContent = $('title').title = name;
  $('artist').textContent = row ? byline(row) : 'Lofi Girl · Прямой эфир';
}

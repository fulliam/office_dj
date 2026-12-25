'use strict';

// Runs only on the YouTube player. Never seek, finish or consume a queue
// entry based on the duration of an ad. Only use a visible skip control.
const inspectPlayer = `(() => {
    const player = document.getElementById('movie_player');
    const advertising = player?.classList.contains('ad-showing') ||
        player?.classList.contains('ad-interrupting');
    if (!advertising) {
        if (player?.hasAttribute('data-dj-cover')) {
            player.style.removeProperty('opacity');
            player.removeAttribute('data-dj-cover');
        }
        return false;
    }
    // Also cover the player if the content extension failed to initialize.
    if (!player.hasAttribute('data-dj-cover') && !player.style.opacity) {
        player.setAttribute('data-dj-cover', '');
        player.style.setProperty('opacity', '0', 'important');
    }
    const button = player.querySelector(
        'button.ytp-skip-ad-button, button.ytp-ad-skip-button, button.ytp-ad-skip-button-modern'
    );
    if (button && !button.disabled && button.getAttribute('aria-disabled') !== 'true' &&
        button.getClientRects().length && getComputedStyle(button).visibility === 'visible') {
        button.click();
    }
    return true;
})()`;

const muted = new WeakSet();
function attach(contents, embedded) {
  if (process.env.PLAYER_ADBLOCK === '0') return;
  let busy = false;
  function silence(active) {
    if (contents.isDestroyed() || muted.has(contents) === active) return;
    contents.setAudioMuted(active);
    if (active) muted.add(contents);
    else muted.delete(contents);
  }
  async function inspect() {
    if (busy || contents.isDestroyed()) return;
    busy = true;
    let timer;
    try {
      const root = contents.mainFrame;
      const frame = embedded
        ? root.frames.find((f) => /^https:\/\/www\.youtube(?:-nocookie)?\.com\/embed\//.test(f.url))
        : root;
      if (!frame || (!embedded && !frame.url.startsWith('https://www.youtube.com/watch?'))) {
        silence(false);
        return;
      }
      const result = await Promise.race([
        frame.executeJavaScript(inspectPlayer),
        new Promise((resolve) => {
          timer = setTimeout(() => resolve(false), 1500);
        }),
      ]);
      silence(result === true);
    } catch {
      // A navigation can destroy the document between lookup and evaluation.
      silence(false);
    } finally {
      clearTimeout(timer);
      busy = false;
    }
  }
  const interval = setInterval(inspect, 400);
  contents.once('destroyed', () => clearInterval(interval));
  contents.on('did-start-loading', () => silence(false));
  if (!embedded) {
    contents.on('dom-ready', () => {
      if (!contents.getURL().startsWith('https://www.youtube.com/watch?')) return;
      contents
        .insertCSS(
          'ytd-promoted-sparkles-web-renderer, ytd-ad-slot-renderer, ' +
            'ytd-display-ad-renderer, #player-ads, #masthead-ad {display:none!important}',
        )
        .catch(() => {});
    });
  }
}
module.exports = { attach, active: (contents) => muted.has(contents) };

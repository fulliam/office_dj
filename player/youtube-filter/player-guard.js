// Isolated world. Silence residual ads at the DOM transition, before the next
// browser paint. Restore the exact mute state when YouTube reuses the video.
(() => {
  'use strict';
  const muted = new Map();
  let player;
  function update() {
    const active =
      player?.isConnected &&
      (player.classList.contains('ad-showing') || player.classList.contains('ad-interrupting'));
    for (const [video, previous] of muted) {
      if (!active || !player.contains(video)) {
        if (video.isConnected) video.muted = previous;
        muted.delete(video);
      }
    }
    if (!active) return;
    for (const video of player.querySelectorAll('video')) {
      if (!muted.has(video)) muted.set(video, video.muted);
      if (!video.muted) video.muted = true;
    }
  }
  const observer = new MutationObserver(update);
  function bind() {
    const root = document.getElementById('movie_player');
    if (root === player) return;
    observer.disconnect();
    player = root;
    if (root) {
      observer.observe(root, { attributes: true, attributeFilter: ['class'], childList: true });
    }
    update();
  }
  for (const event of ['play', 'playing', 'loadedmetadata', 'volumechange']) {
    document.addEventListener(
      event,
      () => {
        bind();
        update();
      },
      true,
    );
  }
  document.addEventListener('DOMContentLoaded', bind, { once: true });
  document.addEventListener('yt-navigate-finish', bind);
  bind();
})();

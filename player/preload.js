const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('dj', {
  log: (message) => ipcRenderer.send('player:log', message),
  connections: (mode) => ipcRenderer.invoke('bot:connections', mode),
  radio: () => ipcRenderer.invoke('radio:discover'),
  snapshot: () => ipcRenderer.invoke('queue:snapshot'),
  control: (action, value) => ipcRenderer.invoke('player:control', action, value),
  queue: () => ipcRenderer.invoke('queue:read'),
  ack: (id, revision) => ipcRenderer.invoke('queue:ack', id, revision),
  watch: (id, video, bounds) => ipcRenderer.invoke('watch:open', id, video, bounds),
  watchBounds: (id, bounds) => ipcRenderer.send('watch:bounds', id, bounds),
  closeWatch: (id) => ipcRenderer.send('watch:close', id),
  watchState: (id, command = 'state', value = 0) =>
    ipcRenderer.invoke('watch:poll', id, command, value),
  playback: (id, action, reason) => ipcRenderer.invoke('queue:status', id, action, reason),
  finish: (id, position, duration) => ipcRenderer.invoke('queue:finish', id, position, duration),
});

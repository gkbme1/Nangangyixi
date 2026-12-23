// 仅供本地窗口（启动画面、服务停止遮罩、局域网设置）使用，网页内容拿不到
const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('local', {
  onProgress: (f) => ipcRenderer.on('progress', (_e, p) => f(p)),
  restart: () => ipcRenderer.invoke('restart-backend'),
  openLogs: () => ipcRenderer.invoke('local-open-logs'),
  copy: (s) => ipcRenderer.invoke('copy', s),
  lanGet: () => ipcRenderer.invoke('lan-get'),
  lanSave: (v) => ipcRenderer.invoke('lan-save', v),
})

// 主窗口与 DCS 面板窗口：只暴露这几个接口（桌面化打包说明 §6.4）
const { contextBridge, ipcRenderer } = require('electron')
contextBridge.exposeInMainWorld('feedNav', {
  getBackendInfo: () => ipcRenderer.invoke('backend-info'),   // {baseUrl, wsUrl, token}
  openLogsDir: () => ipcRenderer.invoke('open-logs-dir'),
  openDataDir: () => ipcRenderer.invoke('open-data-dir'),
  getVersions: () => ipcRenderer.invoke('versions'),          // 客户端、后端、本体版本
})

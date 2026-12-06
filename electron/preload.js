const { contextBridge, ipcRenderer, webUtils } = require('electron')

contextBridge.exposeInMainWorld('poMergeFlowDesktop', Object.freeze({
  getInstallationConfig: () => ipcRenderer.invoke('po-merge-flow:installation-config'),
  installationRequest: (request) => ipcRenderer.invoke('po-merge-flow:installation-request', request),
  apiRequest: (request) => ipcRenderer.invoke('po-merge-flow:api-request', request),
  registerUpload: (file) => ipcRenderer.invoke(
    'po-merge-flow:register-upload',
    webUtils.getPathForFile(file),
  ),
  saveExport: (request) => ipcRenderer.invoke('po-merge-flow:save-export', request),
  checkForUpdates: () => ipcRenderer.invoke('po-merge-flow:check-for-updates'),
  onUpdateStatus: (callback) => {
    const listener = (_event, status) => callback(status)
    ipcRenderer.on('po-merge-flow:update-status', listener)
    return () => ipcRenderer.removeListener('po-merge-flow:update-status', listener)
  },
}))
const { app, BrowserWindow, Notification, dialog, ipcMain } = require('electron')
const { autoUpdater } = require('electron-updater')
const { spawn } = require('node:child_process')
const { randomUUID } = require('node:crypto')
const { createInterface } = require('node:readline')
const fs = require('node:fs')
const path = require('node:path')

const appLock = app.requestSingleInstanceLock()
let mainWindow = null
let backendProcess = null
let backendLogDescriptor = null
let isQuitting = false
let updateCheckInProgress = false
let nextRequestId = 1
let resolveBackendReady
let rejectBackendReady
const pendingRequests = new Map()
const registeredUploads = new Map()
const uploadTokenLifetimeMs = 60 * 1000
const backendReady = new Promise((resolve, reject) => {
  resolveBackendReady = resolve
  rejectBackendReady = reject
})

if (!appLock) {
  app.quit()
} else {
  app.on('second-instance', () => {
    if (!mainWindow) return
    if (mainWindow.isMinimized()) mainWindow.restore()
    mainWindow.focus()
  })

  app.whenReady().then(startApplication)
}

function getBackendExecutable() {
  if (app.isPackaged) {
    return path.join(process.resourcesPath, 'backend', 'po-mergeflow-backend.exe')
  }

  return path.join(
    app.getAppPath(),
    'electron',
    'binaries',
    'po-mergeflow-backend.exe',
  )
}

async function startBackend() {
  if (process.platform !== 'win32') {
    throw new Error('The bundled PO Merge Flow backend is currently available for Windows only.')
  }

  const executable = getBackendExecutable()
  if (!fs.existsSync(executable)) {
    throw new Error(`The bundled API executable was not found: ${executable}`)
  }

  const userDataDirectory = app.getPath('userData')
  const dataDirectory = path.join(userDataDirectory, 'data')
  const logDirectory = path.join(userDataDirectory, 'logs')
  fs.mkdirSync(dataDirectory, { recursive: true })
  fs.mkdirSync(logDirectory, { recursive: true })
  backendLogDescriptor = fs.openSync(path.join(logDirectory, 'backend.log'), 'a')

  backendProcess = spawn(executable, ['--ipc'], {
    cwd: dataDirectory,
    env: {
      ...process.env,
      PO_MERGEFLOW_DATA_DIR: dataDirectory,
    },
    stdio: ['pipe', 'pipe', backendLogDescriptor],
    windowsHide: true,
  })

  const backendOutput = createInterface({ input: backendProcess.stdout })
  backendOutput.on('line', (line) => {
    let message
    try {
      message = JSON.parse(line)
    } catch (error) {
      console.error('The local API sent an invalid IPC response:', error)
      return
    }

    if (message.type === 'ready') {
      resolveBackendReady()
      return
    }

    const pending = pendingRequests.get(message.id)
    if (!pending) return
    clearTimeout(pending.timeout)
    pendingRequests.delete(message.id)
    pending.resolve({
      status: message.status,
      headers: message.headers,
      body: Buffer.from(message.body_base64 || '', 'base64'),
    })
  })

  backendProcess.on('error', (error) => {
    rejectBackendReady(error)
    rejectPendingRequests(error)
    console.error('Could not start the local API:', error)
  })
  backendProcess.stdin.on('error', (error) => {
    rejectPendingRequests(error)
    if (!isQuitting) {
      console.error('Could not write to the local API:', error)
    }
  })
  backendProcess.on('exit', (code) => {
    if (!isQuitting) {
      const error = new Error(`The local API exited unexpectedly with code ${code}.`)
      rejectBackendReady(error)
      rejectPendingRequests(error)
      console.error(error.message)
    }
  })

  await new Promise((resolve, reject) => {
    backendProcess.once('spawn', resolve)
    backendProcess.once('error', reject)
  })
  let startupTimeout
  try {
    await Promise.race([
      backendReady,
      new Promise((_, reject) => {
        startupTimeout = setTimeout(
          () => reject(new Error('The local API did not initialize. See backend.log for details.')),
          30000,
        )
      }),
    ])
  } finally {
    clearTimeout(startupTimeout)
  }
}

function rejectPendingRequests(error) {
  for (const [requestId, pending] of pendingRequests) {
    clearTimeout(pending.timeout)
    pending.reject(error)
    pendingRequests.delete(requestId)
  }
}

function sendBackendRequest(request) {
  if (!backendProcess || backendProcess.exitCode !== null) {
    return Promise.reject(new Error('The local API process is not running.'))
  }

  const requestId = nextRequestId++
  const message = {
    id: requestId,
    method: request.method,
    path: request.path,
    files: request.files || [],
    body_base64: request.body_base64 || '',
    content_type: request.content_type || '',
  }

  return new Promise((resolve, reject) => {
    const timeout = setTimeout(() => {
      pendingRequests.delete(requestId)
      reject(new Error('The local API did not respond before the request timed out.'))
    }, 10 * 60 * 1000)
    pendingRequests.set(requestId, { resolve, reject, timeout })

    backendProcess.stdin.write(`${JSON.stringify(message)}\n`, (error) => {
      if (!error) return
      clearTimeout(timeout)
      pendingRequests.delete(requestId)
      reject(error)
    })
  })
}

function validateMainFrame(event) {
  if (
    !mainWindow
    || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame
  ) {
    throw new Error('This operation is only available to the PO Merge Flow window.')
  }
}

function removeExpiredUploadTokens() {
  const now = Date.now()
  for (const [token, upload] of registeredUploads) {
    if (now - upload.registeredAt > uploadTokenLifetimeMs) {
      registeredUploads.delete(token)
    }
  }
}

ipcMain.handle('po-merge-flow:register-upload', (event, filePath) => {
  validateMainFrame(event)
  removeExpiredUploadTokens()
  if (registeredUploads.size >= 100) {
    throw new Error('Too many files are queued for upload. Try a smaller batch.')
  }
  if (typeof filePath !== 'string' || !path.isAbsolute(filePath) || !filePath.toLowerCase().endsWith('.pdf')) {
    throw new Error('Each uploaded file must be a readable PDF.')
  }
  const stat = fs.statSync(filePath)
  if (!stat.isFile()) {
    throw new Error('Each uploaded file must be a readable PDF.')
  }
  if (stat.size > 25 * 1024 * 1024) {
    throw new Error(`File '${path.basename(filePath)}' exceeds the 25 MB per-file limit.`)
  }
  const token = randomUUID()
  registeredUploads.set(token, { path: filePath, size: stat.size, registeredAt: Date.now() })
  return token
})

ipcMain.handle('po-merge-flow:installation-config', async (event) => {
  validateMainFrame(event)
  const identityPath = path.join(app.getPath('userData'), 'installation-identity.json')
  let identity
  try {
    identity = JSON.parse(await fs.promises.readFile(identityPath, 'utf8'))
  } catch (error) {
    if (error.code !== 'ENOENT' && !(error instanceof SyntaxError)) throw error
    if (error instanceof SyntaxError) {
      console.warn('Saved installation identity is invalid; generating a new identity.', error)
    }
  }
  const isUuid = (value) => typeof value === 'string'
    && /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(value)
  if (!isUuid(identity?.device_id) || !isUuid(identity?.install_id)) {
    identity = { device_id: randomUUID(), install_id: randomUUID() }
    await fs.promises.mkdir(path.dirname(identityPath), { recursive: true })
    await fs.promises.writeFile(identityPath, JSON.stringify(identity), { mode: 0o600 })
  }
  return {
    controlCenterUrl: process.env.PO_MERGEFLOW_CONTROL_CENTER_URL || '',
    identity,
  }
})

ipcMain.handle('po-merge-flow:installation-request', async (event, request) => {
  validateMainFrame(event)
  let endpoint
  try {
    endpoint = new URL(request?.url)
  } catch (error) {
    throw new Error(`Invalid Control Center endpoint: ${error.message}`)
  }
  if (
    !['http:', 'https:'].includes(endpoint.protocol)
    || endpoint.username
    || endpoint.password
    || endpoint.search
    || endpoint.hash
    || !['/api/installations/register', '/api/installations/heartbeat'].includes(endpoint.pathname)
    || !request?.body
    || typeof request.body !== 'object'
  ) {
    throw new Error('Invalid Control Center installation request.')
  }
  const response = await fetch(endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(request.body),
    signal: AbortSignal.timeout(10_000),
  })
  return {
    status: response.status,
    body: await response.json(),
  }
})

ipcMain.handle('po-merge-flow:api-request', async (event, request) => {
  if (
    !mainWindow
    || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame
  ) {
    throw new Error('API requests are only available to the PO Merge Flow window.')
  }
  if (
    !request
    || typeof request.method !== 'string'
    || typeof request.path !== 'string'
    || !request.path.startsWith('/api/')
  ) {
    throw new Error('Invalid local API request.')
  }

  await backendReady
  const files = (request.files || []).map((file) => {
    if (typeof file.uploadToken !== 'string') {
      throw new Error('The uploaded file reference is invalid or expired.')
    }
    const upload = registeredUploads.get(file.uploadToken)
    registeredUploads.delete(file.uploadToken)
    if (!upload || Date.now() - upload.registeredAt > uploadTokenLifetimeMs) {
      throw new Error('The uploaded file reference is invalid or expired.')
    }
    return {
      filename: file.filename,
      file_path: upload.path,
      size_bytes: upload.size,
    }
  })
  const response = await sendBackendRequest({ ...request, files })
  return {
    status: response.status,
    headers: response.headers,
    body: new Uint8Array(response.body),
  }
})

ipcMain.handle('po-merge-flow:save-export', async (event, request) => {
  if (
    !mainWindow
    || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame
  ) {
    throw new Error('Exports can only be saved from the PO Merge Flow window.')
  }

  const exportTypes = {
    xlsx: { fileName: 'PO-MergeFlow-All-Merged-Products.xlsx', label: 'Excel workbook' },
    csv: { fileName: 'consolidated.csv', label: 'CSV file' },
    json: { fileName: 'consolidated.json', label: 'JSON file' },
    pdf: { fileName: 'consolidated.pdf', label: 'PDF file' },
  }
  const exportType = exportTypes[request?.format]
  if (!exportType || !ArrayBuffer.isView(request?.bytes)) {
    throw new Error('Invalid export file data.')
  }

  const result = await dialog.showSaveDialog(mainWindow, {
    defaultPath: path.join(app.getPath('downloads'), exportType.fileName),
    filters: [{
      name: exportType.label,
      extensions: [request.format],
    }],
  })
  if (result.canceled || !result.filePath) {
    return { saved: false }
  }

  await fs.promises.writeFile(result.filePath, Buffer.from(request.bytes))
  return { saved: true }
})

ipcMain.handle('po-merge-flow:check-for-updates', async (event) => {
  if (
    !mainWindow
    || event.sender !== mainWindow.webContents
    || event.senderFrame !== mainWindow.webContents.mainFrame
  ) {
    throw new Error('Update checks are only available to the PO Merge Flow window.')
  }
  if (!app.isPackaged || process.platform !== 'win32') {
    throw new Error('Updates are only available in the installed Windows app.')
  }

  await checkForUpdates()
})

async function startApplication() {
  try {
    await startBackend()
    await createMainWindow()
    configureAutomaticUpdates()
  } catch (error) {
    dialog.showErrorBox('PO Merge Flow could not start', error.message)
    app.quit()
  }
}

async function createMainWindow() {
  mainWindow = new BrowserWindow({
    width: 1460,
    height: 980,
    minWidth: 1040,
    minHeight: 720,
    show: false,
    autoHideMenuBar: true,
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
    },
  })

  mainWindow.once('ready-to-show', () => mainWindow.show())
  mainWindow.on('closed', () => { mainWindow = null })

  const frontendIndex = path.join(app.getAppPath(), 'frontend', 'dist', 'index.html')
  if (!fs.existsSync(frontendIndex)) {
    throw new Error(`The built frontend was not found: ${frontendIndex}`)
  }

  await mainWindow.loadFile(frontendIndex)
}

function configureAutomaticUpdates() {
  if (!app.isPackaged || process.platform !== 'win32') return

  autoUpdater.autoDownload = true
  autoUpdater.autoInstallOnAppQuit = true
  autoUpdater.allowPrerelease = false

  autoUpdater.on('checking-for-update', () => {
    updateCheckInProgress = true
    sendUpdateStatus({ state: 'checking', message: 'Checking for updates...' })
  })

  autoUpdater.on('update-available', (info) => {
    updateCheckInProgress = false
    sendUpdateStatus({
      state: 'downloading',
      message: `PO Merge Flow ${info.version} is downloading.`,
    })
    showUpdateNotice(
      'Update downloading',
      `PO Merge Flow ${info.version} is downloading. The app will restart when the update is ready.`,
    )
  })

  autoUpdater.on('update-not-available', () => {
    updateCheckInProgress = false
    sendUpdateStatus({ state: 'current', message: 'PO Merge Flow is up to date.' })
  })

  autoUpdater.on('download-progress', (progress) => {
    sendUpdateStatus({
      state: 'downloading',
      message: `Downloading update: ${Math.round(progress.percent)}%`,
    })
  })

  autoUpdater.on('update-downloaded', (info) => {
    sendUpdateStatus({
      state: 'installing',
      message: `Update ${info.version} is ready. Restarting to install...`,
    })
    showUpdateNotice(
      'Update ready',
      `PO Merge Flow ${info.version} is ready. The app will now restart to finish installing it.`,
    )
    setTimeout(() => autoUpdater.quitAndInstall(false, true), 1800)
  })

  autoUpdater.on('error', (error) => {
    updateCheckInProgress = false
    sendUpdateStatus({
      state: 'error',
      message: `Could not check for updates: ${error.message}`,
    })
    console.error('Automatic update check failed:', error)
  })

  setTimeout(() => checkForUpdates().catch((error) => {
    console.error('Could not check for updates:', error)
  }), 1500)
}

async function checkForUpdates() {
  if (updateCheckInProgress) return
  updateCheckInProgress = true
  sendUpdateStatus({ state: 'checking', message: 'Checking for updates...' })
  try {
    await autoUpdater.checkForUpdates()
  } catch (error) {
    updateCheckInProgress = false
    sendUpdateStatus({
      state: 'error',
      message: `Could not check for updates: ${error.message}`,
    })
    throw error
  }
}

function sendUpdateStatus(status) {
  if (!mainWindow || mainWindow.isDestroyed()) return
  mainWindow.webContents.send('po-merge-flow:update-status', status)
}

function showUpdateNotice(title, body) {
  if (Notification.isSupported()) {
    new Notification({ title, body }).show()
  }
}

app.on('before-quit', () => {
  isQuitting = true
  if (backendProcess && backendProcess.exitCode === null) {
    backendProcess.stdin.end()
    backendProcess.kill()
  }
  if (backendLogDescriptor !== null) {
    fs.closeSync(backendLogDescriptor)
    backendLogDescriptor = null
  }
})

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit()
})
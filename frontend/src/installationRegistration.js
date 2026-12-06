const STORAGE_KEY = 'po-merge-flow-installation-identity'
const HEARTBEAT_INTERVAL_MS = 5 * 60 * 1000
const RETRY_BASE_MS = 5000
const RETRY_MAX_MS = 15 * 60 * 1000

function configuredOrigin(value) {
  const parsed = new URL(value)
  if (!['http:', 'https:'].includes(parsed.protocol)
    || parsed.username
    || parsed.password
    || parsed.search
    || parsed.hash
    || !['', '/'].includes(parsed.pathname)) {
    throw new Error('Control Center URL must be an HTTP(S) origin without credentials or a path.')
  }
  return parsed.origin
}

function loadIdentity(storage, uuidFactory) {
  const saved = storage.getItem(STORAGE_KEY)
  if (saved) {
    try {
      const identity = JSON.parse(saved)
      if (typeof identity.device_id === 'string' && typeof identity.install_id === 'string') {
        return identity
      }
    } catch (error) {
      console.warn('Saved installation identity is invalid; generating a new identity.', error)
    }
  }
  const identity = { device_id: uuidFactory(), install_id: uuidFactory() }
  storage.setItem(STORAGE_KEY, JSON.stringify(identity))
  return identity
}

function requestPlatform(navigator) {
  if (/android/i.test(navigator.userAgent)) return 'Android'
  if (/win/i.test(`${navigator.platform} ${navigator.userAgent}`)) return 'Windows'
  return navigator.platform || 'Unknown'
}

export function startInstallationRegistration({
  baseUrl,
  appVersion,
  storage = null,
  identity: suppliedIdentity = null,
  navigator = window.navigator,
  uuidFactory = () => window.crypto.randomUUID(),
  fetchRequest = window.fetch.bind(window),
  onStatus = () => {},
}) {
  if (!baseUrl?.trim()) {
    onStatus({ status: 'not-configured', detail: 'Control Center URL is not configured.' })
    return () => {}
  }

  let origin
  let identity
  try {
    origin = configuredOrigin(baseUrl.trim())
    identity = suppliedIdentity || loadIdentity(storage || window.localStorage, uuidFactory)
  } catch (error) {
    onStatus({ status: 'error', detail: error.message || 'Installation setup failed.' })
    return () => {}
  }

  const payload = {
    ...identity,
    app_version: appVersion,
    platform: requestPlatform(navigator),
  }
  let stopped = false
  let timer = null
  let failures = 0
  let nextAction = 'register'

  const schedule = (delay) => {
    if (!stopped) timer = window.setTimeout(run, delay)
  }

  const run = async () => {
    if (stopped) return
    onStatus({ status: nextAction === 'register' ? 'registering' : 'heartbeat' })
    try {
      const response = await fetchRequest(`${origin}/api/installations/${nextAction}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'omit',
        body: JSON.stringify(payload),
      })
      const result = await response.json()
      if (!response.ok) {
        const error = new Error(result.detail || `Registration request failed (${response.status}).`)
        error.status = response.status
        throw error
      }
      failures = 0
      nextAction = 'heartbeat'
      onStatus({
        status: result.status,
        deviceId: result.device_id,
        lastSeen: result.last_seen,
      })
      schedule(HEARTBEAT_INTERVAL_MS)
    } catch (error) {
      if (stopped) return
      if (nextAction === 'heartbeat' && error.status === 404) {
        nextAction = 'register'
        schedule(0)
        return
      }
      const retryable = !error.status || error.status === 408 || error.status >= 500
      onStatus({
        status: retryable ? 'offline' : 'error',
        detail: error.message || 'Control Center registration failed.',
      })
      if (!retryable) return
      failures += 1
      const exponentialDelay = Math.min(RETRY_BASE_MS * (2 ** Math.min(failures - 1, 8)), RETRY_MAX_MS)
      const jitteredDelay = Math.round(exponentialDelay * (0.8 + Math.random() * 0.4))
      schedule(jitteredDelay)
    }
  }

  void run()
  return () => {
    stopped = true
    if (timer !== null) window.clearTimeout(timer)
  }
}

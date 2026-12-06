import assert from 'node:assert/strict'
import test from 'node:test'
import { startInstallationRegistration } from './installationRegistration.js'

function installFakeWindow() {
  const timers = []
  globalThis.window = {
    setTimeout(callback, delay) {
      timers.push({ callback, delay, cleared: false })
      return timers.length
    },
    clearTimeout(id) {
      if (timers[id - 1]) timers[id - 1].cleared = true
    },
  }
  return timers
}

function makeStorage() {
  const values = new Map()
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
  }
}

test('registers a persisted installation with app version and platform', async () => {
  const timers = installFakeWindow()
  const storage = makeStorage()
  const calls = []
  const fetchRequest = async (url, options) => {
    calls.push({ url, options })
    return {
      ok: true,
      json: async () => ({
        status: 'Pending Activation',
        device_id: 'device-1',
        last_seen: '2026-10-30T00:00:00Z',
      }),
    }
  }

  const stop = startInstallationRegistration({
    baseUrl: 'https://control.example',
    appVersion: '4.0.5',
    storage,
    navigator: { platform: 'Win32', userAgent: 'PO MergeFlow' },
    uuidFactory: (() => {
      const ids = [
        '550e8400-e29b-41d4-a716-446655440000',
        '550e8400-e29b-41d4-a716-446655440001',
      ]
      return () => ids.shift()
    })(),
    fetchRequest,
  })
  await new Promise((resolve) => setImmediate(resolve))

  assert.equal(calls.length, 1)
  assert.equal(calls[0].url, 'https://control.example/api/installations/register')
  assert.deepEqual(JSON.parse(calls[0].options.body), {
    device_id: '550e8400-e29b-41d4-a716-446655440000',
    install_id: '550e8400-e29b-41d4-a716-446655440001',
    app_version: '4.0.5',
    platform: 'Windows',
  })
  assert.equal(timers[0].delay, 5 * 60 * 1000)
  stop()
  assert.equal(timers[0].cleared, true)

  const secondStop = startInstallationRegistration({
    baseUrl: 'https://control.example',
    appVersion: '4.0.6',
    storage,
    navigator: { platform: 'Win32', userAgent: 'PO MergeFlow' },
    uuidFactory: () => assert.fail('A saved installation should reuse its UUIDs'),
    fetchRequest,
  })
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(JSON.parse(calls[1].options.body), {
    device_id: '550e8400-e29b-41d4-a716-446655440000',
    install_id: '550e8400-e29b-41d4-a716-446655440001',
    app_version: '4.0.6',
    platform: 'Windows',
  })
  secondStop()
})

test('reports invalid configuration without making a network request', () => {
  installFakeWindow()
  const statuses = []
  const stop = startInstallationRegistration({
    baseUrl: 'https://control.example/path',
    appVersion: '4.0.5',
    storage: makeStorage(),
    navigator: { platform: 'Android', userAgent: 'Android' },
    uuidFactory: () => 'uuid',
    fetchRequest: async () => assert.fail('Unexpected registration request'),
    onStatus: (status) => statuses.push(status),
  })

  assert.deepEqual(statuses, [{
    status: 'error',
    detail: 'Control Center URL must be an HTTP(S) origin without credentials or a path.',
  }])
  stop()
})

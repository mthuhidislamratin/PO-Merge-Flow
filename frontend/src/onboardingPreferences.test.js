import assert from 'node:assert/strict'
import test from 'node:test'
import {
  ONBOARDING_STORAGE_KEY,
  ONBOARDING_VERSION,
  hasCompletedOnboarding,
  persistOnboardingCompletion,
} from './onboardingPreferences.js'

function makeStorage() {
  const values = new Map()
  return {
    getItem: (key) => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    values,
  }
}

test('first launch needs onboarding', () => {
  assert.equal(hasCompletedOnboarding(makeStorage()), false)
})

test('completed onboarding persists for the current version', () => {
  const storage = makeStorage()
  persistOnboardingCompletion(storage, 'completed')
  assert.equal(hasCompletedOnboarding(storage), true)
  assert.equal(storage.values.has(ONBOARDING_STORAGE_KEY), true)
})

test('skipped onboarding is not shown on later launches', () => {
  const storage = makeStorage()
  persistOnboardingCompletion(storage, 'skipped')
  assert.equal(hasCompletedOnboarding(storage), true)
})

test('a new onboarding version requires a fresh tour', () => {
  const storage = makeStorage()
  persistOnboardingCompletion(storage, 'completed', 'old')
  assert.equal(hasCompletedOnboarding(storage, ONBOARDING_VERSION), false)
})

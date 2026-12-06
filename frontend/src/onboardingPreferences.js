export const ONBOARDING_VERSION = '1'
export const ONBOARDING_STORAGE_KEY = 'po-mergeflow-onboarding'

export function hasCompletedOnboarding(storage, version = ONBOARDING_VERSION) {
  try {
    const saved = storage?.getItem(ONBOARDING_STORAGE_KEY)
    if (!saved) return false
    const parsed = JSON.parse(saved)
    return parsed.version === version && ['completed', 'skipped'].includes(parsed.status)
  } catch (error) {
    console.warn('Could not read onboarding preferences.', error)
    return false
  }
}

export function persistOnboardingCompletion(storage, status = 'completed', version = ONBOARDING_VERSION) {
  try {
    storage?.setItem(ONBOARDING_STORAGE_KEY, JSON.stringify({
      completed: status === 'completed',
      status,
      version,
      completedAt: new Date().toISOString(),
    }))
  } catch (error) {
    console.warn('Could not save onboarding preferences.', error)
  }
}

import { useCallback, useEffect, useState } from 'react'
import * as api from '../api'
import { describeError, isNotFound } from '../api'
import { LEGACY_PROFILE_STORAGE_KEY, PROFILE_STORAGE_KEY } from '../lib/constants'
import { toast } from '../lib/toast'
import type { OnboardingRequest, Profile } from '../types'

export type ProfileStatus = 'idle' | 'loading' | 'ready' | 'error'

export interface ProfileState {
  profile: Profile | null
  status: ProfileStatus
  error: string | null
  refresh: () => Promise<Profile | null>
  saveOnboarding: (body: OnboardingRequest) => Promise<Profile>
  setProfile: (profile: Profile) => void
  retry: () => void
  /** Forget what the DJ has learned, and keep the listener and what they chose at the start. */
  resetTaste: () => Promise<void>
  /** Leave this listener behind: the next visit starts at the beginning, as a stranger. */
  startOver: () => void
}

/** Reads the stored id; a profile saved under the pre-rebrand key is carried over once. */
function readStoredId(): string | null {
  try {
    const storage = window.localStorage
    const current = storage.getItem(PROFILE_STORAGE_KEY)
    if (current) return current
    const legacy = storage.getItem(LEGACY_PROFILE_STORAGE_KEY)
    if (legacy) storage.setItem(PROFILE_STORAGE_KEY, legacy)
    return legacy
  } catch {
    return null
  }
}

function forgetId(): void {
  try {
    window.localStorage.removeItem(PROFILE_STORAGE_KEY)
    window.localStorage.removeItem(LEGACY_PROFILE_STORAGE_KEY)
  } catch {
    // Storage unavailable; the reload below still hands back a fresh listener.
  }
}

function storeId(id: string): void {
  try {
    window.localStorage.setItem(PROFILE_STORAGE_KEY, id)
  } catch {
    // Storage unavailable (private mode, quota); the session still works.
  }
}

async function bootProfile(): Promise<Profile> {
  const storedId = readStoredId()
  if (storedId) {
    try {
      const existing = await api.getProfile(storedId)
      // Profiles created before the language preference existed: fill it in once.
      if (!existing.locale && navigator.language) {
        try {
          return await api.updateProfile(existing.id, { locale: navigator.language })
        } catch {
          return existing
        }
      }
      return existing
    } catch (err) {
      if (!isNotFound(err)) throw err
      // Unknown id (backend reset) → fall through and create a fresh one.
    }
  }
  const created = await api.createProfile(undefined, navigator.language)
  storeId(created.id)
  return created
}

// Shared across hook instances / StrictMode re-runs so we never create two profiles.
let bootInFlight: Promise<Profile> | null = null

function bootProfileOnce(): Promise<Profile> {
  if (!bootInFlight) {
    bootInFlight = bootProfile().finally(() => {
      bootInFlight = null
    })
  }
  return bootInFlight
}

interface BootOutcome {
  attempt: number
  profile: Profile | null
  error: string | null
}

/**
 * Creates a profile on first run, persists its id in localStorage and reloads it on start.
 */
export function useProfile(enabled: boolean): ProfileState {
  const [attempt, setAttempt] = useState(0)
  const [outcome, setOutcome] = useState<BootOutcome>({ attempt: -1, profile: null, error: null })

  useEffect(() => {
    if (!enabled) return
    let cancelled = false

    bootProfileOnce()
      .then((loaded) => {
        if (cancelled) return
        storeId(loaded.id)
        setOutcome({ attempt, profile: loaded, error: null })
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setOutcome({ attempt, profile: null, error: describeError(err) })
      })

    return () => {
      cancelled = true
    }
  }, [enabled, attempt])

  const profile = outcome.profile
  const error = outcome.attempt === attempt ? outcome.error : null
  let status: ProfileStatus
  if (!enabled) status = 'idle'
  else if (outcome.attempt !== attempt) status = 'loading'
  else status = outcome.error ? 'error' : 'ready'

  const profileId = profile?.id ?? null

  const setProfile = useCallback((next: Profile) => {
    setOutcome((prev) => ({ ...prev, profile: next, error: null }))
  }, [])

  const refresh = useCallback(async (): Promise<Profile | null> => {
    if (!profileId) return null
    try {
      const fresh = await api.getProfile(profileId)
      setProfile(fresh)
      return fresh
    } catch (err) {
      toast.error(describeError(err))
      return null
    }
  }, [profileId, setProfile])

  const saveOnboarding = useCallback(
    async (body: OnboardingRequest): Promise<Profile> => {
      if (!profileId) throw new Error('No profile yet')
      const updated = await api.saveOnboarding(profileId, body)
      setProfile(updated)
      return updated
    },
    [profileId, setProfile],
  )

  const retry = useCallback(() => setAttempt((n) => n + 1), [])

  const resetTaste = useCallback(async () => {
    if (!profileId) return
    try {
      setProfile(await api.resetTaste(profileId))
      toast.success('Forgot what it had learned about you.')
    } catch (err) {
      toast.error(describeError(err))
    }
  }, [profileId, setProfile])

  const startOver = useCallback(() => {
    forgetId()
    // a full reload rather than resetting the pieces by hand: every hook here holds something about
    // this listener, and the one thing worse than a stale queue is a half-cleared one
    window.location.reload()
  }, [])

  return { profile, status, error, refresh, saveOnboarding, setProfile, retry, resetTaste, startOver }
}

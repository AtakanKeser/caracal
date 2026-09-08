import { useCallback, useEffect, useState } from 'react'
import * as api from '../api'
import { describeError, isNotFound } from '../api'
import { PROFILE_STORAGE_KEY } from '../lib/constants'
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
}

function readStoredId(): string | null {
  try {
    return window.localStorage.getItem(PROFILE_STORAGE_KEY)
  } catch {
    return null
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
      return await api.getProfile(storedId)
    } catch (err) {
      if (!isNotFound(err)) throw err
      // Unknown id (backend reset) → fall through and create a fresh one.
    }
  }
  const created = await api.createProfile()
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

/**
 * Creates a profile on first run, persists its id in localStorage and reloads it on start.
 */
export function useProfile(enabled: boolean): ProfileState {
  const [profile, setProfile] = useState<Profile | null>(null)
  const [status, setStatus] = useState<ProfileStatus>('idle')
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    setStatus('loading')
    setError(null)

    bootProfileOnce()
      .then((loaded) => {
        if (cancelled) return
        storeId(loaded.id)
        setProfile(loaded)
        setStatus('ready')
      })
      .catch((err: unknown) => {
        if (cancelled) return
        setError(describeError(err))
        setStatus('error')
      })

    return () => {
      cancelled = true
    }
  }, [enabled, attempt])

  const profileId = profile?.id ?? null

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
  }, [profileId])

  const saveOnboarding = useCallback(
    async (body: OnboardingRequest): Promise<Profile> => {
      if (!profileId) throw new Error('No profile yet')
      const updated = await api.saveOnboarding(profileId, body)
      setProfile(updated)
      return updated
    },
    [profileId],
  )

  const retry = useCallback(() => setAttempt((n) => n + 1), [])

  return { profile, status, error, refresh, saveOnboarding, setProfile, retry }
}

import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError } from '../api'
import { PROFILE_STORAGE_KEY, SESSION_STORAGE_KEY } from '../lib/constants'
import { toast } from '../lib/toast'
import type { Profile } from '../types'

export interface AuthState {
  /** Google OAuth client id reported by the backend; null = sign-in is not configured. */
  googleClientId: string | null
  /** True while the session is being checked on boot. */
  checking: boolean
  busy: boolean
  /** Called with the ID token from Google Identity Services. */
  signIn: (credential: string) => Promise<void>
  signOut: () => void
}

interface UseAuthOptions {
  enabled: boolean
  /** The profile currently in use (anonymous or not); attached to the account on first sign-in. */
  currentProfileId: string | null
  /** Receives the account profile after a successful sign-in or session restore. */
  onAccount: (profile: Profile) => void
}

export function readSession(): string | null {
  try {
    return window.localStorage.getItem(SESSION_STORAGE_KEY)
  } catch {
    return null
  }
}

function storeSession(token: string | null): void {
  try {
    if (token) window.localStorage.setItem(SESSION_STORAGE_KEY, token)
    else window.localStorage.removeItem(SESSION_STORAGE_KEY)
  } catch {
    // storage unavailable
  }
}

function storeProfileId(id: string): void {
  try {
    window.localStorage.setItem(PROFILE_STORAGE_KEY, id)
  } catch {
    // storage unavailable
  }
}

/**
 * Sign in with Google. The backend issues a session token that `api.ts` sends as a bearer
 * header; the account's profile replaces the anonymous one in the app.
 */
export function useAuth({ enabled, currentProfileId, onAccount }: UseAuthOptions): AuthState {
  const [googleClientId, setGoogleClientId] = useState<string | null>(null)
  const [checking, setChecking] = useState(true)
  const [busy, setBusy] = useState(false)
  const onAccountRef = useRef(onAccount)
  const profileIdRef = useRef(currentProfileId)

  useEffect(() => {
    onAccountRef.current = onAccount
    profileIdRef.current = currentProfileId
  })

  // Boot: learn whether sign-in is configured and restore an existing session.
  useEffect(() => {
    if (!enabled) return
    let cancelled = false
    ;(async () => {
      try {
        const config = await api.getAuthConfig()
        if (!cancelled) setGoogleClientId(config.google_client_id)
      } catch {
        if (!cancelled) setGoogleClientId(null)
      }
      if (readSession()) {
        try {
          const account = await api.me()
          if (!cancelled) {
            storeProfileId(account.id)
            onAccountRef.current(account)
          }
        } catch (err) {
          if (api.isUnauthorized(err)) storeSession(null) // expired or revoked
        }
      }
      if (!cancelled) setChecking(false)
    })()
    return () => {
      cancelled = true
    }
  }, [enabled])

  const signIn = useCallback(async (credential: string) => {
    setBusy(true)
    try {
      const result = await api.googleSignIn(credential, profileIdRef.current ?? undefined)
      storeSession(result.token)
      storeProfileId(result.profile.id)
      onAccountRef.current(result.profile)
      toast.info(`Signed in as ${result.profile.name}`)
    } catch (err) {
      toast.error(describeError(err))
    } finally {
      setBusy(false)
    }
  }, [])

  const signOut = useCallback(() => {
    storeSession(null)
    try {
      window.localStorage.removeItem(PROFILE_STORAGE_KEY) // the account profile needs the session; start fresh
      window.google?.accounts.id.disableAutoSelect()
    } catch {
      // storage unavailable
    }
    window.location.reload()
  }, [])

  return { googleClientId, checking, busy, signIn, signOut }
}

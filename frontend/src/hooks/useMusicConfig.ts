import { useEffect, useState } from 'react'
import * as api from '../api'
import type { MusicConfig } from '../types'

export interface MusicConfigState {
  config: MusicConfig
  /** False until the server answered (or failed); the mode toggle waits for it. */
  loaded: boolean
}

/** Before the answer arrives only previews are on offer. */
const PENDING: MusicConfig = { previews: 'itunes', youtube: false, apple_music: false, affiliate_token: null }

/** An older server without /music/config still serves videos, so keep that mode available. */
const FALLBACK: MusicConfig = { previews: 'itunes', youtube: true, apple_music: false, affiliate_token: null }

/** The queue waits for this answer, so it must settle even if the request hangs. */
const TIMEOUT_MS = 8000

/** Cancel on unmount or after TIMEOUT_MS; older engines without AbortSignal.any just cancel on unmount. */
function signalFor(controller: AbortController): AbortSignal {
  if (typeof AbortSignal.any === 'function' && typeof AbortSignal.timeout === 'function') {
    return AbortSignal.any([controller.signal, AbortSignal.timeout(TIMEOUT_MS)])
  }
  return controller.signal
}

/** Fetches which sound sources the server offers (once per backend session). */
export function useMusicConfig(enabled: boolean): MusicConfigState {
  const [result, setResult] = useState<MusicConfigState>({ config: PENDING, loaded: false })

  useEffect(() => {
    if (!enabled) return
    const controller = new AbortController()
    api
      .getMusicConfig(signalFor(controller))
      .then((config) => {
        if (!controller.signal.aborted) setResult({ config, loaded: true })
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ config: FALLBACK, loaded: true })
      })
    return () => controller.abort()
  }, [enabled])

  return enabled ? result : { config: PENDING, loaded: false }
}

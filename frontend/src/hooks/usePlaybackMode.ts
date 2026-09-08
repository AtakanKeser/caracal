import { useCallback, useState } from 'react'
import { readStoredMode, storeMode, type PlaybackMode } from '../lib/playback'
import type { MusicConfig } from '../types'

export interface PlaybackModeState {
  /** What the listener asked for; persisted in localStorage. */
  requested: PlaybackMode
  /** What plays right now, after checking what the server offers and whether Apple Music is connected. */
  mode: PlaybackMode
  setMode: (mode: PlaybackMode) => void
}

export function usePlaybackMode(config: MusicConfig, configLoaded: boolean, appleConnected: boolean): PlaybackModeState {
  const [requested, setRequested] = useState<PlaybackMode>(readStoredMode)

  const setMode = useCallback((next: PlaybackMode) => {
    setRequested(next)
    storeMode(next)
  }, [])

  let mode: PlaybackMode = requested
  if (requested === 'youtube' && (!configLoaded || !config.youtube)) mode = 'preview'
  if (requested === 'apple' && (!appleConnected || !config.apple_music)) mode = 'preview'

  return { requested, mode, setMode }
}

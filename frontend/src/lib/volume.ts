/**
 * Shared volume/mute store. Every sound source (preview <audio>, YouTube embed, MusicKit)
 * subscribes and applies the same level, so switching modes never jumps the loudness.
 * Subscribe from React with `useVolume()` (hooks/useVolume).
 */

import { VOLUME_STORAGE_KEY } from './constants'

export interface VolumeState {
  /** 0..100 */
  volume: number
  muted: boolean
}

const DEFAULT_VOLUME = 80

export function clampVolume(value: number): number {
  return Math.max(0, Math.min(100, Math.round(value)))
}

function readStoredVolume(): number {
  try {
    const raw = window.localStorage.getItem(VOLUME_STORAGE_KEY)
    if (raw === null) return DEFAULT_VOLUME
    const value = Number(raw)
    return Number.isFinite(value) ? clampVolume(value) : DEFAULT_VOLUME
  } catch {
    return DEFAULT_VOLUME
  }
}

function storeVolume(value: number): void {
  try {
    window.localStorage.setItem(VOLUME_STORAGE_KEY, String(value))
  } catch {
    // Storage unavailable; the session still works.
  }
}

let state: VolumeState = { volume: readStoredVolume(), muted: false }
const listeners = new Set<() => void>()

function commit(next: VolumeState): void {
  if (next.volume === state.volume && next.muted === state.muted) return
  state = next
  for (const listener of listeners) listener()
}

export function getVolumeState(): VolumeState {
  return state
}

export function subscribeVolume(listener: () => void): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}

export const volumeStore = {
  set(value: number): void {
    const volume = clampVolume(value)
    storeVolume(volume)
    // Raising the level while muted is a clear "I want to hear it" signal.
    commit({ volume, muted: volume > 0 ? false : state.muted })
  },
  adjust(delta: number): void {
    volumeStore.set(state.volume + delta)
  },
  mute(): void {
    commit({ ...state, muted: true })
  },
  unmute(): void {
    commit({ ...state, muted: false })
  },
  toggleMute(): void {
    commit({ ...state, muted: !state.muted })
  },
}

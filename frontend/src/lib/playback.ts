/**
 * Playback modes (sound sources) and the shared player state vocabulary.
 */

import { MODE_STORAGE_KEY } from './constants'
import type { FeedbackSource, Preview, Video } from '../types'

/**
 * - `preview`: 30-second iTunes clips in an <audio> element (free tier, default).
 * - `youtube`: the full video in the YouTube IFrame embed (web only).
 * - `apple`: the full song through MusicKit with the listener's own Apple Music subscription.
 */
export type PlaybackMode = 'preview' | 'youtube' | 'apple'

export const PLAYBACK_MODES: readonly PlaybackMode[] = ['preview', 'youtube', 'apple']

export const DEFAULT_MODE: PlaybackMode = 'preview'

/** Which media the queue must resolve for a mode. Apple Music needs the preview's `apple_track_id`. */
export type MediaKind = 'preview' | 'video'

export function mediaKindFor(mode: PlaybackMode): MediaKind {
  return mode === 'youtube' ? 'video' : 'preview'
}

export function isPlaybackMode(value: unknown): value is PlaybackMode {
  return typeof value === 'string' && (PLAYBACK_MODES as readonly string[]).includes(value)
}

export function readStoredMode(): PlaybackMode {
  try {
    const raw = window.localStorage.getItem(MODE_STORAGE_KEY)
    return isPlaybackMode(raw) ? raw : DEFAULT_MODE
  } catch {
    return DEFAULT_MODE
  }
}

export function storeMode(mode: PlaybackMode): void {
  try {
    window.localStorage.setItem(MODE_STORAGE_KEY, mode)
  } catch {
    // Storage unavailable; the choice lasts for the session.
  }
}

/** What the queue resolved for the current item. */
export type Media = { kind: 'preview'; preview: Preview } | { kind: 'video'; video: Video }

/** Which concrete player carries the sound: the <audio> clip, the YouTube embed or MusicKit. */
export type PlayerKind = 'audio' | 'youtube' | 'apple'

/**
 * Picks the player for `media` under `mode`. Apple Music needs a connected MusicKit and a
 * track the storefront knows; otherwise the 30-second clip stands in for that one song.
 */
export function playerFor(mode: PlaybackMode, appleConnected: boolean, media: Media | null): PlayerKind {
  if (mode === 'youtube') return 'youtube'
  if (mode === 'apple' && appleConnected && media?.kind === 'preview' && media.preview.apple_track_id !== null) {
    return 'apple'
  }
  return 'audio'
}

/** The feedback `source` for whichever player carried the sound. */
export function sourceFor(player: PlayerKind): FeedbackSource {
  return player === 'audio' ? 'preview' : player
}

/** Shared state vocabulary across the three player hooks (mirrors the YouTube one). */
export type PlayerState = 'unstarted' | 'playing' | 'paused' | 'buffering' | 'ended'

/** Common control surface of every player hook; App wires whichever one is active. */
export interface PlayerControls {
  state: PlayerState
  /** Autoplay was refused; a user gesture on "play" is required. */
  blocked: boolean
  currentTime: number
  duration: number
  play: () => void
  pause: () => void
  toggle: () => void
  stop: () => void
  seekTo: (seconds: number) => void
  setVolume: (volume: number) => void
  adjustVolume: (delta: number) => void
  mute: () => void
  unmute: () => void
  toggleMute: () => void
}

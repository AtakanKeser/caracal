import { useCallback, useEffect, useRef, useState } from 'react'
import * as api from '../api'
import { describeError, isUnavailable } from '../api'
import {
  authorizeMusicKit,
  configureMusicKit,
  describeMusicKitError,
  MusicKitPlaybackState,
  type MusicKitErrorEvent,
  type MusicKitInstance,
  type MusicKitPlaybackStateEvent,
  type MusicKitPlaybackTimeEvent,
} from '../lib/musickit'
import type { PlayerControls, PlayerState } from '../lib/playback'
import { toast } from '../lib/toast'
import { volumeStore } from '../lib/volume'
import { useVolume } from './useVolume'

export type AppleMusicStatus = 'idle' | 'connecting' | 'connected' | 'failed'

export interface AppleMusicPlayerOptions {
  onEnded?: () => void
  onError?: (message: string) => void
  /** Playback made no progress for STALL_MS while it should have been playing. */
  onStalled?: () => void
}

export interface AppleMusicPlayerControls extends PlayerControls {
  status: AppleMusicStatus
  volume: number
  muted: boolean
  /**
   * Loads MusicKit, configures it with the server's developer token and asks the listener to
   * authorise their subscription. Resolves true when full playback is available; every failure
   * is reported with a toast and resolves false (the caller falls back to previews).
   */
  connect: () => Promise<boolean>
  disconnect: () => void
  /** Queue a song by its Apple Music catalog id and start playing it from the beginning. */
  load: (appleTrackId: number) => void
}

const POLL_INTERVAL_MS = 500
const STALL_MS = 20000

function toPlayerState(code: number): PlayerState {
  switch (code) {
    case MusicKitPlaybackState.playing:
      return 'playing'
    case MusicKitPlaybackState.paused:
      return 'paused'
    case MusicKitPlaybackState.loading:
    case MusicKitPlaybackState.waiting:
    case MusicKitPlaybackState.stalled:
    case MusicKitPlaybackState.seeking:
      return 'buffering'
    case MusicKitPlaybackState.ended:
    case MusicKitPlaybackState.completed:
      return 'ended'
    default:
      return 'unstarted'
  }
}

function connectFailureMessage(err: unknown): string {
  if (isUnavailable(err)) return 'Apple Music is not configured on this server'
  if (err instanceof api.ApiError) return describeError(err)
  return describeMusicKitError(err)
}

/**
 * Full-song playback through MusicKit JS with the listener's own Apple Music subscription.
 * Isolated and defensive: nothing here can run without an explicit `connect()`, and every
 * failure degrades to previews instead of throwing.
 */
export function useAppleMusicPlayer(options: AppleMusicPlayerOptions): AppleMusicPlayerControls {
  const optionsRef = useRef(options)
  const instanceRef = useRef<MusicKitInstance | null>(null)
  const connectingRef = useRef<Promise<boolean> | null>(null)
  const stateRef = useRef<PlayerState>('unstarted')
  const loadTokenRef = useRef(0)
  const loadedRef = useRef(false)
  const endedReportedRef = useRef(false)
  const lastProgressRef = useRef<{ time: number; at: number } | null>(null)
  const stallReportedRef = useRef(false)
  const { volume, muted } = useVolume()

  const [status, setStatus] = useState<AppleMusicStatus>('idle')
  const [state, setState] = useState<PlayerState>('unstarted')
  const [blocked, setBlocked] = useState(false)
  const [currentTime, setCurrentTime] = useState(0)
  const [duration, setDuration] = useState(0)

  useEffect(() => {
    optionsRef.current = options
  })

  const changeState = useCallback((next: PlayerState) => {
    stateRef.current = next
    setState(next)
  }, [])

  const connect = useCallback((): Promise<boolean> => {
    if (instanceRef.current?.isAuthorized) return Promise.resolve(true)
    if (connectingRef.current) return connectingRef.current

    setStatus('connecting')
    const attempt = (async () => {
      try {
        const { token } = await api.getAppleDeveloperToken()
        const instance = await configureMusicKit(token)
        await authorizeMusicKit(instance)
        instanceRef.current = instance
        setStatus('connected')
        return true
      } catch (err) {
        instanceRef.current = null
        setStatus('failed')
        toast.error(`Apple Music: ${connectFailureMessage(err)} — playing previews instead`)
        return false
      } finally {
        connectingRef.current = null
      }
    })()
    connectingRef.current = attempt
    return attempt
  }, [])

  const disconnect = useCallback(() => {
    const music = instanceRef.current
    instanceRef.current = null
    loadedRef.current = false
    if (music) {
      try {
        void music.stop()
      } catch {
        // Nothing was playing.
      }
      music.unauthorize().catch(() => undefined)
    }
    changeState('unstarted')
    setBlocked(false)
    setCurrentTime(0)
    setDuration(0)
    setStatus('idle')
  }, [changeState])

  // Listen to the instance while connected.
  useEffect(() => {
    if (status !== 'connected') return
    const music = instanceRef.current
    if (!music) return

    const onState = (event: MusicKitPlaybackStateEvent) => {
      const next = toPlayerState(event.state)
      if (next === 'playing') setBlocked(false)
      if (next === 'ended') {
        if (endedReportedRef.current || !loadedRef.current) return
        endedReportedRef.current = true
        changeState('ended')
        optionsRef.current.onEnded?.()
        return
      }
      // MusicKit reports "stopped" after a completed song; keep the ended state until the next load.
      if (next === 'unstarted' && stateRef.current === 'ended') return
      changeState(next)
    }
    const onTime = (event: MusicKitPlaybackTimeEvent) => {
      setCurrentTime(Number.isFinite(event.currentPlaybackTime) ? event.currentPlaybackTime : 0)
      setDuration(Number.isFinite(event.currentPlaybackDuration) ? event.currentPlaybackDuration : 0)
    }
    const onError = (event: MusicKitErrorEvent) => {
      if (!loadedRef.current) return
      optionsRef.current.onError?.(event.message || 'Apple Music could not play this song')
    }

    music.addEventListener('playbackStateDidChange', onState)
    music.addEventListener('playbackTimeDidChange', onTime)
    music.addEventListener('mediaPlaybackError', onError)
    return () => {
      music.removeEventListener('playbackStateDidChange', onState)
      music.removeEventListener('playbackTimeDidChange', onTime)
      music.removeEventListener('mediaPlaybackError', onError)
    }
  }, [status, changeState])

  // Apply the shared volume/mute level (MusicKit has no mute; volume 0 stands in).
  useEffect(() => {
    if (status !== 'connected') return
    const music = instanceRef.current
    if (!music) return
    try {
      music.volume = muted ? 0 : Math.max(0, Math.min(1, volume / 100))
    } catch {
      // Some MusicKit builds reject volume changes before the first play.
    }
  }, [status, volume, muted])

  // Stall watchdog.
  const watching = status === 'connected' && (state === 'playing' || state === 'buffering')
  useEffect(() => {
    if (!watching) {
      lastProgressRef.current = null
      return
    }
    const id = window.setInterval(() => {
      const music = instanceRef.current
      if (!music) return
      const now = Date.now()
      const time = music.currentPlaybackTime
      const last = lastProgressRef.current
      if (!last || Math.abs(time - last.time) > 0.25) {
        lastProgressRef.current = { time, at: now }
        stallReportedRef.current = false
      } else if (now - last.at > STALL_MS && !stallReportedRef.current) {
        stallReportedRef.current = true
        optionsRef.current.onStalled?.()
      }
    }, POLL_INTERVAL_MS)
    return () => window.clearInterval(id)
  }, [watching])

  const handlePlayRejection = useCallback(
    (err: unknown) => {
      const name = err instanceof DOMException ? err.name : ''
      if (name === 'AbortError') return
      const message = describeMusicKitError(err).toLowerCase()
      if (name === 'NotAllowedError' || message.includes('gesture') || message.includes('not allowed')) {
        setBlocked(true)
        changeState('paused')
        return
      }
      optionsRef.current.onError?.(describeMusicKitError(err))
    },
    [changeState],
  )

  const load = useCallback(
    (appleTrackId: number) => {
      const music = instanceRef.current
      if (!music) return
      const token = (loadTokenRef.current += 1)
      loadedRef.current = true
      endedReportedRef.current = false
      lastProgressRef.current = null
      stallReportedRef.current = false
      setBlocked(false)
      setCurrentTime(0)
      setDuration(0)
      changeState('buffering')
      music
        .setQueue({ song: String(appleTrackId) })
        .then(() => {
          if (token !== loadTokenRef.current) return
          return music.play()
        })
        .catch((err: unknown) => {
          if (token !== loadTokenRef.current) return
          handlePlayRejection(err)
        })
    },
    [changeState, handlePlayRejection],
  )

  const play = useCallback(() => {
    const music = instanceRef.current
    if (!music || !loadedRef.current) return
    music.play().catch(handlePlayRejection)
  }, [handlePlayRejection])

  const pause = useCallback(() => {
    const music = instanceRef.current
    if (!music) return
    try {
      void music.pause()
    } catch {
      // Nothing to pause.
    }
  }, [])

  const toggle = useCallback(() => {
    const current = stateRef.current
    if (current === 'playing' || current === 'buffering') pause()
    else play()
  }, [pause, play])

  const stop = useCallback(() => {
    loadTokenRef.current += 1
    loadedRef.current = false
    const music = instanceRef.current
    if (music) {
      try {
        void music.stop()
      } catch {
        // Nothing was playing.
      }
    }
    changeState('unstarted')
    setBlocked(false)
    setCurrentTime(0)
    setDuration(0)
  }, [changeState])

  const seekTo = useCallback((seconds: number) => {
    const music = instanceRef.current
    if (!music || !loadedRef.current) return
    const target = Math.max(0, seconds)
    music.seekToTime(target).catch(() => undefined)
    setCurrentTime(target)
  }, [])

  const setVolume = useCallback((value: number) => volumeStore.set(value), [])
  const adjustVolume = useCallback((delta: number) => volumeStore.adjust(delta), [])
  const mute = useCallback(() => volumeStore.mute(), [])
  const unmute = useCallback(() => volumeStore.unmute(), [])
  const toggleMute = useCallback(() => volumeStore.toggleMute(), [])

  return {
    status,
    state,
    blocked,
    currentTime,
    duration,
    volume,
    muted,
    connect,
    disconnect,
    load,
    play,
    pause,
    toggle,
    stop,
    seekTo,
    setVolume,
    adjustVolume,
    mute,
    unmute,
    toggleMute,
  }
}
